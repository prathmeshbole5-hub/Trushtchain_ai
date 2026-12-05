import asyncio
import hashlib
import uuid
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy import case, func
from sqlalchemy.orm import Session, defer, selectinload
from app.core.config import settings
from app.core.llm_provider import llm_provider
from app.core.security import AuthContext, require_permission
from app.database.session import get_db
from app.models.audit import Audit, AuditFeedback, AuditIssue, Claim, Evidence, MissingInformation
from app.schemas.audit import (
    AuditDetailOut,
    AuditIssueOut,
    AuditResultsOut,
    AuditStageOut,
    AuditSummaryOut,
    CalibrationOverviewOut,
    ClaimOut,
    DashboardStatsOut,
    DecisionTraceOut,
    EvidenceGraphOut,
    EvidenceOut,
    ExtractionQualityOut,
    FeedbackAnalyticsOut,
    FeedbackCreateIn,
    FeedbackOut,
    MissingInformationOut,
    ModelEvaluationOut,
    ModelRegistryOut,
    PageContentOut,
    ProvenanceBundleOut,
    ProviderStatusOut,
    ProviderUpdateIn,
    SourceOut,
)
from app.services.audit_pipeline_service import audit_pipeline_service, initialize_audit_stages
from app.services.decision_trace_service import decision_trace_service
from app.services.feedback_service import feedback_service
from app.services.graph_service import graph_service
from app.services.model_evaluation_service import model_evaluation_service
from app.services.pdf_report_service import pdf_report_service
from app.services.provenance_service import provenance_service
from app.services.quality_summary_service import quality_summary_service
from app.services.source_verification_service import source_verification_service
from app.services.storage_service import storage_service
from app.services.streaming_service import streaming_service
from app.services.task_queue_service import task_queue_service

router = APIRouter()

ALLOWED_EXTENSIONS = {"pdf", "docx", "txt", "png", "jpg", "jpeg"}
_RUNNING_TASKS: dict[str, asyncio.Task] = {}


def _count_by_audit(db: Session, model, audit_ids: list[str]) -> dict[str, int]:
    if not audit_ids:
        return {}
    rows = (
        db.query(model.audit_id, func.count(model.id))
        .filter(model.audit_id.in_(audit_ids))
        .group_by(model.audit_id)
        .all()
    )
    return {aid: int(cnt) for aid, cnt in rows}


def _to_summary_batch(db: Session, audits: list[Audit]) -> list[AuditSummaryOut]:
    if not audits:
        return []
    audit_ids = [a.id for a in audits]
    claims_map = _count_by_audit(db, Claim, audit_ids)
    ev_map = _count_by_audit(db, Evidence, audit_ids)
    iss_map = _count_by_audit(db, AuditIssue, audit_ids)
    miss_map = _count_by_audit(db, MissingInformation, audit_ids)
    return [
        AuditSummaryOut(
            id=a.id,
            document_filename=a.document_filename,
            file_type=a.file_type,
            file_size=a.file_size,
            page_count=a.page_count,
            upload_timestamp=a.upload_timestamp,
            started_at=a.started_at,
            completed_at=a.completed_at,
            processing_status=a.processing_status,
            assessment=a.assessment,
            analysis_mode=a.analysis_mode,
            error_message=a.error_message,
            claims_count=claims_map.get(a.id, 0),
            evidence_count=ev_map.get(a.id, 0),
            issues_count=iss_map.get(a.id, 0),
            missing_count=miss_map.get(a.id, 0),
            summary_data=a.summary_data or {},
        )
        for a in audits
    ]


def _to_summary(db: Session, audit: Audit) -> AuditSummaryOut:
    return _to_summary_batch(db, [audit])[0]


def _to_detail(
    db: Session,
    audit: Audit,
    counts: Optional[tuple[int, int, int, int]] = None,
) -> AuditDetailOut:
    if counts is not None:
        c_cnt, e_cnt, i_cnt, m_cnt = counts
        summary = AuditSummaryOut(
            id=audit.id,
            document_filename=audit.document_filename,
            file_type=audit.file_type,
            file_size=audit.file_size,
            page_count=audit.page_count,
            upload_timestamp=audit.upload_timestamp,
            started_at=audit.started_at,
            completed_at=audit.completed_at,
            processing_status=audit.processing_status,
            assessment=audit.assessment,
            analysis_mode=audit.analysis_mode,
            error_message=audit.error_message,
            claims_count=c_cnt,
            evidence_count=e_cnt,
            issues_count=i_cnt,
            missing_count=m_cnt,
            summary_data=audit.summary_data or {},
        )
    else:
        summary = _to_summary(db, audit)
    return AuditDetailOut(
        **summary.model_dump(),
        document_metadata=audit.document_metadata or {},
        extraction_quality=audit.extraction_quality or {},
        embedding_model=audit.embedding_model,
        nli_model=audit.nli_model,
        retrieval_config=audit.retrieval_config or {},
        recommendations=audit.recommendations or [],
        stages=[AuditStageOut.model_validate(s) for s in audit.stages],
    )


def _get_org_audit(db: Session, audit_id: str, org_id: str, load_stages: bool = False) -> Audit:
    q = db.query(Audit)
    if load_stages:
        q = q.options(selectinload(Audit.stages))
    audit = q.filter(Audit.id == audit_id).first()
    if not audit:
        raise HTTPException(status_code=404, detail="Audit not found.")
    if audit.organization_id != org_id:
        raise HTTPException(status_code=403, detail="Access denied: audit belongs to another organization.")
    return audit


@router.get("/dashboard", response_model=DashboardStatsOut)
def get_dashboard(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audits = (
        db.query(Audit)
        .options(
            defer(Audit.document_metadata),
            defer(Audit.extraction_quality),
            defer(Audit.retrieval_config),
            defer(Audit.recommendations),
        )
        .filter(Audit.organization_id == ctx.organization_id)
        .order_by(Audit.upload_timestamp.desc())
        .all()
    )
    audit_ids = [a.id for a in audits]
    total_reports = len(audits)
    claims_analyzed = (
        int(db.query(func.count(Claim.id)).filter(Claim.audit_id.in_(audit_ids)).scalar() or 0)
        if audit_ids
        else 0
    )
    contradictions_detected = (
        int(db.query(func.count(AuditIssue.id)).filter(AuditIssue.audit_id.in_(audit_ids)).scalar() or 0)
        if audit_ids
        else 0
    )
    reports_requiring_review = sum(
        1 for a in audits if a.assessment in ("Review required", "Significant concerns")
    )

    status_counts = {
        "Evidence-supported": 0,
        "Review required": 0,
        "Significant concerns": 0,
        "In Progress": 0,
    }
    for a in audits:
        if a.processing_status in ("queued", "processing"):
            status_counts["In Progress"] += 1
        elif a.assessment in status_counts:
            status_counts[a.assessment] += 1

    status_breakdown = [
        {"name": k, "value": v} for k, v in status_counts.items()
    ]

    recent_activity = [
        {
            "audit_id": a.id,
            "filename": a.document_filename,
            "status": a.processing_status,
            "assessment": a.assessment,
            "timestamp": a.completed_at or a.upload_timestamp,
        }
        for a in audits[:8]
    ]

    recent_reports = _to_summary_batch(db, audits[:8])
    false_pos_cats = (
        "False positive",
        "Incorrect claim extraction",
        "Incorrect evidence match",
        "Incorrect classification",
        "Incorrect assessment",
        "Finding not confirmed",
    )
    if audit_ids:
        fb_agg = (
            db.query(
                func.count(AuditFeedback.id),
                func.sum(case((AuditFeedback.feedback_category == "Finding confirmed", 1), else_=0)),
                func.sum(case((AuditFeedback.feedback_category.in_(false_pos_cats), 1), else_=0)),
                func.count(func.distinct(AuditFeedback.audit_id)),
            )
            .filter(AuditFeedback.audit_id.in_(audit_ids))
            .first()
        )
        total_reviewed = int(fb_agg[0] or 0) if fb_agg else 0
        confirmed_findings = int(fb_agg[1] or 0) if fb_agg else 0
        false_positives = int(fb_agg[2] or 0) if fb_agg else 0
        audits_with_feedback = int(fb_agg[3] or 0) if fb_agg else 0
    else:
        total_reviewed = confirmed_findings = false_positives = audits_with_feedback = 0

    return DashboardStatsOut(
        total_reports_audited=total_reports,
        claims_analyzed=claims_analyzed,
        reports_requiring_review=reports_requiring_review,
        contradictions_detected=contradictions_detected,
        total_findings_reviewed=total_reviewed,
        confirmed_findings=confirmed_findings,
        false_positives=false_positives,
        audits_with_feedback=audits_with_feedback,
        status_breakdown=status_breakdown,
        recent_activity=recent_activity,
        recent_reports=recent_reports,
    )


@router.post("/audits/upload", response_model=AuditDetailOut)
async def upload_report(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(require_permission("upload_document")),
    db: Session = Depends(get_db),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename.")

    content = await file.read()
    safe_name, ext = storage_service.validate_file(file.filename, content)

    audit_id = f"AUD-{uuid.uuid4().hex[:8].upper()}"
    storage_ref = storage_service.save_document(ctx.organization_id, ext, content)
    doc_hash = hashlib.sha256(content).hexdigest()
    active_provider, active_model = llm_provider.resolve_active_provider()

    audit = Audit(
        id=audit_id,
        organization_id=ctx.organization_id,
        document_filename=safe_name,
        file_type=ext,
        file_size=len(content),
        file_path=storage_ref,
        document_hash=doc_hash,
        processing_status="queued",
        analysis_mode="ai" if llm_provider.is_ai_available else "heuristic_fallback",
        model_provider=active_provider,
        model_name=active_model,
    )
    db.add(audit)
    db.commit()
    initialize_audit_stages(db, audit_id)
    decision_trace_service.record_event(
        db,
        audit_id,
        "document_uploaded",
        f"Uploaded {safe_name} ({ext.upper()}, {len(content):,} bytes)",
        actor=ctx.user.email,
        details={"document_hash": doc_hash, "file_size": len(content), "organization_id": ctx.organization_id},
    )
    db.refresh(audit)

    return _to_detail(db, audit)


@router.post("/audits/{audit_id}/start", response_model=AuditDetailOut)
async def start_audit(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    audit = _get_org_audit(db, audit_id, ctx.organization_id)

    if audit.processing_status == "processing":
        return _to_detail(db, audit)

    task_queue_service.enqueue(
        db=db,
        organization_id=ctx.organization_id,
        resource_id=audit_id,
        task_type="single_document_audit",
        coro_factory=lambda: audit_pipeline_service.run_pipeline(audit_id),
        idempotency_key=f"audit:{audit_id}:{audit.processing_status}",
    )

    audit.processing_status = "processing"
    db.commit()
    db.refresh(audit)
    return _to_detail(db, audit)


@router.get("/audits/{audit_id}/stream")
async def stream_audit(
    audit_id: str,
    last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID"),
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_audit(db, audit_id, ctx.organization_id)
    last_seq = int(last_event_id) if (last_event_id and last_event_id.isdigit()) else 0

    return StreamingResponse(
        streaming_service.subscribe(audit_id, last_event_id=last_seq),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/audits", response_model=list[AuditSummaryOut])
def list_audits(
    search: Optional[str] = Query(default=None),
    assessment: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    q = db.query(Audit).filter(Audit.organization_id == ctx.organization_id)
    if search:
        like = f"%{search.strip()}%"
        q = q.filter((Audit.document_filename.ilike(like)) | (Audit.id.ilike(like)))
    if assessment and assessment != "all":
        q = q.filter(Audit.assessment == assessment)
    if status and status != "all":
        q = q.filter(Audit.processing_status == status)

    audits = q.order_by(Audit.upload_timestamp.desc()).all()
    return _to_summary_batch(db, audits)


@router.get("/audits/{audit_id}", response_model=AuditDetailOut)
def get_audit(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = _get_org_audit(db, audit_id, ctx.organization_id, load_stages=True)
    return _to_detail(db, audit)


@router.get("/audits/{audit_id}/claims", response_model=list[ClaimOut])
def get_claims_endpoint(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_audit(db, audit_id, ctx.organization_id)
    return get_claims(audit_id, db)


@router.get("/audits/{audit_id}/evidence", response_model=list[EvidenceOut])
def get_evidence_endpoint(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_audit(db, audit_id, ctx.organization_id)
    return get_evidence(audit_id, db)


@router.get("/audits/{audit_id}/issues", response_model=list[AuditIssueOut])
def get_issues_endpoint(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_audit(db, audit_id, ctx.organization_id)
    return get_issues(audit_id, db)


@router.get("/audits/{audit_id}/missing-information", response_model=list[MissingInformationOut])
def get_missing_information_endpoint(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_audit(db, audit_id, ctx.organization_id)
    return get_missing_information(audit_id, db)


def get_claims(audit_id: str, db: Session, ev_count_map: Optional[dict[str, int]] = None) -> list[ClaimOut]:
    claims = db.query(Claim).filter(Claim.audit_id == audit_id).order_by(Claim.claim_code).all()
    if ev_count_map is None:
        rows = (
            db.query(Evidence.claim_id, func.count(Evidence.id))
            .filter(Evidence.audit_id == audit_id)
            .group_by(Evidence.claim_id)
            .all()
        )
        ev_count_map = {cid: int(cnt) for cid, cnt in rows}
    out: list[ClaimOut] = []
    for c in claims:
        item = ClaimOut.model_validate(c)
        item.evidence_count = ev_count_map.get(c.id, 0)
        out.append(item)
    return out


def get_evidence(audit_id: str, db: Session, claim_map: Optional[dict[str, tuple[str, str]]] = None) -> list[EvidenceOut]:
    rows = db.query(Evidence).filter(Evidence.audit_id == audit_id).order_by(Evidence.evidence_code).all()
    if claim_map is None:
        c_rows = db.query(Claim.id, Claim.claim_code, Claim.text).filter(Claim.audit_id == audit_id).all()
        claim_map = {cid: (ccode, ctext) for cid, ccode, ctext in c_rows}
    out: list[EvidenceOut] = []
    for r in rows:
        item = EvidenceOut.model_validate(r)
        pair = claim_map.get(r.claim_id)
        if pair:
            item.claim_code, item.claim_text = pair
        out.append(item)
    return out


def get_issues(audit_id: str, db: Session) -> list[AuditIssueOut]:
    rows = db.query(AuditIssue).filter(AuditIssue.audit_id == audit_id).order_by(AuditIssue.issue_code).all()
    return [AuditIssueOut.model_validate(r) for r in rows]


def get_missing_information(audit_id: str, db: Session) -> list[MissingInformationOut]:
    rows = db.query(MissingInformation).filter(MissingInformation.audit_id == audit_id).order_by(MissingInformation.gap_code).all()
    return [MissingInformationOut.model_validate(r) for r in rows]


@router.get("/audits/{audit_id}/results", response_model=AuditResultsOut)
def get_audit_results(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = _get_org_audit(db, audit_id, ctx.organization_id, load_stages=True)
    claim_rows = db.query(Claim).filter(Claim.audit_id == audit_id).order_by(Claim.claim_code).all()
    ev_rows = db.query(Evidence).filter(Evidence.audit_id == audit_id).order_by(Evidence.evidence_code).all()
    issues_out = get_issues(audit_id, db)
    missing_out = get_missing_information(audit_id, db)

    ev_count_map: dict[str, int] = {}
    for ev in ev_rows:
        ev_count_map[ev.claim_id] = ev_count_map.get(ev.claim_id, 0) + 1

    claims_out: list[ClaimOut] = []
    claim_map: dict[str, tuple[str, str]] = {}
    for c in claim_rows:
        claim_map[c.id] = (c.claim_code, c.text)
        item = ClaimOut.model_validate(c)
        item.evidence_count = ev_count_map.get(c.id, 0)
        claims_out.append(item)

    evidence_out: list[EvidenceOut] = []
    for r in ev_rows:
        item = EvidenceOut.model_validate(r)
        pair = claim_map.get(r.claim_id)
        if pair:
            item.claim_code, item.claim_text = pair
        evidence_out.append(item)

    return AuditResultsOut(
        audit=_to_detail(
            db,
            audit,
            counts=(len(claims_out), len(evidence_out), len(issues_out), len(missing_out)),
        ),
        claims=claims_out,
        evidence=evidence_out,
        issues=issues_out,
        missing_information=missing_out,
    )


@router.get("/audits/{audit_id}/export")
def export_audit_results(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("export_reports")),
    db: Session = Depends(get_db),
):
    results = get_audit_results(audit_id, ctx, db)
    return JSONResponse(
        content=results.model_dump(mode="json"),
        headers={
            "Content-Disposition": f'attachment; filename="{audit_id}_trustchain_audit.json"'
        },
    )


@router.get("/settings/provider", response_model=ProviderStatusOut)
def get_provider_status():
    active, model = llm_provider.resolve_active_provider()
    ai_available = active != "heuristic"
    note = (
        f"Active LLM provider: {active.upper()} ({model})."
        if ai_available
        else "No external LLM API key configured. Running in transparent Heuristic/Rule-Based Fallback mode."
    )
    return ProviderStatusOut(
        configured_provider=settings.LLM_PROVIDER,
        active_mode=active,
        ai_available=ai_available,
        model_name=model,
        has_openai_key=bool(settings.OPENAI_API_KEY),
        has_gemini_key=bool(settings.GEMINI_API_KEY),
        has_anthropic_key=bool(settings.ANTHROPIC_API_KEY),
        note=note,
    )


@router.post("/settings/provider", response_model=ProviderStatusOut)
def update_provider_status(
    payload: ProviderUpdateIn,
    ctx: AuthContext = Depends(require_permission("manage_org")),
):
    if payload.llm_provider is not None:
        settings.LLM_PROVIDER = payload.llm_provider
    if payload.openai_api_key is not None:
        settings.OPENAI_API_KEY = payload.openai_api_key.strip() or None
    if payload.gemini_api_key is not None:
        settings.GEMINI_API_KEY = payload.gemini_api_key.strip() or None
    if payload.anthropic_api_key is not None:
        settings.ANTHROPIC_API_KEY = payload.anthropic_api_key.strip() or None
    return get_provider_status()


# --- PHASE 2 ENDPOINTS ---


@router.get("/audits/{audit_id}/graph", response_model=EvidenceGraphOut)
def get_evidence_graph(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = _get_org_audit(db, audit_id, ctx.organization_id)
    return graph_service.build_graph(db, audit)


@router.get("/audits/{audit_id}/provenance", response_model=ProvenanceBundleOut)
def get_audit_provenance(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = _get_org_audit(db, audit_id, ctx.organization_id)
    return provenance_service.get_provenance_bundle(db, audit)


@router.get("/audits/{audit_id}/pages/{page_number}", response_model=PageContentOut)
def get_audit_page_content(
    audit_id: str,
    page_number: int,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_audit(db, audit_id, ctx.organization_id)
    return provenance_service.get_page_content(db, audit_id, page_number)


@router.get("/audits/{audit_id}/trace", response_model=DecisionTraceOut)
def get_decision_trace(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = db.query(Audit).filter(Audit.id == audit_id).first()
    if audit:
        if audit.organization_id != ctx.organization_id:
            raise HTTPException(status_code=403, detail="Access denied: audit belongs to another organization.")
        return decision_trace_service.build_trace(db, audit)

    from app.models.investigation import Investigation, InvestigationDocument, InvestigationFinding
    from app.services.investigation_event_service import investigation_event_service

    inv = db.query(Investigation).filter(Investigation.id == audit_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Audit or investigation not found.")
    if inv.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Access denied: investigation belongs to another organization.")

    events = investigation_event_service.list_events(db, inv.id)
    doc_count = db.query(InvestigationDocument).filter(InvestigationDocument.investigation_id == inv.id).count()
    f_count = db.query(InvestigationFinding).filter(InvestigationFinding.investigation_id == inv.id).count()
    duration = (
        round((inv.completed_at - inv.started_at).total_seconds(), 2)
        if inv.started_at and inv.completed_at
        else None
    )
    return DecisionTraceOut(
        audit_id=inv.id,
        document_id=inv.id,
        document=inv.name,
        document_hash=None,
        document_metadata={"documents_count": doc_count, "approval_status": inv.approval_status},
        assessment=inv.assessment,
        claims_analyzed=(inv.summary_data or {}).get("total_claims", 0),
        evidence_matched=0,
        contradictions_detected=(inv.summary_data or {}).get("contradictions", 0),
        missing_information=0,
        analysis_mode="multi_document_investigation",
        model_provider="trustchain_multi_doc",
        model_name=None,
        model_version="4.0",
        prompt_version="v4.0-phase4",
        audit_timestamp=inv.created_at,
        completed_at=inv.completed_at,
        processing_duration_seconds=duration,
        audit_status=inv.processing_status,
        stages=[],
        events=[investigation_event_service.to_event_out(e) for e in events],
        structured_record={
            "investigation_id": inv.id,
            "name": inv.name,
            "documents_count": doc_count,
            "findings_count": f_count,
            "assessment": inv.assessment,
            "approval_status": inv.approval_status,
            "audit_status": inv.processing_status,
        },
    )


@router.get("/audits/{audit_id}/feedback", response_model=list[FeedbackOut])
def list_audit_feedback(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_audit(db, audit_id, ctx.organization_id)
    return feedback_service.list_audit_feedback(db, audit_id)


@router.post("/audits/{audit_id}/feedback", response_model=FeedbackOut)
def create_audit_feedback(
    audit_id: str,
    payload: FeedbackCreateIn,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_audit(db, audit_id, ctx.organization_id)
    return feedback_service.submit_feedback(db, audit_id, payload)


@router.get("/feedback/analytics", response_model=FeedbackAnalyticsOut)
def get_feedback_analytics(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    return feedback_service.get_analytics(db, organization_id=ctx.organization_id)


@router.get("/audits/{audit_id}/quality-summary")
def get_audit_quality_summary(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = _get_org_audit(db, audit_id, ctx.organization_id)
    return quality_summary_service.summarize_audit(db, audit)


@router.get("/audits/{audit_id}/export/csv")
def export_audit_csv(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("export_reports")),
    db: Session = Depends(get_db),
):
    audit = _get_org_audit(db, audit_id, ctx.organization_id)
    csv_text = pdf_report_service.export_audit_csv(db, audit)
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{audit_id}_trustchain_claims.csv"'},
    )


@router.get("/audits/{audit_id}/export/pdf")
def export_audit_pdf(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("export_reports")),
    db: Session = Depends(get_db),
):
    audit = _get_org_audit(db, audit_id, ctx.organization_id)
    pdf_bytes = pdf_report_service.generate_audit_pdf(db, audit)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{audit_id}_trustchain_audit_report.pdf"'
        },
    )


# --- PHASE 3 ENDPOINTS ---


@router.post("/audits/{audit_id}/verify-sources", response_model=list[SourceOut])
async def verify_audit_sources(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    audit = _get_org_audit(db, audit_id, ctx.organization_id)
    provenance_service.get_provenance_bundle(db, audit)
    sources = await source_verification_service.verify_audit_sources(db, audit)
    return [SourceOut.model_validate(s) for s in sources]


@router.get("/audits/{audit_id}/semantic-evidence", response_model=list[EvidenceOut])
def get_semantic_evidence(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_audit(db, audit_id, ctx.organization_id)
    return get_evidence(audit_id, db)


@router.get("/audits/{audit_id}/verification")
def get_nli_verification_summary(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = _get_org_audit(db, audit_id, ctx.organization_id)
    ev_list = get_evidence(audit_id, db)
    entailment = sum(1 for e in ev_list if e.nli_label == "Entailment")
    contradiction = sum(1 for e in ev_list if e.nli_label == "Contradiction")
    neutral = sum(1 for e in ev_list if e.nli_label == "Neutral")
    return {
        "audit_id": audit_id,
        "nli_model": audit.nli_model,
        "total_pairs": len(ev_list),
        "entailment_count": entailment,
        "contradiction_count": contradiction,
        "neutral_count": neutral,
        "note": "NLI classifications are model assessments of supplied evidence, not definitive truth judgments.",
    }


@router.get("/audits/{audit_id}/extraction-quality", response_model=ExtractionQualityOut)
def get_extraction_quality(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = _get_org_audit(db, audit_id, ctx.organization_id)
    eq = audit.extraction_quality or (audit.document_metadata or {}).get("extraction_quality") or {}
    return ExtractionQualityOut(
        audit_id=audit.id,
        file_type=audit.file_type,
        page_count=audit.page_count,
        ocr_used=bool(eq.get("ocr_used", False)),
        ocr_engine=eq.get("ocr_engine"),
        ocr_pages=eq.get("ocr_pages", []),
        tables_extracted=int(eq.get("tables_extracted", 0)),
        warnings=eq.get("warnings", []),
        pages_detail=eq.get("pages_detail", []),
    )


@router.get("/models", response_model=ModelRegistryOut)
def get_model_registry(ctx: AuthContext = Depends(require_permission("view_results"))):
    return model_evaluation_service.get_registry()


@router.get("/models/evaluations", response_model=list[ModelEvaluationOut])
def list_model_evaluations(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    return model_evaluation_service.list_evaluations(db)


@router.post("/models/evaluate", response_model=ModelEvaluationOut)
def trigger_model_evaluation(
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    return model_evaluation_service.run_and_store_evaluation(db)


@router.get("/models/compare")
def compare_models(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    return model_evaluation_service.compare_evaluations(db)


@router.get("/models/calibration", response_model=CalibrationOverviewOut)
def get_model_calibration(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    return model_evaluation_service.compute_calibration(db)
