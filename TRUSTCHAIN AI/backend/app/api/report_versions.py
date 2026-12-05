from typing import Literal, Optional
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session
from app.core.security import AuthContext, require_permission
from app.database.session import get_db
from app.models.investigation import GeneratedReportVersion
from app.schemas.report_version import (
    GenerateVersionReportIn,
    GeneratedReportDetailOut,
    GeneratedReportSummaryOut,
    SignedDownloadUrlOut,
)
from app.services.report_version_service import report_version_service

router = APIRouter()


def _to_summary(row: GeneratedReportVersion) -> GeneratedReportSummaryOut:
    return GeneratedReportSummaryOut(
        id=row.id,
        organization_id=row.organization_id,
        investigation_id=row.investigation_id,
        comparison_id=row.comparison_id,
        baseline_audit_id=row.baseline_audit_id,
        updated_audit_id=row.updated_audit_id,
        baseline_filename=row.baseline_filename,
        updated_filename=row.updated_filename,
        report_type=row.report_type,
        report_title=row.report_title,
        report_version_number=row.report_version_number,
        report_version_label=row.report_version_label,
        generation_status=row.generation_status,
        reviewer_approval_status=row.reviewer_approval_status,
        generated_by=row.generated_by,
        pdf_size_bytes=row.pdf_size_bytes,
        docx_size_bytes=row.docx_size_bytes,
        has_pdf=bool(row.pdf_storage_ref),
        has_docx=bool(row.docx_storage_ref),
        content_sha256=row.content_sha256,
        created_at=row.created_at,
    )


def _to_detail(row: GeneratedReportVersion) -> GeneratedReportDetailOut:
    base = _to_summary(row)
    return GeneratedReportDetailOut(
        **base.model_dump(),
        report_payload_json=row.report_payload_json or {},
    )


@router.post("/reports/impact/generate", response_model=GeneratedReportDetailOut)
def generate_impact_report(
    payload: GenerateVersionReportIn,
    ctx: AuthContext = Depends(require_permission("export_reports")),
    db: Session = Depends(get_db),
):
    rec = report_version_service.generate_and_store_report(
        db,
        ctx.organization_id,
        ctx.user.email,
        report_type="version_impact_report",
        source_audit_id=payload.source_audit_id,
        target_audit_id=payload.target_audit_id,
        comparison_id=payload.comparison_id,
        explicit_investigation_id=payload.investigation_id,
    )
    return _to_detail(rec)


@router.post("/reports/audit/generate", response_model=GeneratedReportDetailOut)
def generate_updated_audit_report(
    payload: GenerateVersionReportIn,
    ctx: AuthContext = Depends(require_permission("export_reports")),
    db: Session = Depends(get_db),
):
    rec = report_version_service.generate_and_store_report(
        db,
        ctx.organization_id,
        ctx.user.email,
        report_type="updated_audit_report",
        source_audit_id=payload.source_audit_id,
        target_audit_id=payload.target_audit_id,
        comparison_id=payload.comparison_id,
        explicit_investigation_id=payload.investigation_id,
    )
    return _to_detail(rec)


@router.get("/reports/versions", response_model=list[GeneratedReportSummaryOut])
def list_report_versions(
    source_audit_id: Optional[str] = Query(default=None),
    target_audit_id: Optional[str] = Query(default=None),
    investigation_id: Optional[str] = Query(default=None),
    report_type: Optional[str] = Query(default=None),
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rows = report_version_service.list_report_versions(
        db,
        ctx.organization_id,
        source_audit_id=source_audit_id,
        target_audit_id=target_audit_id,
        investigation_id=investigation_id,
        report_type=report_type,
    )
    return [_to_summary(r) for r in rows]


@router.get("/reports/{report_id}", response_model=GeneratedReportDetailOut)
def get_report_version(
    report_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rec = report_version_service.get_report(db, ctx.organization_id, report_id)
    return _to_detail(rec)


@router.get("/reports/{report_id}/download")
def download_report_version(
    report_id: str,
    format: Literal["pdf", "docx"] = Query(default="pdf"),
    ctx: AuthContext = Depends(require_permission("export_reports")),
    db: Session = Depends(get_db),
):
    rec, file_bytes = report_version_service.read_artifact_bytes(
        db, ctx.organization_id, report_id, format, ctx.user.email
    )
    safe_label = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in rec.report_title)
    filename = f"{safe_label}_{rec.id}.{format}"
    media_type = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return Response(
        content=file_bytes,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Report-ID": rec.id,
            "X-Report-Version": rec.report_version_label,
        },
    )


@router.get("/reports/{report_id}/signed-url", response_model=SignedDownloadUrlOut)
def get_report_signed_url(
    report_id: str,
    format: Literal["pdf", "docx"] = Query(default="pdf"),
    ctx: AuthContext = Depends(require_permission("export_reports")),
    db: Session = Depends(get_db),
):
    return report_version_service.get_signed_download_url(db, ctx.organization_id, report_id, format)
