import base64
import hashlib
import hmac
import json
import os
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.core.config import settings
from app.models.phase9 import ConnectorConfig, ConnectorImportLog
from app.services.integrity_service import integrity_service
from app.services.organization_event_service import organization_event_service


CONNECTOR_REGISTRY: dict[str, dict[str, Any]] = {
    "google_drive": {
        "connector_type": "google_drive",
        "display_name": "Google Drive",
        "auth_type": "oauth2",
        "default_scopes": ["https://www.googleapis.com/auth/drive.readonly"],
        "env_client_id_attr": "GOOGLE_DRIVE_CLIENT_ID",
        "status_if_unconfigured": "Not Connected",
        "description": "Read-only ingestion from Google Drive folders and shared drives.",
    },
    "onedrive": {
        "connector_type": "onedrive",
        "display_name": "Microsoft OneDrive",
        "auth_type": "oauth2",
        "default_scopes": ["Files.Read.All", "offline_access"],
        "env_client_id_attr": "ONEDRIVE_CLIENT_ID",
        "status_if_unconfigured": "Not Connected",
        "description": "Microsoft Graph OneDrive document connector.",
    },
    "sharepoint": {
        "connector_type": "sharepoint",
        "display_name": "Microsoft SharePoint",
        "auth_type": "oauth2",
        "default_scopes": ["Sites.Read.All", "Files.Read.All"],
        "env_client_id_attr": "SHAREPOINT_CLIENT_ID",
        "status_if_unconfigured": "Planned",
        "description": "Enterprise SharePoint document libraries and compliance sites.",
    },
    "dropbox": {
        "connector_type": "dropbox",
        "display_name": "Dropbox",
        "auth_type": "oauth2",
        "default_scopes": ["files.content.read"],
        "env_client_id_attr": "DROPBOX_CLIENT_ID",
        "status_if_unconfigured": "Planned",
        "description": "Dropbox Business team folder sync.",
    },
    "enterprise_repo": {
        "connector_type": "enterprise_repo",
        "display_name": "Enterprise Document Repository (S3 / WebDAV)",
        "auth_type": "service_credential",
        "default_scopes": ["repository:read"],
        "env_client_id_attr": "S3_BUCKET",
        "status_if_unconfigured": "Not Connected",
        "description": "S3-compatible or internal enterprise document vault.",
    },
}


def _derive_key(salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", settings.JWT_SECRET_KEY.encode("utf-8"), salt, 10000, dklen=32)


def encrypt_credentials(payload: dict[str, Any]) -> str:
    """
    Authenticated symmetric encryption (PBKDF2 + SHA-256 CTR stream + HMAC-SHA256)
    so connector tokens/secrets are never stored in plaintext in the database.
    """
    plaintext = json.dumps(payload, sort_keys=True).encode("utf-8")
    salt = secrets.token_bytes(16)
    key = _derive_key(salt)
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(plaintext):
        block = hmac.new(key, salt + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        keystream.extend(block)
        counter += 1
    ciphertext = bytes(a ^ b for a, b in zip(plaintext, keystream[: len(plaintext)]))
    tag = hmac.new(key, salt + ciphertext, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(salt + tag + ciphertext).decode("ascii")


def decrypt_credentials(token_str: str) -> dict[str, Any]:
    raw = base64.urlsafe_b64decode(token_str.encode("ascii"))
    if len(raw) < 48:
        raise ValueError("Corrupted encrypted credential payload.")
    salt, tag, ciphertext = raw[:16], raw[16:48], raw[48:]
    key = _derive_key(salt)
    expected_tag = hmac.new(key, salt + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Credential integrity check failed.")
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(ciphertext):
        block = hmac.new(key, salt + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        keystream.extend(block)
        counter += 1
    plaintext = bytes(a ^ b for a, b in zip(ciphertext, keystream[: len(ciphertext)]))
    return json.loads(plaintext.decode("utf-8"))


class ConnectorService:
    """
    Phase 9 Integration Architecture:
    - Organization-scoped connector registry & lifecycle
    - Encrypted credential storage (never plaintext or frontend secrets)
    - Honest status reporting (Not Connected / Planned when OAuth credentials unavailable)
    """

    def list_registry_and_configs(self, db: Session, organization_id: str) -> list[dict[str, Any]]:
        existing = {
            c.connector_type: c
            for c in db.query(ConnectorConfig).filter(ConnectorConfig.organization_id == organization_id).all()
        }
        out: list[dict[str, Any]] = []
        for ctype, meta in CONNECTOR_REGISTRY.items():
            cfg = existing.get(ctype)
            oauth_configured = bool(getattr(settings, meta["env_client_id_attr"], None))
            if cfg:
                now = datetime.now(timezone.utc)
                expired = False
                if cfg.token_expires_at:
                    exp = cfg.token_expires_at.replace(tzinfo=timezone.utc) if cfg.token_expires_at.tzinfo is None else cfg.token_expires_at
                    expired = exp <= now
                out.append(
                    {
                        "id": cfg.id,
                        "connector_type": ctype,
                        "display_name": cfg.display_name,
                        "auth_type": meta["auth_type"],
                        "oauth_env_configured": oauth_configured,
                        "status": "Error" if expired else cfg.status,
                        "token_expired": expired,
                        "scopes": cfg.scopes or meta["default_scopes"],
                        "has_encrypted_credentials": bool(cfg.encrypted_credentials),
                        "token_expires_at": cfg.token_expires_at,
                        "last_sync_at": cfg.last_sync_at,
                        "sync_status": cfg.sync_status,
                        "last_error": cfg.last_error or ("OAuth token expired; re-authorization required." if expired else None),
                        "retry_count": cfg.retry_count,
                        "description": meta["description"],
                    }
                )
            else:
                out.append(
                    {
                        "id": None,
                        "connector_type": ctype,
                        "display_name": meta["display_name"],
                        "auth_type": meta["auth_type"],
                        "oauth_env_configured": oauth_configured,
                        "status": meta["status_if_unconfigured"],
                        "token_expired": False,
                        "scopes": meta["default_scopes"],
                        "has_encrypted_credentials": False,
                        "token_expires_at": None,
                        "last_sync_at": None,
                        "sync_status": "Idle",
                        "last_error": None,
                        "retry_count": 0,
                        "description": meta["description"],
                    }
                )
        return out

    def configure_connector(
        self,
        db: Session,
        organization_id: str,
        connector_type: str,
        actor_email: str,
        scopes: Optional[list[str]] = None,
        credentials_payload: Optional[dict[str, Any]] = None,
        config_json: Optional[dict[str, Any]] = None,
    ) -> ConnectorConfig:
        if connector_type not in CONNECTOR_REGISTRY:
            raise HTTPException(status_code=400, detail=f"Unsupported connector '{connector_type}'.")
        meta = CONNECTOR_REGISTRY[connector_type]
        oauth_configured = bool(getattr(settings, meta["env_client_id_attr"], None))

        # Never simulate a successful external connection when real credentials are absent
        if credentials_payload and not oauth_configured and connector_type != "enterprise_repo":
            raise HTTPException(
                status_code=400,
                detail=f"External OAuth provider '{meta['display_name']}' is not configured in server environment ({meta['env_client_id_attr']} unset).",
            )

        cfg = (
            db.query(ConnectorConfig)
            .filter(ConnectorConfig.organization_id == organization_id, ConnectorConfig.connector_type == connector_type)
            .first()
        )
        now = datetime.now(timezone.utc)
        enc_blob = encrypt_credentials(credentials_payload) if credentials_payload else None
        target_status = "Connected" if (credentials_payload and (oauth_configured or connector_type == "enterprise_repo")) else meta["status_if_unconfigured"]

        if cfg:
            cfg.scopes = scopes or cfg.scopes or meta["default_scopes"]
            if enc_blob is not None:
                cfg.encrypted_credentials = enc_blob
                cfg.status = target_status
            if config_json is not None:
                cfg.config_json = config_json
            cfg.updated_at = now
        else:
            cfg = ConnectorConfig(
                id=f"CON-{uuid.uuid4().hex[:8].upper()}",
                organization_id=organization_id,
                connector_type=connector_type,
                display_name=meta["display_name"],
                status=target_status,
                scopes=scopes or meta["default_scopes"],
                encrypted_credentials=enc_blob,
                config_json=config_json or {},
                created_by=actor_email,
            )
            db.add(cfg)

        try:
            with integrity_service.lock_scope_for_events(db, "organization", organization_id):
                db.flush()
                organization_event_service.record_event(
                    db,
                    organization_id,
                    "connector_configured",
                    f"Connector '{connector_type}' updated (status={cfg.status})",
                    actor=actor_email,
                    details={"connector_id": cfg.id, "connector_type": connector_type, "status": cfg.status},
                    commit=False,
                )
                db.commit()
                db.refresh(cfg)
                return cfg
        except Exception:
            db.rollback()
            raise

    def disconnect_connector(
        self,
        db: Session,
        organization_id: str,
        connector_id: str,
        actor_email: str,
    ) -> ConnectorConfig:
        cfg = (
            db.query(ConnectorConfig)
            .filter(ConnectorConfig.id == connector_id, ConnectorConfig.organization_id == organization_id)
            .first()
        )
        if not cfg:
            raise HTTPException(status_code=404, detail="Connector not found in active organization.")
        cfg.encrypted_credentials = None
        cfg.token_expires_at = None
        cfg.status = "Revoked"
        cfg.sync_status = "Idle"
        cfg.updated_at = datetime.now(timezone.utc)
        try:
            with integrity_service.lock_scope_for_events(db, "organization", organization_id):
                db.flush()
                organization_event_service.record_event(
                    db,
                    organization_id,
                    "connector_revoked",
                    f"Disconnected and revoked credentials for connector '{cfg.connector_type}'",
                    actor=actor_email,
                    details={"connector_id": cfg.id, "connector_type": cfg.connector_type},
                    commit=False,
                )
                db.commit()
                db.refresh(cfg)
                return cfg
        except Exception:
            db.rollback()
            raise

    def trigger_sync(
        self,
        db: Session,
        organization_id: str,
        connector_id: str,
        actor_email: str,
    ) -> dict[str, Any]:
        cfg = (
            db.query(ConnectorConfig)
            .filter(ConnectorConfig.id == connector_id, ConnectorConfig.organization_id == organization_id)
            .first()
        )
        if not cfg:
            raise HTTPException(status_code=404, detail="Connector not found in active organization.")

        if cfg.status != "Connected" or not cfg.encrypted_credentials:
            cfg.sync_status = "Failed"
            cfg.retry_count += 1
            cfg.last_error = f"Sync blocked: connector '{cfg.connector_type}' is {cfg.status} with no authorized credentials."
            cfg.updated_at = datetime.now(timezone.utc)
            db.add(
                ConnectorImportLog(
                    id=f"IMP-{uuid.uuid4().hex[:8].upper()}",
                    organization_id=organization_id,
                    connector_id=cfg.id,
                    external_item_id="sync_preflight",
                    filename="N/A",
                    status="Failed",
                    error_message=cfg.last_error,
                    imported_by=actor_email,
                )
            )
            db.commit()
            return {"synced": False, "status": cfg.status, "error": cfg.last_error}

        return {"synced": False, "status": cfg.status, "error": "External sync requires live provider endpoint integration."}

    def list_import_logs(self, db: Session, organization_id: str) -> list[dict[str, Any]]:
        rows = (
            db.query(ConnectorImportLog)
            .filter(ConnectorImportLog.organization_id == organization_id)
            .order_by(ConnectorImportLog.imported_at.desc())
            .limit(50)
            .all()
        )
        return [
            {
                "id": r.id,
                "connector_id": r.connector_id,
                "external_item_id": r.external_item_id,
                "filename": r.filename,
                "document_hash": r.document_hash,
                "audit_id": r.audit_id,
                "status": r.status,
                "error_message": r.error_message,
                "imported_by": r.imported_by,
                "imported_at": r.imported_at,
            }
            for r in rows
        ]


connector_service = ConnectorService()
