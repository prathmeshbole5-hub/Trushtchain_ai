import hashlib
import io
import re
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Optional
from fastapi import HTTPException
from app.core.config import settings


ALLOWED_EXTENSIONS = {"pdf", "docx", "txt", "png", "jpg", "jpeg"}

MAGIC_SIGNATURES = {
    "pdf": [b"%PDF-"],
    "png": [b"\x89PNG\r\n\x1a\n"],
    "jpg": [b"\xff\xd8\xff"],
    "jpeg": [b"\xff\xd8\xff"],
    "docx": [b"PK\x03\x04"],
}


class StorageService:
    """
    Secure document storage abstraction supporting local directories and
    S3-compatible object storage (AWS S3 / MinIO), with strict path-traversal
    prevention, organization ownership checks, private ACLs, AES-256 SSE,
    short-lived presigned URLs, and magic-byte signature validation.
    """

    @staticmethod
    def sanitize_filename(raw_name: str) -> str:
        base = Path(raw_name.replace("\\", "/")).name
        if ".." in raw_name or "/" in raw_name or "\\" in raw_name:
            if base != raw_name:
                raise HTTPException(status_code=400, detail="Invalid filename: path traversal detected.")
        cleaned = re.sub(r"[^A-Za-z0-9._\- ]+", "_", base).strip()
        if not cleaned or cleaned.startswith("."):
            raise HTTPException(status_code=400, detail="Invalid filename.")
        return cleaned[:180]

    @staticmethod
    def validate_file(filename: str, content: bytes) -> tuple[str, str]:
        safe_name = StorageService.sanitize_filename(filename)
        ext = Path(safe_name).suffix.lower().lstrip(".")
        if ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type '.{ext}'. Allowed: PDF, DOCX, TXT, PNG, JPG, JPEG.",
            )

        if len(content) == 0:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")

        max_bytes = settings.MAX_FILE_SIZE_MB * 1024 * 1024
        if len(content) > max_bytes:
            raise HTTPException(
                status_code=400,
                detail=f"File exceeds maximum allowed size of {settings.MAX_FILE_SIZE_MB} MB.",
            )

        if ext in MAGIC_SIGNATURES:
            sigs = MAGIC_SIGNATURES[ext]
            if not any(content.startswith(sig) for sig in sigs):
                raise HTTPException(
                    status_code=400,
                    detail=f"File signature does not match declared '.{ext}' format.",
                )
            if ext == "docx":
                try:
                    with zipfile.ZipFile(io.BytesIO(content)) as zf:
                        if "[Content_Types].xml" not in zf.namelist():
                            raise HTTPException(status_code=400, detail="Invalid DOCX archive structure.")
                except zipfile.BadZipFile:
                    raise HTTPException(status_code=400, detail="Corrupted or invalid DOCX file.")
        elif ext == "txt":
            if b"\x00" in content[:4096]:
                raise HTTPException(status_code=400, detail="Binary content rejected for TXT upload.")
            try:
                content[:8192].decode("utf-8")
            except UnicodeDecodeError:
                raise HTTPException(status_code=400, detail="TXT file must be valid UTF-8 text.")

        if settings.MALWARE_SCAN_ENABLED:
            StorageService._run_malware_scan_hook(content)

        return safe_name, ext

    @staticmethod
    def _run_malware_scan_hook(content: bytes) -> None:
        eicar = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
        if eicar in content:
            raise HTTPException(status_code=400, detail="Malware signature detected in uploaded file.")

    @staticmethod
    def _s3_client():
        import boto3  # type: ignore
        from botocore.config import Config  # type: ignore

        endpoint = (settings.S3_ENDPOINT_URL or "").strip() or None
        if endpoint and settings.ENVIRONMENT.lower() == "production" and not endpoint.lower().startswith("https://"):
            raise HTTPException(status_code=500, detail="S3_ENDPOINT_URL must use HTTPS in production.")

        kwargs: dict[str, Any] = {
            "region_name": settings.S3_REGION or "auto",
            "config": Config(
                signature_version="s3v4",
                s3={"addressing_style": "path" if endpoint else "auto"},
                connect_timeout=5,
                read_timeout=15,
            ),
        }
        if endpoint:
            kwargs["endpoint_url"] = endpoint
        if settings.S3_ACCESS_KEY and settings.S3_SECRET_KEY:
            kwargs["aws_access_key_id"] = settings.S3_ACCESS_KEY
            kwargs["aws_secret_access_key"] = settings.S3_SECRET_KEY
        return boto3.client("s3", **kwargs)

    @staticmethod
    def _assert_org_ownership(storage_ref: str, organization_id: str) -> None:
        if storage_ref.startswith("s3://"):
            if f"/documents/{organization_id}/" not in storage_ref and f"/{organization_id}_" not in storage_ref:
                raise HTTPException(status_code=403, detail="Cross-organization object access denied.")
            return
        if settings.ENVIRONMENT.lower() == "production":
            raise HTTPException(
                status_code=500,
                detail="Local filesystem document storage is disabled in production; configure STORAGE_BACKEND=s3.",
            )
        p = Path(storage_ref).resolve()
        org_root = (settings.UPLOAD_DIR / organization_id).resolve()
        if not str(p).startswith(str(org_root)):
            raise HTTPException(status_code=403, detail="Cross-organization file access denied.")

    def save_document(self, org_id: str, ext: str, content: bytes) -> str:
        random_key = f"{org_id}_{uuid.uuid4().hex}.{ext}"
        doc_sha = hashlib.sha256(content).hexdigest()
        if settings.STORAGE_BACKEND == "s3":
            if not settings.S3_BUCKET:
                raise HTTPException(status_code=500, detail="S3_BUCKET is not configured.")
            obj_key = f"documents/{org_id}/{random_key}"
            last_exc: Optional[Exception] = None
            for attempt in range(3):
                try:
                    client = self._s3_client()
                    client.put_object(
                        Bucket=settings.S3_BUCKET,
                        Key=obj_key,
                        Body=content,
                        ACL="private",
                        ServerSideEncryption="AES256",
                        Metadata={"organization_id": org_id, "sha256": doc_sha},
                    )
                    return f"s3://{settings.S3_BUCKET}/{obj_key}"
                except Exception as exc:
                    last_exc = exc
                    if attempt < 2:
                        time.sleep(0.2 * (attempt + 1))
            raise HTTPException(status_code=500, detail=f"S3 storage error: {type(last_exc).__name__}")

        if settings.ENVIRONMENT.lower() == "production":
            raise HTTPException(
                status_code=500,
                detail="Local filesystem document storage is disabled in production; configure STORAGE_BACKEND=s3.",
            )

        org_dir = settings.UPLOAD_DIR / org_id
        org_dir.mkdir(parents=True, exist_ok=True)
        dest = (org_dir / random_key).resolve()
        if not str(dest).startswith(str(org_dir.resolve())):
            raise HTTPException(status_code=400, detail="Invalid storage path.")
        dest.write_bytes(content)
        return str(dest)

    def read_document(self, storage_ref: str, organization_id: str) -> bytes:
        self._assert_org_ownership(storage_ref, organization_id)
        if storage_ref.startswith("s3://"):
            without_scheme = storage_ref[len("s3://"):]
            bucket, key = without_scheme.split("/", 1)
            client = self._s3_client()
            resp = client.get_object(Bucket=bucket, Key=key)
            return resp["Body"].read()
        if settings.ENVIRONMENT.lower() == "production":
            raise HTTPException(
                status_code=500,
                detail="Local filesystem document storage is disabled in production; configure STORAGE_BACKEND=s3.",
            )
        p = Path(storage_ref).resolve()
        if not p.exists() or not p.is_file():
            raise HTTPException(status_code=404, detail="Stored document not found.")
        return p.read_bytes()

    def generate_presigned_url(
        self,
        storage_ref: str,
        organization_id: str,
        expiry_seconds: Optional[int] = None,
    ) -> str:
        self._assert_org_ownership(storage_ref, organization_id)
        if not storage_ref.startswith("s3://"):
            raise HTTPException(status_code=400, detail="Presigned URLs are only available for S3 storage backend.")
        without_scheme = storage_ref[len("s3://"):]
        bucket, key = without_scheme.split("/", 1)
        ttl = min(max(int(expiry_seconds or settings.S3_PRESIGN_EXPIRY_SECONDS), 30), 900)
        client = self._s3_client()
        return client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": key},
            ExpiresIn=ttl,
        )

    def delete_document(self, storage_ref: str, organization_id: Optional[str] = None) -> bool:
        if not storage_ref:
            return False
        if organization_id:
            self._assert_org_ownership(storage_ref, organization_id)
        if storage_ref.startswith("s3://"):
            try:
                without_scheme = storage_ref[len("s3://"):]
                bucket, key = without_scheme.split("/", 1)
                client = self._s3_client()
                client.delete_object(Bucket=bucket, Key=key)
                return True
            except Exception:
                return False
        if settings.ENVIRONMENT.lower() == "production":
            raise HTTPException(
                status_code=500,
                detail="Local filesystem document storage is disabled in production; configure STORAGE_BACKEND=s3.",
            )
        p = Path(storage_ref).resolve()
        upload_root = settings.UPLOAD_DIR.resolve()
        if not str(p).startswith(str(upload_root)):
            return False
        if p.exists() and p.is_file():
            p.unlink()
            return True
        return False

    def verify_document_hash(self, storage_ref: str, expected_sha256: str, organization_id: Optional[str] = None) -> bool:
        if not storage_ref:
            return False
        if organization_id:
            self._assert_org_ownership(storage_ref, organization_id)
        if storage_ref.startswith("s3://"):
            try:
                without_scheme = storage_ref[len("s3://"):]
                bucket, key = without_scheme.split("/", 1)
                client = self._s3_client()
                resp = client.get_object(Bucket=bucket, Key=key)
                data = resp["Body"].read()
                return hashlib.sha256(data).hexdigest() == expected_sha256
            except Exception:
                return False
        if settings.ENVIRONMENT.lower() == "production":
            raise HTTPException(
                status_code=500,
                detail="Local filesystem document storage is disabled in production; configure STORAGE_BACKEND=s3.",
            )
        p = Path(storage_ref).resolve()
        if not p.exists() or not p.is_file():
            return False
        return hashlib.sha256(p.read_bytes()).hexdigest() == expected_sha256

    def storage_health(self) -> dict[str, Any]:
        if settings.STORAGE_BACKEND == "s3":
            if not settings.S3_BUCKET:
                return {"backend": "s3", "bucket": "unconfigured", "status": "misconfigured"}
            try:
                client = self._s3_client()
                client.head_bucket(Bucket=settings.S3_BUCKET)
                return {"backend": "s3", "bucket": settings.S3_BUCKET, "status": "healthy"}
            except Exception as exc:
                return {"backend": "s3", "bucket": settings.S3_BUCKET, "status": f"unhealthy ({type(exc).__name__})"}
        if settings.ENVIRONMENT.lower() == "production":
            return {"backend": "local", "status": "misconfigured"}
        settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        writable = settings.UPLOAD_DIR.exists()
        return {"backend": "local", "status": "healthy" if writable else "unhealthy"}


storage_service = StorageService()
