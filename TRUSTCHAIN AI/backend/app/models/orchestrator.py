from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Float, Integer, JSON, String, Text
from app.database.session import Base


def utcnow():
    return datetime.now(timezone.utc)


class InvestigationPlan(Base):
    __tablename__ = "investigation_plans"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    mode = Column(String(32), default="assisted", nullable=False)  # manual | assisted | autonomous
    status = Column(String(32), default="draft", nullable=False)  # draft | approved | running | paused | completed | cancelled | failed
    selected_domains = Column(JSON, default=list)
    selected_agents = Column(JSON, default=list)
    execution_limits = Column(JSON, default=dict)
    plan_summary = Column(Text, nullable=True)
    created_by = Column(String(256), nullable=True)
    approved_by = Column(String(256), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class InvestigationPlanTask(Base):
    __tablename__ = "investigation_plan_tasks"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    plan_id = Column(String(64), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    task_order = Column(Integer, nullable=False)
    stage_group = Column(Integer, default=1, nullable=False)  # Tasks in same stage_group can run in parallel
    agent_id = Column(String(64), nullable=False)
    task_name = Column(String(256), nullable=False)
    depends_on = Column(JSON, default=list)
    status = Column(String(32), default="queued", nullable=False)  # queued | running | completed | failed | cancelled | paused
    retry_count = Column(Integer, default=0, nullable=False)
    error_message = Column(Text, nullable=True)
    output_summary = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class AgentFinding(Base):
    __tablename__ = "agent_findings"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    plan_id = Column(String(64), nullable=False, index=True)
    task_id = Column(String(64), nullable=False, index=True)
    agent_id = Column(String(64), nullable=False, index=True)
    finding_code = Column(String(32), nullable=False)
    category = Column(String(64), nullable=False)
    description = Column(Text, nullable=False)
    evidence_references = Column(JSON, default=list)
    document_references = Column(JSON, default=list)
    source_references = Column(JSON, default=list)
    # Verified by evidence | Partially supported | Contradicted by evidence | Insufficient evidence | Pending verification
    verification_status = Column(String(64), default="Pending verification", nullable=False)
    confidence = Column(Float, default=0.5, nullable=False)
    uncertainty = Column(Text, nullable=True)
    limitations = Column(Text, nullable=True)
    recommended_action = Column(Text, nullable=True)
    human_review_status = Column(String(32), default="Pending", nullable=False)  # Pending | Accepted | Rejected
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class AgentVerification(Base):
    __tablename__ = "agent_verifications"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    finding_id = Column(String(64), nullable=False, index=True)
    verifier_agent_id = Column(String(64), default="adversarial_verifier", nullable=False)
    outcome = Column(String(64), nullable=False)
    evidence_checked = Column(JSON, default=list)
    rationale = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class AgentDisagreement(Base):
    __tablename__ = "agent_disagreements"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    finding_a_id = Column(String(64), nullable=False)
    finding_b_id = Column(String(64), nullable=True)
    disagreement_type = Column(String(64), nullable=False)
    description = Column(Text, nullable=False)
    resolving_evidence = Column(Text, nullable=True)
    status = Column(String(32), default="Unresolved", nullable=False)  # Unresolved | Resolved
    resolution_note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class InvestigationMemory(Base):
    __tablename__ = "investigation_memory"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    source_document = Column(String(512), nullable=True)
    memory_scope = Column(String(32), default="organization", nullable=False)  # task | investigation | organization
    memory_type = Column(String(64), nullable=False)
    content = Column(Text, nullable=False)
    verification_status = Column(String(64), default="Pending verification", nullable=False)
    is_invalidated = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
