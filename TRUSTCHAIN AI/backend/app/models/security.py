from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship
from app.database.session import Base


def utcnow():
    return datetime.now(timezone.utc)


ROLES = ("Super Admin", "Organization Admin", "Auditor", "Reviewer", "Viewer")


class Organization(Base):
    __tablename__ = "organizations"

    id = Column(String(36), primary_key=True, index=True)
    name = Column(String(256), nullable=False)
    slug = Column(String(128), unique=True, nullable=False, index=True)
    retention_days = Column(Integer, default=365, nullable=False)
    settings_json = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    memberships = relationship("OrganizationMembership", back_populates="organization", cascade="all, delete-orphan")
    events = relationship(
        "OrganizationEvent",
        back_populates="organization",
        cascade="all, delete-orphan",
        order_by="OrganizationEvent.timestamp",
    )


class User(Base):
    __tablename__ = "users"

    id = Column(String(36), primary_key=True, index=True)
    email = Column(String(256), unique=True, nullable=False, index=True)
    full_name = Column(String(256), nullable=False)
    password_hash = Column(String(512), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    is_super_admin = Column(Boolean, default=False, nullable=False)
    failed_login_attempts = Column(Integer, default=0, nullable=False)
    locked_until = Column(DateTime(timezone=True), nullable=True)
    onboarding_completed = Column(Boolean, default=False, nullable=False)
    onboarding_skipped = Column(Boolean, default=False, nullable=False)
    onboarding_step = Column(Integer, default=0, nullable=False)
    onboarding_completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    memberships = relationship("OrganizationMembership", back_populates="user", cascade="all, delete-orphan")


class OrganizationMembership(Base):
    __tablename__ = "organization_memberships"

    id = Column(String(64), primary_key=True, index=True)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    organization_id = Column(String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String(64), default="Auditor", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    user = relationship("User", back_populates="memberships")
    organization = relationship("Organization", back_populates="memberships")


class RefreshTokenRecord(Base):
    __tablename__ = "refresh_tokens"

    id = Column(String(64), primary_key=True, index=True)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(128), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"

    id = Column(String(64), primary_key=True, index=True)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(128), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class BackgroundTaskRecord(Base):
    __tablename__ = "background_tasks"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    resource_id = Column(String(36), nullable=False, index=True)  # audit_id or investigation_id
    task_type = Column(String(64), nullable=False)
    status = Column(String(32), default="Queued", nullable=False, index=True)  # Queued | Running | Completed | Failed | Cancelled
    idempotency_key = Column(String(128), unique=True, nullable=True, index=True)
    retry_count = Column(Integer, default=0, nullable=False)
    max_retries = Column(Integer, default=2, nullable=False)
    progress_pct = Column(Integer, default=0, nullable=False)
    error_details = Column(Text, nullable=True)
    metadata_json = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class IntegrityCheckpoint(Base):
    __tablename__ = "integrity_checkpoints"
    __table_args__ = (
        Index(
            "ix_integrity_checkpoints_retry_schedule",
            "anchor_status",
            "next_retry_at",
            "created_at",
            sqlite_where=text("manifest_hash IS NOT NULL"),
            postgresql_where=text("manifest_hash IS NOT NULL"),
        ),
    )

    id = Column(String(64), primary_key=True, index=True)
    scope_type = Column(String(32), default="audit", nullable=False, index=True)
    scope_id = Column(String(36), nullable=False, index=True)
    event_count = Column(Integer, nullable=False)
    head_hash = Column(String(64), nullable=False)
    signature = Column(String(128), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    checkpoint_seq = Column(Integer, nullable=True, index=True)
    prev_checkpoint_hash = Column(String(64), nullable=True)
    manifest_hash = Column(String(64), nullable=True, index=True)
    signing_key_id = Column(String(64), nullable=True)
    anchor_provider = Column(String(32), default="local", nullable=False)
    anchor_status = Column(String(32), default="local_only", nullable=False, index=True)
    anchor_uri = Column(String(512), nullable=True)
    anchor_proof = Column(JSON, nullable=True)
    anchored_at = Column(DateTime(timezone=True), nullable=True)
    claim_token = Column(String(64), nullable=True)
    claim_expires_at = Column(DateTime(timezone=True), nullable=True)
    next_retry_at = Column(DateTime(timezone=True), nullable=True)
    attempt_count = Column(Integer, default=0, nullable=False)
    last_error = Column(Text, nullable=True)


class OrganizationEvent(Base):
    __tablename__ = "organization_events"
    __table_args__ = (
        UniqueConstraint("organization_id", "sequence_number", name="uq_org_events_org_seq"),
    )

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(
        String(36),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type = Column(String(64), nullable=False)
    actor = Column(String(128), default="system", nullable=False)
    message = Column(Text, nullable=False)
    details = Column(JSON, default=dict)
    timestamp = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    sequence_number = Column(Integer, nullable=False, index=True)
    payload_hash = Column(String(64), nullable=False)
    previous_hash = Column(String(64), nullable=False)
    current_hash = Column(String(64), nullable=False)

    organization = relationship("Organization", back_populates="events")
