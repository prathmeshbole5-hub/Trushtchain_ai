from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Integer, JSON, String, Text
from app.database.session import Base


def utcnow():
    return datetime.now(timezone.utc)


class ConnectorConfig(Base):
    """Organization-scoped external repository / cloud drive connector registry."""

    __tablename__ = "connector_configs"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    connector_type = Column(String(64), nullable=False, index=True)  # google_drive | onedrive | sharepoint | dropbox | enterprise_repo
    display_name = Column(String(256), nullable=False)
    # Not Connected | Planned | Connected | Error | Revoked
    status = Column(String(32), default="Not Connected", nullable=False)
    scopes = Column(JSON, default=list)
    encrypted_credentials = Column(Text, nullable=True)
    token_expires_at = Column(DateTime(timezone=True), nullable=True)
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    sync_status = Column(String(32), default="Idle", nullable=False)  # Idle | Syncing | Succeeded | Failed
    last_error = Column(Text, nullable=True)
    retry_count = Column(Integer, default=0, nullable=False)
    config_json = Column(JSON, default=dict)
    created_by = Column(String(256), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ConnectorImportLog(Base):
    """Audit trail for documents imported through an organization connector."""

    __tablename__ = "connector_import_logs"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    connector_id = Column(String(64), nullable=False, index=True)
    external_item_id = Column(String(256), nullable=False)
    filename = Column(String(512), nullable=False)
    document_hash = Column(String(64), nullable=True)
    audit_id = Column(String(36), nullable=True)
    status = Column(String(32), default="Pending", nullable=False)  # Pending | Imported | Failed
    error_message = Column(Text, nullable=True)
    imported_by = Column(String(256), nullable=False)
    imported_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class LaunchReadinessItem(Base):
    """Evidence-backed launch readiness checklist record per organization."""

    __tablename__ = "launch_readiness_items"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    # Product | AI quality | Security | Reliability | Performance | Operations
    category = Column(String(32), nullable=False, index=True)
    item_key = Column(String(64), nullable=False, index=True)
    title = Column(String(256), nullable=False)
    # Not Started | In Progress | Passed | Failed | Blocked | Not Applicable
    status = Column(String(32), default="Not Started", nullable=False)
    evidence_summary = Column(Text, nullable=True)
    evidence_details = Column(JSON, default=dict)
    verified_by = Column(String(256), nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
