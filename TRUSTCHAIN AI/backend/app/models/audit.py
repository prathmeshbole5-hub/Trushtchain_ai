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


class Audit(Base):
    __tablename__ = "audits"

    id = Column(String(36), primary_key=True, index=True)
    organization_id = Column(String(36), default="ORG-DEFAULT", nullable=False, index=True)
    document_filename = Column(String(512), nullable=False)
    file_type = Column(String(32), nullable=False)
    file_size = Column(Integer, nullable=False, default=0)
    file_path = Column(String(1024), nullable=False)
    page_count = Column(Integer, nullable=True)
    upload_timestamp = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # queued | processing | completed | failed
    processing_status = Column(String(32), default="queued", nullable=False, index=True)
    # Evidence-supported | Review required | Significant concerns
    assessment = Column(String(64), nullable=True, index=True)
    analysis_mode = Column(String(64), default="heuristic_fallback", nullable=False)
    document_hash = Column(String(64), nullable=True)
    model_provider = Column(String(64), nullable=True)
    model_name = Column(String(128), nullable=True)
    model_version = Column(String(64), default="3.0", nullable=False)
    prompt_version = Column(String(64), default="v3.0-phase3", nullable=False)
    embedding_model = Column(String(128), nullable=True)
    nli_model = Column(String(128), nullable=True)
    retrieval_config = Column(JSON, default=dict)
    extraction_quality = Column(JSON, default=dict)
    error_message = Column(Text, nullable=True)

    document_metadata = Column(JSON, default=dict)
    summary_data = Column(JSON, default=dict)
    recommendations = Column(JSON, default=list)

    claims = relationship("Claim", back_populates="audit", cascade="all, delete-orphan")
    evidence_items = relationship("Evidence", back_populates="audit", cascade="all, delete-orphan")
    issues = relationship("AuditIssue", back_populates="audit", cascade="all, delete-orphan")
    missing_items = relationship("MissingInformation", back_populates="audit", cascade="all, delete-orphan")
    stages = relationship("AuditStage", back_populates="audit", cascade="all, delete-orphan", order_by="AuditStage.stage_order")
    chunks = relationship("DocumentChunk", back_populates="audit", cascade="all, delete-orphan")
    sources = relationship("Source", back_populates="audit", cascade="all, delete-orphan")
    feedback_items = relationship("AuditFeedback", back_populates="audit", cascade="all, delete-orphan")
    events = relationship("AuditEvent", back_populates="audit", cascade="all, delete-orphan", order_by="AuditEvent.timestamp")


class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    id = Column(String(64), primary_key=True, index=True)
    audit_id = Column(String(36), ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    chunk_index = Column(Integer, nullable=False)
    page_number = Column(Integer, nullable=True)
    section_title = Column(String(256), nullable=True)
    text = Column(Text, nullable=False)
    char_count = Column(Integer, nullable=False, default=0)

    audit = relationship("Audit", back_populates="chunks")


class Claim(Base):
    __tablename__ = "claims"

    id = Column(String(64), primary_key=True, index=True)
    audit_id = Column(String(36), ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    claim_code = Column(String(32), nullable=False)
    text = Column(Text, nullable=False)
    category = Column(String(64), nullable=False, index=True)
    page_number = Column(Integer, nullable=True)
    original_context = Column(Text, nullable=True)
    numerical_values = Column(JSON, default=list)
    entities = Column(JSON, default=list)
    dates = Column(JSON, default=list)
    priority = Column(String(32), default="medium", nullable=False)
    # Supported by available evidence | Partially supported | Contradicted by available evidence | Unverified | Needs review
    status = Column(String(64), default="Unverified", nullable=False)
    explanation = Column(Text, nullable=True)
    extraction_metadata = Column(JSON, default=dict)

    audit = relationship("Audit", back_populates="claims")
    evidence_items = relationship("Evidence", back_populates="claim", cascade="all, delete-orphan")


class Evidence(Base):
    __tablename__ = "evidence"

    id = Column(String(64), primary_key=True, index=True)
    audit_id = Column(String(36), ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    claim_id = Column(String(64), ForeignKey("claims.id", ondelete="CASCADE"), nullable=False, index=True)
    evidence_code = Column(String(32), nullable=False)
    evidence_text = Column(Text, nullable=False)
    source_document = Column(String(512), nullable=False)
    page_number = Column(Integer, nullable=True)
    # Supporting | Contradicting | Neutral | Insufficient to determine
    relationship_type = Column(String(64), nullable=False, default="Neutral")
    similarity_score = Column(Float, nullable=False, default=0.0)
    tfidf_score = Column(Float, nullable=True)
    semantic_score = Column(Float, nullable=True)
    hybrid_score = Column(Float, nullable=True)
    retrieval_method = Column(String(64), nullable=True)
    nli_label = Column(String(32), nullable=True)
    nli_entailment_score = Column(Float, nullable=True)
    nli_contradiction_score = Column(Float, nullable=True)
    nli_neutral_score = Column(Float, nullable=True)
    nli_model_name = Column(String(128), nullable=True)
    verification_status = Column(String(64), nullable=False, default="Matched via TF-IDF")
    rationale = Column(Text, nullable=True)
    source_metadata = Column(JSON, default=dict)

    audit = relationship("Audit", back_populates="evidence_items")
    claim = relationship("Claim", back_populates="evidence_items")


class AuditIssue(Base):
    __tablename__ = "audit_issues"

    id = Column(String(64), primary_key=True, index=True)
    audit_id = Column(String(36), ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    issue_code = Column(String(32), nullable=False)
    issue_type = Column(String(64), nullable=False)
    title = Column(String(256), nullable=False)
    description = Column(Text, nullable=False)
    explanation = Column(Text, nullable=False)
    related_claims = Column(JSON, default=list)
    page_references = Column(JSON, default=list)
    conflicting_values = Column(JSON, default=list)
    priority = Column(String(32), default="high", nullable=False)
    review_status = Column(String(64), default="Needs Review", nullable=False)
    what_to_review = Column(Text, nullable=True)

    audit = relationship("Audit", back_populates="issues")


class MissingInformation(Base):
    __tablename__ = "missing_information"

    id = Column(String(64), primary_key=True, index=True)
    audit_id = Column(String(36), ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    gap_code = Column(String(32), nullable=False)
    title = Column(String(256), nullable=False)
    description = Column(Text, nullable=False)
    why_it_matters = Column(Text, nullable=False)
    category = Column(String(64), nullable=False)
    priority = Column(String(32), default="medium", nullable=False)
    related_claims = Column(JSON, default=list)
    page_context = Column(String(256), nullable=True)
    availability_note = Column(String(256), default="Not located in the analyzed document.", nullable=False)

    audit = relationship("Audit", back_populates="missing_items")


class AuditStage(Base):
    __tablename__ = "audit_stages"

    id = Column(String(64), primary_key=True, index=True)
    audit_id = Column(String(36), ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    stage_order = Column(Integer, nullable=False)
    stage_key = Column(String(64), nullable=False)
    stage_name = Column(String(128), nullable=False)
    # pending | in_progress | completed | failed
    status = Column(String(32), default="pending", nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    message = Column(Text, nullable=True)
    metrics = Column(JSON, default=dict)

    audit = relationship("Audit", back_populates="stages")


class Source(Base):
    __tablename__ = "sources"

    id = Column(String(64), primary_key=True, index=True)
    audit_id = Column(String(36), ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    source_code = Column(String(32), nullable=False)
    name = Column(String(512), nullable=False)
    # Internal document | Attached reference | External source | User-provided source | Unverified reference
    category = Column(String(64), nullable=False, default="Internal document")
    # Verified | Not independently verified | Not checked | Verification failed | Unavailable
    verification_status = Column(String(64), nullable=False, default="Not independently verified")
    verification_note = Column(Text, nullable=True)
    verification_timestamp = Column(DateTime(timezone=True), nullable=True)
    page_references = Column(JSON, default=list)
    related_claims = Column(JSON, default=list)
    evidence_references = Column(JSON, default=list)
    source_metadata = Column(JSON, default=dict)

    audit = relationship("Audit", back_populates="sources")


class Provenance(Base):
    __tablename__ = "provenance_records"

    id = Column(String(64), primary_key=True, index=True)
    audit_id = Column(String(36), ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_type = Column(String(32), nullable=False)  # claim | evidence
    entity_id = Column(String(64), nullable=False, index=True)
    entity_code = Column(String(32), nullable=False)
    document_id = Column(String(36), nullable=False)
    source_id = Column(String(64), nullable=True)
    page_number = Column(Integer, nullable=True)
    original_context = Column(Text, nullable=True)
    extraction_method = Column(String(128), nullable=False)
    verification_status = Column(String(64), nullable=False, default="Not independently verified")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class AuditFeedback(Base):
    __tablename__ = "audit_feedback"

    id = Column(String(64), primary_key=True, index=True)
    audit_id = Column(String(36), ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    finding_id = Column(String(64), nullable=False, index=True)
    finding_code = Column(String(32), nullable=True)
    finding_type = Column(String(32), nullable=False)  # claim | evidence | contradiction | missing_info | assessment
    # Finding confirmed | Finding not confirmed | False positive | Missed issue | Incorrect claim extraction | Incorrect evidence match | Incorrect classification | Incorrect assessment
    feedback_category = Column(String(64), nullable=False)
    reviewer_comment = Column(Text, nullable=True)
    reviewer_identifier = Column(String(128), default="Lead Reviewer", nullable=False)
    verification_status = Column(String(32), default="Verified", nullable=False)  # Verified | Pending
    error_domain = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    audit = relationship("Audit", back_populates="feedback_items")


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        UniqueConstraint("audit_id", "sequence_number", name="uq_audit_events_audit_seq"),
    )

    id = Column(String(64), primary_key=True, index=True)
    audit_id = Column(String(36), ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(64), nullable=False)
    actor = Column(String(128), default="system", nullable=False)
    message = Column(Text, nullable=False)
    details = Column(JSON, default=dict)
    timestamp = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    sequence_number = Column(Integer, nullable=True)
    payload_hash = Column(String(64), nullable=True)
    previous_hash = Column(String(64), nullable=True)
    current_hash = Column(String(64), nullable=True)

    audit = relationship("Audit", back_populates="events")


class ModelEvaluation(Base):
    __tablename__ = "model_evaluations"

    id = Column(String(64), primary_key=True, index=True)
    model_version = Column(String(64), nullable=False)
    model_provider = Column(String(64), nullable=True)
    embedding_model = Column(String(128), nullable=True)
    nli_model = Column(String(128), nullable=True)
    retrieval_config = Column(JSON, default=dict)
    sample_size = Column(Integer, nullable=False, default=0)
    precision = Column(Float, nullable=True)
    recall = Column(Float, nullable=True)
    f1_score = Column(Float, nullable=True)
    brier_score = Column(Float, nullable=True)
    expected_calibration_error = Column(Float, nullable=True)
    metrics_payload = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
