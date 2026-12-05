from datetime import datetime
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class GenerateVersionReportIn(BaseModel):
    source_audit_id: str = Field(..., min_length=1, max_length=64)
    target_audit_id: str = Field(..., min_length=1, max_length=64)
    comparison_id: Optional[str] = Field(default=None, max_length=64)
    investigation_id: Optional[str] = Field(default=None, max_length=64)
    regenerate_from_report_id: Optional[str] = Field(default=None, max_length=64)


class GeneratedReportSummaryOut(BaseModel):
    id: str
    organization_id: str
    investigation_id: Optional[str] = None
    comparison_id: Optional[str] = None
    baseline_audit_id: str
    updated_audit_id: str
    baseline_filename: str
    updated_filename: str
    report_type: Literal["version_impact_report", "updated_audit_report"] | str
    report_title: str
    report_version_number: int
    report_version_label: str
    generation_status: str
    reviewer_approval_status: str
    generated_by: Optional[str] = None
    pdf_size_bytes: Optional[int] = None
    docx_size_bytes: Optional[int] = None
    has_pdf: bool = False
    has_docx: bool = False
    content_sha256: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class GeneratedReportDetailOut(GeneratedReportSummaryOut):
    report_payload_json: dict[str, Any] = Field(default_factory=dict)


class SignedDownloadUrlOut(BaseModel):
    report_id: str
    format: Literal["pdf", "docx"]
    download_url: str
    expires_in_seconds: int
    storage_backend: str
