import asyncio
import uuid
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Body, Depends, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.security import AuthContext, require_permission
from app.database.session import get_db
from app.models.audit import Audit, Claim
from app.models.domain import DomainEngineRun
from app.models.investigation import (
    ApprovalRecord,
    DocumentComparison,
    Investigation,
    InvestigationDocument,
    InvestigationFinding,
)
from app.models.orchestrator import (
    AgentDisagreement,
    AgentFinding,
    InvestigationPlan,
    InvestigationPlanTask,
)
from app.schemas.audit import EvidenceGraphOut
from app.schemas.investigation import (
    ApprovalRecordOut,
    ChatConversationOut,
    ChatQuestionIn,
    DocumentCompareIn,
    DocumentComparisonOut,
    DocumentVersionIn,
    DocumentVersionOut,
    FindingReviewIn,
    InvestigationAnalyzeIn,
    InvestigationApprovalIn,
    InvestigationCreateIn,
    InvestigationDocumentOut,
    InvestigationFindingOut,
    InvestigationOut,
    InvestigationResultsOut,
    RiskOverrideIn,
)
from app.services.assistant_service import assistant_service
from app.services.cross_document_service import cross_document_service
from app.services.investigation_service import investigation_service
from app.services.orchestrator.consensus_engine import consensus_engine
from app.services.pdf_report_service import pdf_report_service
from app.services.quality_summary_service import quality_summary_service
from app.services.risk_review_service import risk_review_service
from app.services.storage_service import storage_service
from app.services.streaming_service import streaming_service
from app.services.task_queue_service import task_queue_service
from app.services.version_comparison_service import version_comparison_service

router = APIRouter()


def _get_org_investigation(db: Session, investigation_id: str, org_id: str) -> Investigation:
    inv = db.query(Investigation).filter(Investigation.id == investigation_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    if inv.organization_id != org_id:
        raise HTTPException(status_code=403, detail="Access denied: investigation belongs to another organization.")
    return inv


# --- MULTI-DOCUMENT INVESTIGATIONS ---


@router.post("/investigations", response_model=InvestigationOut)
def create_investigation(
    payload: InvestigationCreateIn,
    ctx: AuthContext = Depends(require_permission("create_investigation")),
    db: Session = Depends(get_db),
):
    inv = investigation_service.create_investigation(
        db,
        payload.name,
        payload.description,
        organization_id=ctx.organization_id,
        execution_mode=payload.execution_mode,
        selected_domains=payload.selected_domains,
    )
    return investigation_service.to_out(db, inv)


@router.get("/investigations", response_model=list[InvestigationOut])
def list_investigations(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(Investigation)
        .filter(Investigation.organization_id == ctx.organization_id)
        .order_by(Investigation.created_at.desc())
        .all()
    )
    return investigation_service.to_out_many(db, rows)


@router.get("/investigations/{investigation_id}", response_model=InvestigationOut)
def get_investigation(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    inv = _get_org_investigation(db, investigation_id, ctx.organization_id)
    return investigation_service.to_out(db, inv)


@router.post("/investigations/{investigation_id}/documents", response_model=InvestigationDocumentOut)
async def add_investigation_document(
    investigation_id: str,
    file: UploadFile = File(...),
    document_role: str = Form("Supporting Document"),
    ctx: AuthContext = Depends(require_permission("upload_document")),
    db: Session = Depends(get_db),
):
    inv = _get_org_investigation(db, investigation_id, ctx.organization_id)
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename.")
    content = await file.read()
    safe_name, ext = storage_service.validate_file(file.filename, content)

    link = investigation_service.add_document(db, inv, safe_name, content, document_role)
    audit = db.query(Audit).filter(Audit.id == link.audit_id).first()
    return InvestigationDocumentOut(
        id=link.id,
        investigation_id=inv.id,
        audit_id=link.audit_id,
        document_role=link.document_role,
        added_at=link.added_at,
        document_filename=audit.document_filename if audit else safe_name,
        file_type=audit.file_type if audit else ext,
        page_count=audit.page_count if audit else None,
        processing_status=audit.processing_status if audit else "queued",
        assessment=audit.assessment if audit else None,
        claims_count=0,
    )


@router.delete("/investigations/{investigation_id}/documents/{doc_id}")
def remove_investigation_document(
    investigation_id: str,
    doc_id: str,
    ctx: AuthContext = Depends(require_permission("create_investigation")),
    db: Session = Depends(get_db),
):
    _get_org_investigation(db, investigation_id, ctx.organization_id)
    link = (
        db.query(InvestigationDocument)
        .filter(InvestigationDocument.investigation_id == investigation_id, InvestigationDocument.id == doc_id)
        .first()
    )
    if not link:
        raise HTTPException(status_code=404, detail="Document link not found.")
    db.delete(link)
    db.commit()
    return {"deleted": True}


@router.post("/investigations/{investigation_id}/analyze", response_model=InvestigationOut)
async def analyze_investigation(
    investigation_id: str,
    payload: Optional[InvestigationAnalyzeIn] = Body(default=None),
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    inv = _get_org_investigation(db, investigation_id, ctx.organization_id)
    docs = db.query(InvestigationDocument).filter(InvestigationDocument.investigation_id == investigation_id).count()
    if docs == 0:
        raise HTTPException(status_code=400, detail="Upload at least one document before running analysis.")

    in_flight = any(
        investigation_id in str(getattr(rec, "resource_id", ""))
        for tid, rec in getattr(task_queue_service, "_active_tasks", {}).items()
    )
    lock_busy = investigation_service._lock_for(investigation_id).locked()
    # Allow recovery/re-launch if DB status was left "processing" after server restart with no live task
    if inv.processing_status != "processing" or (not lock_busy and not in_flight):
        run_opts = payload or InvestigationAnalyzeIn()
        run_nonce = uuid.uuid4().hex[:8]
        task_queue_service.enqueue(
            db=db,
            organization_id=ctx.organization_id,
            resource_id=investigation_id,
            task_type="multi_document_investigation",
            coro_factory=lambda: investigation_service.run_investigation_pipeline(
                investigation_id,
                mode=run_opts.mode,
                selected_domains=run_opts.domains,
                run_domain_engines=run_opts.run_domain_engines,
                create_assisted_plan=run_opts.create_assisted_plan,
                actor_email=ctx.user.email,
            ),
            idempotency_key=f"inv:{investigation_id}:{run_nonce}",
        )
        inv.processing_status = "processing"
        inv.error_message = None
        db.commit()
    return investigation_service.to_out(db, inv)


@router.get("/investigations/{investigation_id}/stream")
async def stream_investigation(
    investigation_id: str,
    last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID"),
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_investigation(db, investigation_id, ctx.organization_id)
    last_seq = int(last_event_id) if (last_event_id and last_event_id.isdigit()) else 0
    return StreamingResponse(
        streaming_service.subscribe(investigation_id, last_event_id=last_seq),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@router.get("/investigations/{investigation_id}/quality-summary")
def get_investigation_quality_summary(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    inv = _get_org_investigation(db, investigation_id, ctx.organization_id)
    return quality_summary_service.summarize_investigation(db, inv)


@router.get("/investigations/{investigation_id}/export/pdf")
def export_investigation_pdf(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("export_reports")),
    db: Session = Depends(get_db),
):
    inv = _get_org_investigation(db, investigation_id, ctx.organization_id)
    pdf_bytes = pdf_report_service.generate_investigation_pdf(db, inv)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{investigation_id}_trustchain_report.pdf"'},
    )


@router.get("/investigations/{investigation_id}/export/json")
def export_investigation_json(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("export_reports")),
    db: Session = Depends(get_db),
):
    inv = _get_org_investigation(db, investigation_id, ctx.organization_id)
    results = get_investigation_results(investigation_id, ctx, db)
    q_sum = quality_summary_service.summarize_investigation(db, inv)
    return JSONResponse(
        content={"results": results.model_dump(mode="json"), "quality_summary": q_sum},
        headers={"Content-Disposition": f'attachment; filename="{investigation_id}_trustchain_report.json"'},
    )


@router.get("/investigations/{investigation_id}/export/csv")
def export_investigation_csv(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("export_reports")),
    db: Session = Depends(get_db),
):
    inv = _get_org_investigation(db, investigation_id, ctx.organization_id)
    csv_text = pdf_report_service.export_investigation_csv(db, inv)
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{investigation_id}_findings.csv"'},
    )


@router.get("/investigations/{investigation_id}/results", response_model=InvestigationResultsOut)
def get_investigation_results(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    inv = _get_org_investigation(db, investigation_id, ctx.organization_id)
    inv_out = investigation_service.to_out(db, inv)
    findings = (
        db.query(InvestigationFinding)
        .filter(InvestigationFinding.investigation_id == investigation_id)
        .order_by(InvestigationFinding.risk_score.desc())
        .all()
    )
    audit_ids = [d.audit_id for d in inv_out.documents]
    filename_by_audit = {d.audit_id: d.document_filename for d in inv_out.documents}
    claims_list: list[dict] = []
    if audit_ids:
        for c in db.query(Claim).filter(Claim.audit_id.in_(audit_ids)).all():
            claims_list.append(
                {
                    "id": c.id,
                    "audit_id": c.audit_id,
                    "document_filename": filename_by_audit.get(c.audit_id, ""),
                    "claim_code": c.claim_code,
                    "text": c.text,
                    "category": c.category,
                    "page_number": c.page_number,
                    "status": c.status,
                }
            )
    approvals = (
        db.query(ApprovalRecord)
        .filter(ApprovalRecord.investigation_id == investigation_id)
        .order_by(ApprovalRecord.created_at.desc())
        .all()
    )

    domain_runs_raw = (
        db.query(DomainEngineRun)
        .filter(
            DomainEngineRun.investigation_id == investigation_id,
            DomainEngineRun.organization_id == ctx.organization_id,
        )
        .order_by(DomainEngineRun.executed_at.desc())
        .all()
    )
    seen_engines: set[str] = set()
    domain_runs: list[dict] = []
    for dr in domain_runs_raw:
        if dr.engine_name in seen_engines:
            continue
        seen_engines.add(dr.engine_name)
        domain_runs.append(
            {
                "id": dr.id,
                "engine_name": dr.engine_name,
                "status": dr.status,
                "findings_count": dr.findings_count,
                "summary": dr.summary_json or {},
                "executed_at": dr.executed_at.isoformat() if dr.executed_at else None,
            }
        )

    plan = (
        db.query(InvestigationPlan)
        .filter(
            InvestigationPlan.investigation_id == investigation_id,
            InvestigationPlan.organization_id == ctx.organization_id,
        )
        .order_by(InvestigationPlan.created_at.desc())
        .first()
    )
    orchestration_bundle = None
    if plan:
        plan_tasks = (
            db.query(InvestigationPlanTask)
            .filter(InvestigationPlanTask.plan_id == plan.id)
            .order_by(InvestigationPlanTask.task_order.asc())
            .all()
        )
        ag_findings = (
            db.query(AgentFinding)
            .filter(
                AgentFinding.investigation_id == investigation_id,
                AgentFinding.organization_id == ctx.organization_id,
            )
            .order_by(AgentFinding.created_at.desc())
            .all()
        )
        ag_disagreements = (
            db.query(AgentDisagreement)
            .filter(
                AgentDisagreement.investigation_id == investigation_id,
                AgentDisagreement.organization_id == ctx.organization_id,
            )
            .all()
        )
        consensus = consensus_engine.build_consensus(db, ctx.organization_id, investigation_id)
        orchestration_bundle = {
            "plan": {
                "id": plan.id,
                "mode": plan.mode,
                "status": plan.status,
                "selected_domains": plan.selected_domains or [],
                "selected_agents": plan.selected_agents or [],
                "execution_limits": plan.execution_limits or {},
                "plan_summary": plan.plan_summary,
                "approved_by": plan.approved_by,
                "created_at": plan.created_at.isoformat() if plan.created_at else None,
                "completed_at": plan.completed_at.isoformat() if plan.completed_at else None,
            },
            "tasks": [
                {
                    "id": t.id,
                    "task_order": t.task_order,
                    "stage_group": t.stage_group,
                    "agent_id": t.agent_id,
                    "task_name": t.task_name,
                    "depends_on": t.depends_on or [],
                    "status": t.status,
                    "output_summary": t.output_summary,
                    "error_message": t.error_message,
                }
                for t in plan_tasks
            ],
            "findings": [
                {
                    "id": f.id,
                    "agent_id": f.agent_id,
                    "finding_code": f.finding_code,
                    "category": f.category,
                    "description": f.description,
                    "evidence_references": f.evidence_references or [],
                    "document_references": f.document_references or [],
                    "verification_status": f.verification_status,
                    "confidence": f.confidence,
                    "uncertainty": f.uncertainty,
                    "limitations": f.limitations,
                    "recommended_action": f.recommended_action,
                    "human_review_status": f.human_review_status,
                }
                for f in ag_findings
            ],
            "disagreements": [
                {
                    "id": d.id,
                    "finding_a_id": d.finding_a_id,
                    "finding_b_id": d.finding_b_id,
                    "disagreement_type": d.disagreement_type,
                    "description": d.description,
                    "resolving_evidence": d.resolving_evidence,
                    "status": d.status,
                    "resolution_note": d.resolution_note,
                }
                for d in ag_disagreements
            ],
            "consensus": consensus,
        }

    return InvestigationResultsOut(
        investigation=inv_out,
        findings=[InvestigationFindingOut.model_validate(f) for f in findings],
        claims=claims_list,
        approvals=[ApprovalRecordOut.model_validate(ap) for ap in approvals],
        domain_runs=domain_runs,
        orchestration=orchestration_bundle,
    )


@router.get("/investigations/{investigation_id}/graph", response_model=EvidenceGraphOut)
def get_investigation_graph(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    inv = _get_org_investigation(db, investigation_id, ctx.organization_id)
    return cross_document_service.build_investigation_graph(db, inv)


# --- CONVERSATIONAL AUDIT ASSISTANT ---


@router.get("/investigations/{investigation_id}/chat", response_model=ChatConversationOut)
def get_investigation_chat(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_investigation(db, investigation_id, ctx.organization_id)
    conv = assistant_service.get_or_create_conversation(db, "investigation", investigation_id)
    return ChatConversationOut.model_validate(conv, from_attributes=True)


@router.post("/investigations/{investigation_id}/chat", response_model=ChatConversationOut)
async def ask_investigation_chat(
    investigation_id: str,
    payload: ChatQuestionIn,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_investigation(db, investigation_id, ctx.organization_id)
    conv = await assistant_service.ask(db, "investigation", investigation_id, payload.question, payload.audit_id_filter)
    return ChatConversationOut.model_validate(conv, from_attributes=True)


@router.delete("/investigations/{investigation_id}/chat")
def clear_investigation_chat(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_investigation(db, investigation_id, ctx.organization_id)
    assistant_service.clear_conversation(db, "investigation", investigation_id)
    return {"cleared": True}


@router.get("/audits/{audit_id}/chat", response_model=ChatConversationOut)
def get_audit_chat(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = db.query(Audit).filter(Audit.id == audit_id).first()
    if not audit:
        raise HTTPException(status_code=404, detail="Audit not found.")
    if audit.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Access denied: audit belongs to another organization.")
    conv = assistant_service.get_or_create_conversation(db, "audit", audit_id)
    return ChatConversationOut.model_validate(conv, from_attributes=True)


@router.post("/audits/{audit_id}/chat", response_model=ChatConversationOut)
async def ask_audit_chat(
    audit_id: str,
    payload: ChatQuestionIn,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = db.query(Audit).filter(Audit.id == audit_id).first()
    if not audit:
        raise HTTPException(status_code=404, detail="Audit not found.")
    if audit.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Access denied: audit belongs to another organization.")
    conv = await assistant_service.ask(db, "audit", audit_id, payload.question)
    return ChatConversationOut.model_validate(conv, from_attributes=True)


@router.delete("/audits/{audit_id}/chat")
def clear_audit_chat(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = db.query(Audit).filter(Audit.id == audit_id).first()
    if not audit:
        raise HTTPException(status_code=404, detail="Audit not found.")
    if audit.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Access denied: audit belongs to another organization.")
    assistant_service.clear_conversation(db, "audit", audit_id)
    return {"cleared": True}


# --- DOCUMENT VERSION COMPARISON ---


@router.post("/documents/{audit_id}/versions", response_model=DocumentVersionOut)
def link_document_version(
    audit_id: str,
    payload: DocumentVersionIn,
    ctx: AuthContext = Depends(require_permission("create_investigation")),
    db: Session = Depends(get_db),
):
    audit = db.query(Audit).filter(Audit.id == audit_id).first()
    if not audit:
        raise HTTPException(status_code=404, detail="Audit not found.")
    if audit.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Access denied: audit belongs to another organization.")
    ver = version_comparison_service.link_version(
        db, audit, payload.version_label, payload.document_group_id, payload.notes
    )
    return DocumentVersionOut.model_validate(ver)


@router.get("/documents/{audit_id}/versions", response_model=list[DocumentVersionOut])
def get_document_versions(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = db.query(Audit).filter(Audit.id == audit_id).first()
    if not audit:
        raise HTTPException(status_code=404, detail="Audit not found.")
    if audit.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Access denied: audit belongs to another organization.")
    rows = version_comparison_service.list_versions(db, audit_id)
    return [DocumentVersionOut.model_validate(r) for r in rows]


@router.post("/documents/compare", response_model=DocumentComparisonOut)
def compare_document_versions(
    payload: DocumentCompareIn,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    src = db.query(Audit).filter(Audit.id == payload.source_audit_id).first()
    tgt = db.query(Audit).filter(Audit.id == payload.target_audit_id).first()
    if not src or not tgt:
        raise HTTPException(status_code=404, detail="Source or target audit document not found.")
    if src.organization_id != ctx.organization_id or tgt.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Access denied: document belongs to another organization.")
    comp = version_comparison_service.compare_audits(db, src, tgt, payload.document_group_id)
    return DocumentComparisonOut.model_validate(comp)


@router.get("/comparisons/{comparison_id}", response_model=DocumentComparisonOut)
def get_comparison(
    comparison_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    comp = db.query(DocumentComparison).filter(DocumentComparison.id == comparison_id).first()
    if not comp:
        raise HTTPException(status_code=404, detail="Comparison not found.")
    src = db.query(Audit).filter(Audit.id == comp.source_audit_id).first()
    if src and src.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Access denied: comparison belongs to another organization.")
    return DocumentComparisonOut.model_validate(comp)


# --- RISK INTELLIGENCE & HUMAN REVIEW / APPROVAL ---


@router.get("/investigations/{investigation_id}/risks")
def get_investigation_risks(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_investigation(db, investigation_id, ctx.organization_id)
    return risk_review_service.get_risk_summary(db, investigation_id)


@router.post("/findings/{finding_id}/risk-override", response_model=InvestigationFindingOut)
def override_finding_risk(
    finding_id: str,
    payload: RiskOverrideIn,
    ctx: AuthContext = Depends(require_permission("review_findings")),
    db: Session = Depends(get_db),
):
    finding = db.query(InvestigationFinding).filter(InvestigationFinding.id == finding_id).first()
    if not finding:
        raise HTTPException(status_code=404, detail="Finding not found.")
    _get_org_investigation(db, finding.investigation_id, ctx.organization_id)
    updated = risk_review_service.override_risk(db, finding, payload)
    return InvestigationFindingOut.model_validate(updated)


@router.post("/findings/{finding_id}/review", response_model=InvestigationFindingOut)
def review_finding(
    finding_id: str,
    payload: FindingReviewIn,
    ctx: AuthContext = Depends(require_permission("review_findings")),
    db: Session = Depends(get_db),
):
    finding = db.query(InvestigationFinding).filter(InvestigationFinding.id == finding_id).first()
    if not finding:
        raise HTTPException(status_code=404, detail="Finding not found.")
    _get_org_investigation(db, finding.investigation_id, ctx.organization_id)
    updated = risk_review_service.review_finding(db, finding, payload)
    return InvestigationFindingOut.model_validate(updated)


@router.post("/investigations/{investigation_id}/approval", response_model=ApprovalRecordOut)
def approve_investigation(
    investigation_id: str,
    payload: InvestigationApprovalIn,
    ctx: AuthContext = Depends(require_permission("approve_investigation")),
    db: Session = Depends(get_db),
):
    inv = _get_org_investigation(db, investigation_id, ctx.organization_id)
    rec = risk_review_service.record_approval(db, inv, payload)
    return ApprovalRecordOut.model_validate(rec)
