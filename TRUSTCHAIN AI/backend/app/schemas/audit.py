from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel, Field


class AuditStageOut(BaseModel):
    id: str
    stage_order: int
    stage_key: str
    stage_name: str
    status: str
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    message: Optional[str] = None
    metrics: dict[str, Any] = Field(default_factory=dict)

    model_config = {"from_attributes": True}


class ClaimOut(BaseModel):
    id: str
    audit_id: str
    claim_code: str
    text: str
    category: str
    page_number: Optional[int] = None
    original_context: Optional[str] = None
    numerical_values: list[dict[str, Any]] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    dates: list[str] = Field(default_factory=list)
    priority: str
    status: str
    explanation: Optional[str] = None
    extraction_metadata: dict[str, Any] = Field(default_factory=dict)
    evidence_count: int = 0

    model_config = {"from_attributes": True}


class EvidenceOut(BaseModel):
    id: str
    audit_id: str
    claim_id: str
    claim_code: Optional[str] = None
    claim_text: Optional[str] = None
    evidence_code: str
    evidence_text: str
    source_document: str
    page_number: Optional[int] = None
    relationship_type: str
    similarity_score: float
    tfidf_score: Optional[float] = None
    semantic_score: Optional[float] = None
    hybrid_score: Optional[float] = None
    retrieval_method: Optional[str] = None
    nli_label: Optional[str] = None
    nli_entailment_score: Optional[float] = None
    nli_contradiction_score: Optional[float] = None
    nli_neutral_score: Optional[float] = None
    nli_model_name: Optional[str] = None
    verification_status: str
    rationale: Optional[str] = None
    source_metadata: dict[str, Any] = Field(default_factory=dict)

    model_config = {"from_attributes": True}


class AuditIssueOut(BaseModel):
    id: str
    audit_id: str
    issue_code: str
    issue_type: str
    title: str
    description: str
    explanation: str
    related_claims: list[str] = Field(default_factory=list)
    page_references: list[int] = Field(default_factory=list)
    conflicting_values: list[dict[str, Any]] = Field(default_factory=list)
    priority: str
    review_status: str
    what_to_review: Optional[str] = None

    model_config = {"from_attributes": True}


class MissingInformationOut(BaseModel):
    id: str
    audit_id: str
    gap_code: str
    title: str
    description: str
    why_it_matters: str
    category: str
    priority: str
    related_claims: list[str] = Field(default_factory=list)
    page_context: Optional[str] = None
    availability_note: str

    model_config = {"from_attributes": True}


class AuditSummaryOut(BaseModel):
    id: str
    document_filename: str
    file_type: str
    file_size: int
    page_count: Optional[int] = None
    upload_timestamp: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    processing_status: str
    assessment: Optional[str] = None
    analysis_mode: str
    error_message: Optional[str] = None
    claims_count: int = 0
    evidence_count: int = 0
    issues_count: int = 0
    missing_count: int = 0
    summary_data: dict[str, Any] = Field(default_factory=dict)

    model_config = {"from_attributes": True}


class AuditDetailOut(AuditSummaryOut):
    document_metadata: dict[str, Any] = Field(default_factory=dict)
    extraction_quality: dict[str, Any] = Field(default_factory=dict)
    embedding_model: Optional[str] = None
    nli_model: Optional[str] = None
    retrieval_config: dict[str, Any] = Field(default_factory=dict)
    recommendations: list[dict[str, Any]] = Field(default_factory=list)
    stages: list[AuditStageOut] = Field(default_factory=list)


class AuditResultsOut(BaseModel):
    audit: AuditDetailOut
    claims: list[ClaimOut]
    evidence: list[EvidenceOut]
    issues: list[AuditIssueOut]
    missing_information: list[MissingInformationOut]


class DashboardStatsOut(BaseModel):
    total_reports_audited: int
    claims_analyzed: int
    reports_requiring_review: int
    contradictions_detected: int
    total_findings_reviewed: int = 0
    confirmed_findings: int = 0
    false_positives: int = 0
    audits_with_feedback: int = 0
    status_breakdown: list[dict[str, Any]]
    recent_activity: list[dict[str, Any]]
    recent_reports: list[AuditSummaryOut]


class GraphNodeOut(BaseModel):
    id: str
    node_type: str  # report | claim | evidence | source | contradiction | missing_info | assessment
    label: str
    subtitle: Optional[str] = None
    data: dict[str, Any] = Field(default_factory=dict)


class GraphEdgeOut(BaseModel):
    id: str
    source: str
    target: str
    relationship: str
    label: str
    edge_type: str = "default"  # contains | supports | contradicts | references | missing | contributes


class EvidenceGraphOut(BaseModel):
    audit_id: str
    nodes: list[GraphNodeOut]
    edges: list[GraphEdgeOut]
    stats: dict[str, int]


class SourceOut(BaseModel):
    id: str
    audit_id: str
    source_code: str
    name: str
    category: str
    verification_status: str
    verification_note: Optional[str] = None
    verification_timestamp: Optional[datetime] = None
    page_references: list[int] = Field(default_factory=list)
    related_claims: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    source_metadata: dict[str, Any] = Field(default_factory=dict)

    model_config = {"from_attributes": True}


class ProvenanceRecordOut(BaseModel):
    id: str
    entity_type: str
    entity_id: str
    entity_code: str
    document_id: str
    source_id: Optional[str] = None
    page_number: Optional[int] = None
    original_context: Optional[str] = None
    extraction_method: str
    verification_status: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ProvenanceBundleOut(BaseModel):
    audit_id: str
    document_filename: str
    sources: list[SourceOut]
    claim_provenance: list[ProvenanceRecordOut]
    evidence_provenance: list[ProvenanceRecordOut]
    verification_limitation_note: str


class PageContentOut(BaseModel):
    audit_id: str
    page_number: int
    chunks: list[dict[str, Any]]


class AuditEventOut(BaseModel):
    id: str
    audit_id: str
    event_type: str
    actor: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime

    model_config = {"from_attributes": True}


class DecisionTraceOut(BaseModel):
    audit_id: str
    document_id: str
    document: str
    document_hash: Optional[str] = None
    document_metadata: dict[str, Any] = Field(default_factory=dict)
    assessment: Optional[str] = None
    claims_analyzed: int
    evidence_matched: int
    contradictions_detected: int
    missing_information: int
    analysis_mode: str
    model_provider: Optional[str] = None
    model_name: Optional[str] = None
    model_version: str
    prompt_version: str
    audit_timestamp: datetime
    completed_at: Optional[datetime] = None
    processing_duration_seconds: Optional[float] = None
    audit_status: str
    stages: list[AuditStageOut]
    events: list[AuditEventOut]
    structured_record: dict[str, Any]


class FeedbackCreateIn(BaseModel):
    finding_id: str
    finding_code: Optional[str] = None
    finding_type: str
    feedback_category: str
    reviewer_comment: Optional[str] = None
    reviewer_identifier: str = "Lead Reviewer"
    verification_status: str = "Verified"


class FeedbackOut(BaseModel):
    id: str
    audit_id: str
    finding_id: str
    finding_code: Optional[str] = None
    finding_type: str
    feedback_category: str
    reviewer_comment: Optional[str] = None
    reviewer_identifier: str
    verification_status: str
    error_domain: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class FeedbackAnalyticsOut(BaseModel):
    total_findings_reviewed: int
    verified_sample_size: int
    confirmed_findings: int
    unconfirmed_findings: int
    false_positives: int
    missed_issues: int
    audits_with_feedback: int
    metrics_available: bool
    metrics_note: str
    precision: Optional[float] = None
    recall: Optional[float] = None
    f1_score: Optional[float] = None
    false_positive_rate: Optional[float] = None
    false_negative_rate: Optional[float] = None
    claim_extraction_accuracy: Optional[float] = None
    evidence_classification_accuracy: Optional[float] = None
    feedback_distribution: list[dict[str, Any]]
    error_categories: list[dict[str, Any]]
    performance_over_time: list[dict[str, Any]]
    recent_feedback: list[FeedbackOut]


# --- PHASE 3 SCHEMAS ---


class ExtractionQualityOut(BaseModel):
    audit_id: str
    file_type: str
    page_count: Optional[int] = None
    ocr_used: bool = False
    ocr_engine: Optional[str] = None
    ocr_pages: list[int] = Field(default_factory=list)
    tables_extracted: int = 0
    warnings: list[str] = Field(default_factory=list)
    pages_detail: list[dict[str, Any]] = Field(default_factory=list)


class ModelRegistryOut(BaseModel):
    active_llm_provider: str
    active_llm_model: Optional[str] = None
    model_version: str
    prompt_version: str
    embedding_model: str
    embedding_backend: str
    nli_model: str
    nli_backend: str
    ocr_backend: str
    retrieval_config: dict[str, Any]


class ModelEvaluationOut(BaseModel):
    id: str
    model_version: str
    model_provider: Optional[str] = None
    embedding_model: Optional[str] = None
    nli_model: Optional[str] = None
    retrieval_config: Optional[dict[str, Any]] = Field(default_factory=dict)
    sample_size: int
    precision: Optional[float] = None
    recall: Optional[float] = None
    f1_score: Optional[float] = None
    brier_score: Optional[float] = None
    expected_calibration_error: Optional[float] = None
    metrics_payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    model_config = {"from_attributes": True}


class CalibrationOverviewOut(BaseModel):
    sample_size: int
    brier_score: Optional[float] = None
    expected_calibration_error: Optional[float] = None
    reliability_bins: list[dict[str, Any]] = Field(default_factory=list)
    confusion_matrix: dict[str, int] = Field(default_factory=dict)
    note: str


class ProviderStatusOut(BaseModel):
    configured_provider: str
    active_mode: str
    ai_available: bool
    model_name: Optional[str] = None
    has_openai_key: bool
    has_gemini_key: bool
    has_anthropic_key: bool
    note: str


class ProviderUpdateIn(BaseModel):
    llm_provider: Optional[str] = None
    openai_api_key: Optional[str] = None
    gemini_api_key: Optional[str] = None
    anthropic_api_key: Optional[str] = None
