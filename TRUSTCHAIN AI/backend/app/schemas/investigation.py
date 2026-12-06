from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel, Field


class InvestigationCreateIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=256)
    description: Optional[str] = None
    execution_mode: Optional[str] = Field(default=None, pattern="^(assisted|autonomous)$")
    selected_domains: Optional[list[str]] = None


class InvestigationAnalyzeIn(BaseModel):
    mode: Optional[str] = Field(default=None, pattern="^(assisted|autonomous)$")
    domains: Optional[list[str]] = None
    run_domain_engines: bool = False
    create_assisted_plan: bool = False


class InvestigationDocumentOut(BaseModel):
    id: str
    investigation_id: str
    audit_id: str
    document_role: str
    added_at: datetime
    document_filename: str
    file_type: str
    page_count: Optional[int] = None
    processing_status: str
    assessment: Optional[str] = None
    claims_count: int = 0


class InvestigationFindingOut(BaseModel):
    id: str
    investigation_id: str
    finding_code: str
    finding_type: str
    title: str
    description: str
    explanation: str
    related_documents: list[str] = Field(default_factory=list)
    related_claims: list[str] = Field(default_factory=list)
    page_references: list[dict[str, Any]] = Field(default_factory=list)
    conflicting_values: list[dict[str, Any]] = Field(default_factory=list)
    risk_score: float
    risk_category: str
    risk_rationale: Optional[str] = None
    risk_override_reason: Optional[str] = None
    review_status: str
    assigned_reviewer: Optional[str] = None
    due_date: Optional[str] = None
    resolution_note: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ApprovalRecordOut(BaseModel):
    id: str
    investigation_id: str
    previous_status: str
    new_status: str
    reviewer: str
    comment: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class InvestigationOut(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    processing_status: str
    assessment: Optional[str] = None
    approval_status: str
    summary_data: dict[str, Any] = Field(default_factory=dict)
    recommendations: list[dict[str, Any]] = Field(default_factory=list)
    error_message: Optional[str] = None
    documents: list[InvestigationDocumentOut] = Field(default_factory=list)
    findings_count: int = 0


class InvestigationResultsOut(BaseModel):
    investigation: InvestigationOut
    findings: list[InvestigationFindingOut]
    claims: list[dict[str, Any]]
    approvals: list[ApprovalRecordOut]
    domain_runs: list[dict[str, Any]] = Field(default_factory=list)
    orchestration: Optional[dict[str, Any]] = None


class ChatQuestionIn(BaseModel):
    question: str = Field(..., min_length=2)
    audit_id_filter: Optional[str] = None


class ChatMessageOut(BaseModel):
    id: str
    role: str
    content: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    limitations: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ChatConversationOut(BaseModel):
    id: str
    scope_type: str
    scope_id: str
    title: str
    messages: list[ChatMessageOut] = Field(default_factory=list)


class DocumentVersionIn(BaseModel):
    version_label: str = Field(..., min_length=1, max_length=64)
    document_group_id: Optional[str] = None
    notes: Optional[str] = None


class DocumentVersionOut(BaseModel):
    id: str
    document_group_id: str
    audit_id: str
    version_label: str
    document_filename: str
    notes: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class DocumentCompareIn(BaseModel):
    source_audit_id: str
    target_audit_id: str
    document_group_id: Optional[str] = None


class DocumentComparisonOut(BaseModel):
    id: str
    document_group_id: Optional[str] = None
    source_audit_id: str
    target_audit_id: str
    source_filename: str
    target_filename: str
    text_diff_summary: dict[str, Any]
    numerical_changes: list[dict[str, Any]]
    claim_changes: list[dict[str, Any]]
    evidence_changes: dict[str, Any]
    impact_summary: dict[str, Any]
    created_at: datetime

    model_config = {"from_attributes": True}


class FindingReviewIn(BaseModel):
    review_status: str  # Open | Under review | Resolved | Rejected | Escalated
    assigned_reviewer: Optional[str] = None
    due_date: Optional[str] = None
    resolution_note: Optional[str] = None
    reviewer_identifier: str = "Lead Reviewer"


class RiskOverrideIn(BaseModel):
    risk_category: str  # Critical | High | Medium | Low | Informational
    reason: str = Field(..., min_length=3)
    reviewer_identifier: str = "Lead Reviewer"


class InvestigationApprovalIn(BaseModel):
    approval_status: str  # Pending review | In review | Approved | Rejected | Approval with conditions
    comment: Optional[str] = None
    reviewer: str = "Lead Reviewer"
