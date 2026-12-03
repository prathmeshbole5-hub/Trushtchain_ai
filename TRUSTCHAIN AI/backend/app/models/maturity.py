from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Float, Index, Integer, JSON, String, Text, text
from app.database.session import Base


def utcnow():
    return datetime.now(timezone.utc)


class EvaluationDatasetVersion(Base):
    __tablename__ = "evaluation_dataset_versions"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    dataset_key = Column(String(64), nullable=False, index=True)
    name = Column(String(256), nullable=False)
    domain = Column(String(64), nullable=False)
    version = Column(String(32), nullable=False)
    description = Column(Text, nullable=True)
    document_references = Column(JSON, default=list)
    document_hashes = Column(JSON, default=dict)
    source_licensing = Column(String(256), nullable=True)
    annotation_status = Column(String(32), default="Pending", nullable=False)  # Pending | In Review | Annotated | Approved
    reviewer_identity = Column(String(256), nullable=True)
    validation_status = Column(String(32), default="Draft", nullable=False)  # Draft | Approved
    split = Column(String(32), default="validation", nullable=False)  # development | validation | test
    changelog = Column(JSON, default=list)
    created_by = Column(String(256), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class EvaluationSample(Base):
    __tablename__ = "evaluation_samples"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    dataset_id = Column(String(64), nullable=False, index=True)
    sample_code = Column(String(32), nullable=False)
    domain = Column(String(64), default="general", nullable=False)
    source_document = Column(String(512), nullable=True)
    page_number = Column(Integer, nullable=True)
    input_text = Column(Text, nullable=False)
    evidence_passage = Column(Text, nullable=True)
    expected_label = Column(String(64), nullable=False)
    expected_output = Column(JSON, default=dict)
    severity = Column(String(32), default="Medium", nullable=False)
    citation_expected = Column(String(512), nullable=True)
    annotation_source = Column(String(64), default="curated_fixture", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class EvaluationAnnotation(Base):
    __tablename__ = "evaluation_annotations"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    sample_id = Column(String(64), nullable=False, index=True)
    reviewer_email = Column(String(256), nullable=False)
    ground_truth_label = Column(String(64), nullable=False)
    status = Column(String(32), default="Annotated", nullable=False)  # Pending | In Review | Annotated | Approved
    claim_correct = Column(Boolean, nullable=True)
    extraction_incorrect = Column(Boolean, default=False, nullable=False)
    unsupported_claim = Column(Boolean, default=False, nullable=False)
    missing_evidence = Column(Boolean, default=False, nullable=False)
    citation_correct = Column(Boolean, nullable=True)
    severity = Column(String(32), default="Medium", nullable=False)
    is_ambiguous = Column(Boolean, default=False, nullable=False)
    comment = Column(Text, nullable=True)
    reviewer_notes = Column(Text, nullable=True)
    approved = Column(Boolean, default=False, nullable=False)
    approved_by = Column(String(256), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    supersedes_annotation_id = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class EvaluationRunDetail(Base):
    __tablename__ = "evaluation_run_details"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    dataset_id = Column(String(64), nullable=False, index=True)
    workflow_name = Column(String(64), nullable=False)  # phase6_single_engine | phase7_multi_agent | phase7_adversarial | phase8_verified
    app_version = Column(String(64), nullable=True)
    model_provider = Column(String(64), nullable=True)
    model_identifier = Column(String(128), nullable=True)
    model_version = Column(String(64), nullable=True)
    prompt_version = Column(String(64), nullable=True)
    retrieval_config = Column(JSON, default=dict)
    dataset_version = Column(String(32), nullable=True)
    domain = Column(String(64), nullable=True)
    execution_config = Column(JSON, default=dict)
    sample_size = Column(Integer, nullable=False)
    metrics_json = Column(JSON, default=dict)
    cost_usd = Column(Float, default=0.0, nullable=False)
    avg_latency_ms = Column(Float, default=0.0, nullable=False)
    executed_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class AgentWorkerLease(Base):
    __tablename__ = "agent_worker_leases"
    __table_args__ = (
        Index(
            "uq_agent_worker_leases_active_task",
            "task_id",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        ),
    )

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    task_id = Column(String(64), nullable=False, index=True)
    worker_id = Column(String(64), nullable=False)
    status = Column(String(32), default="active", nullable=False)  # active | released | expired
    lease_expires_at = Column(DateTime(timezone=True), nullable=False)
    heartbeat_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class AgentExecutionCheckpoint(Base):
    __tablename__ = "agent_execution_checkpoints"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    plan_id = Column(String(64), nullable=False, index=True)
    last_completed_stage = Column(Integer, default=0, nullable=False)
    completed_task_ids = Column(JSON, default=list)
    event_sequence = Column(Integer, default=0, nullable=False)
    checkpoint_data = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class InvestigationCostRecord(Base):
    __tablename__ = "investigation_cost_records"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=True, index=True)
    task_type = Column(String(64), nullable=False)
    provider = Column(String(64), nullable=False)
    model_name = Column(String(128), nullable=False)
    prompt_version = Column(String(64), nullable=False)
    input_tokens = Column(Integer, default=0, nullable=False)
    output_tokens = Column(Integer, default=0, nullable=False)
    estimated_cost_usd = Column(Float, default=0.0, nullable=False)
    cost_source = Column(String(64), default="estimated_pricing_table", nullable=False)
    duration_ms = Column(Float, default=0.0, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class InvestigationBudget(Base):
    __tablename__ = "investigation_budgets"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, unique=True, index=True)
    max_tokens = Column(Integer, default=100000, nullable=False)
    max_model_calls = Column(Integer, default=50, nullable=False)
    max_cost_usd = Column(Float, default=2.0, nullable=False)
    max_duration_seconds = Column(Integer, default=300, nullable=False)
    warning_threshold_pct = Column(Integer, default=80, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class CacheEntry(Base):
    __tablename__ = "cache_entries"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    cache_key = Column(String(128), nullable=False, index=True)
    namespace = Column(String(64), nullable=False)
    content_hash = Column(String(64), nullable=False)
    model_version = Column(String(64), nullable=False)
    prompt_version = Column(String(64), nullable=False)
    payload_json = Column(JSON, default=dict)
    hits = Column(Integer, default=0, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class RedTeamExecution(Base):
    __tablename__ = "red_team_executions"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    case_code = Column(String(32), nullable=False)
    attack_category = Column(String(64), nullable=False)
    test_sample = Column(Text, nullable=False)
    expected_behavior = Column(Text, nullable=False)
    actual_behavior = Column(Text, nullable=False)
    passed = Column(Boolean, default=True, nullable=False)
    severity = Column(String(32), default="High", nullable=False)
    affected_agent = Column(String(64), nullable=False)
    remediation_status = Column(String(32), default="Mitigated", nullable=False)
    executed_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ExecutiveReport(Base):
    __tablename__ = "executive_reports"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    title = Column(String(256), nullable=False)
    date_range_label = Column(String(128), nullable=False)
    report_json = Column(JSON, default=dict)
    generated_by = Column(String(256), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ScheduledReport(Base):
    __tablename__ = "scheduled_reports"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    frequency = Column(String(32), nullable=False)  # weekly | monthly | quarterly
    channel = Column(String(128), default="in_app_executive_feed", nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_by = Column(String(256), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
