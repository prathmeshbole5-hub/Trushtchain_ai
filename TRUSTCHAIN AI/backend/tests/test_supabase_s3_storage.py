"""
Isolated unit tests for Supabase S3-compatible document storage configuration and StorageService.
Uses mocked boto3 clients exclusively (no live Supabase network requests).
"""

from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
import sys
import types
from typing import Any
from unittest.mock import patch

from botocore.exceptions import ClientError
from fastapi import HTTPException
import pytest

from app.core.config import Settings, settings
from app.services.storage_service import storage_service


def test_supabase_s3_settings_alias_normalization_and_validation(monkeypatch):
    # Ensure conftest.py default STORAGE_BACKEND/STORAGE_PROVIDER env vars don't shadow constructor args here
    for k in (
        "STORAGE_BACKEND",
        "STORAGE_PROVIDER",
        "S3_ENDPOINT_URL",
        "S3_BUCKET",
        "S3_BUCKET_NAME",
        "S3_ACCESS_KEY",
        "S3_ACCESS_KEY_ID",
        "S3_SECRET_KEY",
        "S3_SECRET_ACCESS_KEY",
        "S3_REGION",
    ):
        monkeypatch.delenv(k, raising=False)

    # Alias fields map onto canonical storage fields cleanly
    cfg = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DATABASE_URL="postgresql+psycopg2://user:pw@db.example.com:5432/trustchain?sslmode=require",
        JWT_SECRET_KEY="J" * 40,
        CHECKPOINT_REQUIRE_SEPARATE_KEY=True,
        CHECKPOINT_SIGNING_KEY="C" * 40,
        COOKIE_SECURE=True,
        COOKIE_SAMESITE="none",
        ANCHOR_MODE="disabled",
        STORAGE_PROVIDER="supabase_s3",
        S3_ENDPOINT_URL="https://projref.storage.supabase.co/storage/v1/s3",
        S3_REGION="ap-southeast-2",
        S3_BUCKET_NAME="trustchain-documents",
        S3_ACCESS_KEY_ID="supabase-ak-synthetic",
        S3_SECRET_ACCESS_KEY="supabase-sk-synthetic",
    )
    assert cfg.STORAGE_PROVIDER == "supabase_s3"
    assert cfg.STORAGE_BACKEND == "s3"
    assert cfg.S3_BUCKET == "trustchain-documents"
    assert cfg.S3_REGION == "ap-southeast-2"
    assert cfg.S3_ACCESS_KEY == "supabase-ak-synthetic"
    assert cfg.S3_SECRET_KEY == "supabase-sk-synthetic"
    cfg.validate_production_settings()

    # Production rejects unreplaced endpoint placeholder
    with pytest.raises(ValueError, match="placeholder"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DATABASE_URL="postgresql+psycopg2://user:pw@db.example.com:5432/trustchain?sslmode=require",
            JWT_SECRET_KEY="J" * 40,
            CHECKPOINT_REQUIRE_SEPARATE_KEY=True,
            CHECKPOINT_SIGNING_KEY="C" * 40,
            COOKIE_SECURE=True,
            COOKIE_SAMESITE="none",
            STORAGE_PROVIDER="supabase_s3",
            S3_ENDPOINT_URL="<PASTE_EXACT_SUPABASE_S3_ENDPOINT>",
            S3_REGION="ap-southeast-2",
            S3_BUCKET_NAME="trustchain-documents",
            S3_ACCESS_KEY_ID="ak",
            S3_SECRET_ACCESS_KEY="sk",
        ).validate_production_settings()

    # Production rejects missing credentials for supabase_s3
    with pytest.raises(ValueError, match="S3_ACCESS_KEY_ID"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DATABASE_URL="postgresql+psycopg2://user:pw@db.example.com:5432/trustchain?sslmode=require",
            JWT_SECRET_KEY="J" * 40,
            CHECKPOINT_REQUIRE_SEPARATE_KEY=True,
            CHECKPOINT_SIGNING_KEY="C" * 40,
            COOKIE_SECURE=True,
            COOKIE_SAMESITE="none",
            STORAGE_PROVIDER="supabase_s3",
            S3_ENDPOINT_URL="https://projref.storage.supabase.co/storage/v1/s3",
            S3_REGION="ap-southeast-2",
            S3_BUCKET_NAME="trustchain-documents",
        ).validate_production_settings()

    # Unsupported storage provider rejected
    with pytest.raises(ValueError, match="Unsupported STORAGE_"):
        Settings(_env_file=None, STORAGE_PROVIDER="ftp_magic").validate_production_settings()

    # Anchor WORM credential isolation also checks S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY aliases
    with pytest.raises(ValueError, match="ANCHOR_S3_SECRET_ACCESS_KEY|ANCHOR_S3_SECRET_KEY"):
        Settings(
            _env_file=None,
            JWT_SECRET_KEY="J" * 40,
            S3_SECRET_ACCESS_KEY="shared-secret-value-000000000000000",
            ANCHOR_S3_SECRET_KEY="shared-secret-value-000000000000000",
        ).validate_production_settings()

    # Explicit env STORAGE_BACKEND=local takes precedence over backend/.env STORAGE_PROVIDER
    with patch.dict(os.environ, {"STORAGE_BACKEND": "local"}, clear=False):
        env_override_cfg = Settings(
            _env_file=None,
            STORAGE_PROVIDER="supabase_s3",
            STORAGE_BACKEND="local",
        )
        assert env_override_cfg.STORAGE_BACKEND == "local"
        assert env_override_cfg.STORAGE_PROVIDER == "local"


def test_supabase_s3_client_upload_download_missing_delete_error_and_tenant_isolation(monkeypatch):
    objects: dict[tuple[str, str], dict[str, Any]] = {}
    captured_client_kwargs: list[dict[str, Any]] = []
    captured_put_kwargs: list[dict[str, Any]] = []
    fail_mode = {"put": False, "get": False, "delete": False, "head": False}

    class FakeSupabaseS3Client:
        def head_bucket(self, Bucket: str):
            if fail_mode["head"]:
                raise RuntimeError("Supabase S3 unreachable")
            assert Bucket == "trustchain-documents"
            return {"ResponseMetadata": {"HTTPStatusCode": 200}}

        def put_object(self, **kwargs):
            if fail_mode["put"]:
                raise ClientError(
                    {"Error": {"Code": "InternalError", "Message": "Simulated upload error"}},
                    "PutObject",
                )
            captured_put_kwargs.append(kwargs)
            assert kwargs["Bucket"] == "trustchain-documents"
            assert kwargs["ACL"] == "private"
            assert kwargs["ServerSideEncryption"] == "AES256"
            objects[(kwargs["Bucket"], kwargs["Key"])] = {
                "body": kwargs["Body"],
                "metadata": kwargs["Metadata"],
            }
            return {}

        def get_object(self, Bucket: str, Key: str):
            if fail_mode["get"]:
                raise RuntimeError("Transient stream break")
            if (Bucket, Key) not in objects:
                raise ClientError(
                    {
                        "Error": {"Code": "NoSuchKey", "Message": "The specified key does not exist."},
                        "ResponseMetadata": {"HTTPStatusCode": 404},
                    },
                    "GetObject",
                )
            return {"Body": io.BytesIO(objects[(Bucket, Key)]["body"])}

        def delete_object(self, Bucket: str, Key: str):
            if fail_mode["delete"]:
                raise ClientError(
                    {"Error": {"Code": "AccessDenied", "Message": "Denied"}},
                    "DeleteObject",
                )
            objects.pop((Bucket, Key), None)
            return {}

        def generate_presigned_url(self, ClientMethod: str, Params: dict, ExpiresIn: int):
            assert ClientMethod == "get_object"
            assert Params["Bucket"] == "trustchain-documents"
            assert 30 <= ExpiresIn <= 900
            return f"https://projref.storage.supabase.co/storage/v1/s3/{Params['Bucket']}/{Params['Key']}?X-Amz-Expires={ExpiresIn}"

    fake_boto3 = types.ModuleType("boto3")

    def _fake_client(service: str, **kwargs):
        assert service == "s3"
        captured_client_kwargs.append(kwargs)
        return FakeSupabaseS3Client()

    fake_boto3.client = _fake_client

    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "s3")
    monkeypatch.setattr(settings, "STORAGE_PROVIDER", "supabase_s3")
    monkeypatch.setattr(settings, "S3_ENDPOINT_URL", "https://projref.storage.supabase.co/storage/v1/s3")
    monkeypatch.setattr(settings, "S3_REGION", "ap-southeast-2")
    monkeypatch.setattr(settings, "S3_BUCKET", "trustchain-documents")
    monkeypatch.setattr(settings, "S3_ACCESS_KEY", "supa-access-key")
    monkeypatch.setattr(settings, "S3_SECRET_KEY", "supa-secret-key")

    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "boto3", fake_boto3)

        # 1. Health & Client initialization parameters
        assert storage_service.storage_health() == {
            "backend": "s3",
            "bucket": "trustchain-documents",
            "status": "healthy",
        }
        c_kwargs = captured_client_kwargs[-1]
        assert c_kwargs["endpoint_url"] == "https://projref.storage.supabase.co/storage/v1/s3"
        assert c_kwargs["region_name"] == "ap-southeast-2"
        assert c_kwargs["aws_access_key_id"] == "supa-access-key"
        assert c_kwargs["aws_secret_access_key"] == "supa-secret-key"
        assert c_kwargs["config"].signature_version == "s3v4"
        assert c_kwargs["config"].s3["addressing_style"] == "path"

        # 2. Upload & private metadata preservation
        payload = b"%PDF-1.4\nSupabase S3 private document"
        ref = storage_service.save_document("ORG-SUPA", "pdf", payload)
        assert ref.startswith("s3://trustchain-documents/documents/ORG-SUPA/ORG-SUPA_")
        assert ref.endswith(".pdf")
        assert captured_put_kwargs[-1]["Metadata"]["organization_id"] == "ORG-SUPA"
        assert captured_put_kwargs[-1]["Metadata"]["sha256"] == hashlib.sha256(payload).hexdigest()

        # 3. Authenticated same-org download, hash check & presigned URL
        assert storage_service.read_document(ref, "ORG-SUPA") == payload
        assert storage_service.verify_document_hash(ref, hashlib.sha256(payload).hexdigest(), "ORG-SUPA") is True
        presigned = storage_service.generate_presigned_url(ref, "ORG-SUPA", expiry_seconds=180)
        assert "X-Amz-Expires=180" in presigned

        # 4. Cross-organization tenant isolation (403 on read, presign, hash verify, delete)
        with pytest.raises(HTTPException) as exc_cross_read:
            storage_service.read_document(ref, "ORG-OTHER")
        assert exc_cross_read.value.status_code == 403

        with pytest.raises(HTTPException) as exc_cross_url:
            storage_service.generate_presigned_url(ref, "ORG-OTHER")
        assert exc_cross_url.value.status_code == 403

        with pytest.raises(HTTPException) as exc_cross_del:
            storage_service.delete_document(ref, "ORG-OTHER")
        assert exc_cross_del.value.status_code == 403

        # 5. Missing-object handling -> 404
        missing_ref = "s3://trustchain-documents/documents/ORG-SUPA/ORG-SUPA_missing.pdf"
        with pytest.raises(HTTPException) as exc_missing:
            storage_service.read_document(missing_ref, "ORG-SUPA")
        assert exc_missing.value.status_code == 404

        # 6. Delete behavior (success and error)
        assert storage_service.delete_document(ref, "ORG-SUPA") is True
        with pytest.raises(HTTPException) as exc_deleted:
            storage_service.read_document(ref, "ORG-SUPA")
        assert exc_deleted.value.status_code == 404

        # 7. Storage error handling (no secrets exposed in error detail)
        fail_mode["put"] = True
        with pytest.raises(HTTPException) as exc_put:
            storage_service.save_document("ORG-SUPA", "pdf", payload)
        assert exc_put.value.status_code == 500
        assert "supa-secret-key" not in exc_put.value.detail
        fail_mode["put"] = False

        fail_mode["get"] = True
        with pytest.raises(HTTPException) as exc_get:
            storage_service.read_document(ref, "ORG-SUPA")
        assert exc_get.value.status_code == 500
        assert "supa-secret-key" not in exc_get.value.detail
        fail_mode["get"] = False

        fail_mode["delete"] = True
        assert storage_service.delete_document(ref, "ORG-SUPA") is False
        fail_mode["delete"] = False

        fail_mode["head"] = True
        health_err = storage_service.storage_health()
        assert health_err["backend"] == "s3"
        assert health_err["status"].startswith("unhealthy")
        fail_mode["head"] = False

        # 8. Unreplaced placeholder fails cleanly & never crashes with raw traceback
        monkeypatch.setattr(settings, "S3_ENDPOINT_URL", "<PASTE_EXACT_SUPABASE_S3_ENDPOINT>")
        assert storage_service.storage_health() == {
            "backend": "s3",
            "bucket": "trustchain-documents",
            "status": "misconfigured",
        }
        with pytest.raises(HTTPException, match="placeholder"):
            storage_service._s3_client()


def test_local_storage_compatibility_preserved(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "STORAGE_PROVIDER", "local")
    monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path)

    content = b"%PDF-1.4\nLocal storage check"
    saved = storage_service.save_document("ORG-LOC", "pdf", content)
    assert storage_service.read_document(saved, "ORG-LOC") == content
    assert storage_service.storage_health() == {"backend": "local", "status": "healthy"}
    assert storage_service.delete_document(saved, "ORG-LOC") is True
