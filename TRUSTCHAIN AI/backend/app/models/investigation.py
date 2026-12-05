from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    String,
    Integer,
    Float,
    Text,
    DateTime,
    ForeignKey,
    JSON,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from app.database.session import Base


def utcnow():
    return datetime.now(timezone.utc)


class Investigation(Base):
    __tablename__ = "investigations"

    id = Column(String(36), primary_key=True, index=True)
    organization_id = Column(String(36), default="ORG-DEFAULT", nullable=False, index=True)
    name = Column(String(256), nullable=False)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    # draft | processing | completed | failed
    processing_status = Column(String(32), default="draft", nullable=False, index=True)
    # Evidence-supported | Review required | Significant concerns
    assessment = Column(String(64), nullable=True)
    # Pending review | In review | Approved | Rejected | Approval with conditions
    approval_status = Column(String(64), default="Pending review", nullable=False)
    summary_data = Column(JSON, default=dict)
    recommendations = Column(JSON, default=list)
    error_message = Column(Text, nullable=True)

    documents = relationship(
        "InvestigationDocument",
        back_populates="investigation",
        cascade="all, delete-orphan",
    )
    findings = relationship(
        "InvestigationFinding",
        back_populates="investigation",
        cascade="all, delete-orphan",
    )
    approvals = relationship(
        "ApprovalRecord",
        back_populates="investigation",
        cascade="all, delete-orphan",
        order_by="ApprovalRecord.created_at.desc()",
    )
    events = relationship(
        "InvestigationEvent",
        back_populates="investigation",
        cascade="all, delete-orphan",
        order_by="InvestigationEvent.timestamp",
    )


class InvestigationEvent(Base):
    __tablename__ = "investigation_events"
    __table_args__ = (
        UniqueConstraint("investigation_id", "sequence_number", name="uq_investigation_events_inv_seq"),
    )

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(36),
        ForeignKey("investigations.id", ondelete="CASCADE"),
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

    investigation = relationship("Investigation", back_populates="events")


class InvestigationDocument(Base):
    __tablename__ = "investigation_documents"

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(36), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    audit_id = Column(
        String(36), ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_role = Column(String(64), default="Primary Report", nullable=False)
    added_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="documents")


class InvestigationFinding(Base):
    __tablename__ = "investigation_findings"

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(36), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    finding_code = Column(String(32), nullable=False)
    # cross_doc_contradiction | cross_doc_evidence | cross_doc_missing_info | reference_inconsistency
    finding_type = Column(String(64), nullable=False, index=True)
    title = Column(String(256), nullable=False)
    description = Column(Text, nullable=False)
    explanation = Column(Text, nullable=False)
    related_documents = Column(JSON, default=list)
    related_claims = Column(JSON, default=list)
    page_references = Column(JSON, default=list)
    conflicting_values = Column(JSON, default=list)

    # Risk intelligence
    risk_score = Column(Float, default=50.0, nullable=False)
    # Critical | High | Medium | Low | Informational
    risk_category = Column(String(32), default="Medium", nullable=False)
    risk_rationale = Column(Text, nullable=True)
    risk_override_reason = Column(Text, nullable=True)

    # Human review workflow
    # Open | Under review | Resolved | Rejected | Escalated
    review_status = Column(String(32), default="Open", nullable=False)
    assigned_reviewer = Column(String(128), nullable=True)
    due_date = Column(String(32), nullable=True)
    resolution_note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="findings")


class DocumentVersion(Base):
    __tablename__ = "document_versions"

    id = Column(String(64), primary_key=True, index=True)
    document_group_id = Column(String(64), nullable=False, index=True)
    audit_id = Column(
        String(36), ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_label = Column(String(64), nullable=False)
    document_filename = Column(String(512), nullable=False)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class DocumentComparison(Base):
    __tablename__ = "document_comparisons"

    id = Column(String(64), primary_key=True, index=True)
    document_group_id = Column(String(64), nullable=True)
    source_audit_id = Column(String(36), nullable=False)
    target_audit_id = Column(String(36), nullable=False)
    source_filename = Column(String(512), nullable=False)
    target_filename = Column(String(512), nullable=False)
    text_diff_summary = Column(JSON, default=dict)
    numerical_changes = Column(JSON, default=list)
    claim_changes = Column(JSON, default=list)
    evidence_changes = Column(JSON, default=dict)
    impact_summary = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ChatConversation(Base):
    __tablename__ = "chat_conversations"

    id = Column(String(64), primary_key=True, index=True)
    scope_type = Column(String(32), nullable=False, index=True)  # investigation | audit
    scope_id = Column(String(36), nullable=False, index=True)
    title = Column(String(256), default="Audit Assistant Session", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    messages = relationship(
        "ChatMessage",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="ChatMessage.created_at.asc()",
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id = Column(String(64), primary_key=True, index=True)
    conversation_id = Column(
        String(64), ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role = Column(String(16), nullable=False)  # user | assistant
    content = Column(Text, nullable=False)
    citations = Column(JSON, default=list)
    limitations = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    conversation = relationship("ChatConversation", back_populates="messages")


class ApprovalRecord(Base):
    __tablename__ = "approval_records"

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(36), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    previous_status = Column(String(64), nullable=False)
    new_status = Column(String(64), nullable=False)
    reviewer = Column(String(128), default="Lead Reviewer", nullable=False)
    comment = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="approvals")


class GeneratedReportVersion(Base):
    __tablename__ = "generated_report_versions"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=True, index=True)
    comparison_id = Column(
        String(64),
        ForeignKey("document_comparisons.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    baseline_audit_id = Column(String(36), nullable=False, index=True)
    updated_audit_id = Column(String(36), nullable=False, index=True)
    baseline_filename = Column(String(512), nullable=False)
    updated_filename = Column(String(512), nullable=False)
    # version_impact_report | updated_audit_report
    report_type = Column(String(48), nullable=False, index=True)
    report_title = Column(String(256), nullable=False)
    report_version_number = Column(Integer, default=1, nullable=False)
    report_version_label = Column(String(64), default="V1", nullable=False)
    generation_status = Column(String(32), default="completed", nullable=False)
    reviewer_approval_status = Column(String(64), default="Pending human review", nullable=False)
    generated_by = Column(String(256), nullable=True)
    report_payload_json = Column(JSON, default=dict)
    pdf_storage_ref = Column(String(1024), nullable=True)
    docx_storage_ref = Column(String(1024), nullable=True)
    pdf_size_bytes = Column(Integer, nullable=True)
    docx_size_bytes = Column(Integer, nullable=True)
    content_sha256 = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
