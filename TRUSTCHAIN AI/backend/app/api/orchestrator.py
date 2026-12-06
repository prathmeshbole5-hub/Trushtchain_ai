from typing import Optional
from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from app.core.security import AuthContext, require_permission
from app.database.session import get_db
from app.models.investigation import Investigation, InvestigationDocument
from app.models.orchestrator import (
    AgentDisagreement,
    AgentFinding,
    InvestigationPlan,
    InvestigationPlanTask,
)
from app.services.agents.specialist_agents import list_agents_metadata
from app.services.integrity_service import integrity_service
from app.services.investigation_event_service import investigation_event_service
from app.services.orchestrator.adversarial_verifier import adversarial_verifier
from app.services.orchestrator.consensus_engine import consensus_engine
from app.services.orchestrator.memory_service import memory_service
from app.services.orchestrator.orchestrator_service import orchestrator_service
from app.services.pdf_report_service import pdf_report_service
from app.services.streaming_service import streaming_service

router = APIRouter()


class PlanCreateIn(BaseModel):
    mode: str = "assisted"  # manual | assisted | autonomous
    domains: Optional[list[str]] = None
    agents: Optional[list[str]] = None
    max_agents: int = Field(default=7, ge=1, le=7)
    max_execution_seconds: int = Field(default=180, ge=15, le=600)


class FindingHumanReviewIn(BaseModel):
    human_review_status: str  # Accepted | Rejected | Pending
    comment: Optional[str] = None


class DisagreementResolveIn(BaseModel):
    resolution_note: str = Field(..., min_length=3)


def _get_org_inv(db: Session, inv_id: str, org_id: str) -> Investigation:
    inv = db.query(Investigation).filter(Investigation.id == inv_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    if inv.organization_id != org_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    return inv


def _latest_plan(db: Session, inv_id: str, org_id: str) -> Optional[InvestigationPlan]:
    return (
        db.query(InvestigationPlan)
        .filter(InvestigationPlan.investigation_id == inv_id, InvestigationPlan.organization_id == org_id)
        .order_by(InvestigationPlan.created_at.desc())
        .first()
    )


@router.get("/api/orchestrator/agents")
def get_registered_agents(ctx: AuthContext = Depends(require_permission("view_results"))):
    return list_agents_metadata()


@router.get("/api/orchestrator/dashboard")
def get_orchestrator_dashboard(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    tasks = db.query(InvestigationPlanTask).filter(InvestigationPlanTask.organization_id == ctx.organization_id).all()
    findings = db.query(AgentFinding).filter(AgentFinding.organization_id == ctx.organization_id).all()
    disagreements = db.query(AgentDisagreement).filter(AgentDisagreement.organization_id == ctx.organization_id).all()

    return {
        "total_tasks": len(tasks),
        "active_agents": len({t.agent_id for t in tasks if t.status == "running"}),
        "completed_tasks": sum(1 for t in tasks if t.status == "completed"),
        "failed_tasks": sum(1 for t in tasks if t.status == "failed"),
        "verified_findings": sum(1 for f in findings if f.verification_status == "Verified by evidence"),
        "unverified_findings": sum(1 for f in findings if f.verification_status != "Verified by evidence"),
        "disagreements": sum(1 for d in disagreements if d.status == "Unresolved"),
        "awaiting_human_review": sum(1 for f in findings if f.human_review_status == "Pending"),
    }


@router.post("/api/orchestrator/investigations/{investigation_id}/plan")
async def create_investigation_plan(
    investigation_id: str,
    payload: PlanCreateIn,
    ctx: AuthContext = Depends(require_permission("create_investigation")),
    db: Session = Depends(get_db),
):
    inv = _get_org_inv(db, investigation_id, ctx.organization_id)
    if payload.mode not in ("manual", "assisted", "autonomous"):
        raise HTTPException(status_code=400, detail="Invalid mode. Use manual, assisted, or autonomous.")

    docs_count = (
        db.query(InvestigationDocument)
        .filter(InvestigationDocument.investigation_id == investigation_id)
        .count()
    )
    if payload.mode == "autonomous" and docs_count == 0:
        raise HTTPException(status_code=400, detail="Upload at least one document before launching autonomous orchestration.")

    plan = await orchestrator_service.create_plan(
        db=db,
        organization_id=ctx.organization_id,
        investigation=inv,
        mode=payload.mode,
        requested_domains=payload.domains,
        requested_agents=payload.agents,
        max_agents=payload.max_agents,
        max_execution_seconds=payload.max_execution_seconds,
        actor_email=ctx.user.email,
    )
    if payload.mode == "autonomous":
        inv.processing_status = "processing"
        inv.error_message = None
        db.commit()
        await orchestrator_service.start_plan(db, plan, ctx.user.email)
    return get_investigation_plan(investigation_id, ctx, db)


@router.get("/api/orchestrator/investigations/{investigation_id}/plan")
def get_investigation_plan(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_inv(db, investigation_id, ctx.organization_id)
    plan = _latest_plan(db, investigation_id, ctx.organization_id)
    if not plan:
        return {"plan": None, "tasks": []}
    tasks = (
        db.query(InvestigationPlanTask)
        .filter(InvestigationPlanTask.plan_id == plan.id)
        .order_by(InvestigationPlanTask.task_order.asc())
        .all()
    )
    return {
        "plan": {
            "id": plan.id,
            "mode": plan.mode,
            "status": plan.status,
            "selected_domains": plan.selected_domains,
            "selected_agents": plan.selected_agents,
            "execution_limits": plan.execution_limits,
            "plan_summary": plan.plan_summary,
            "approved_by": plan.approved_by,
            "created_at": plan.created_at,
        },
        "tasks": [
            {
                "id": t.id,
                "task_order": t.task_order,
                "stage_group": t.stage_group,
                "agent_id": t.agent_id,
                "task_name": t.task_name,
                "depends_on": t.depends_on,
                "status": t.status,
                "output_summary": t.output_summary,
                "error_message": t.error_message,
            }
            for t in tasks
        ],
    }


@router.post("/api/orchestrator/investigations/{investigation_id}/start")
async def start_investigation_plan(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    inv = _get_org_inv(db, investigation_id, ctx.organization_id)
    docs_count = (
        db.query(InvestigationDocument)
        .filter(InvestigationDocument.investigation_id == investigation_id)
        .count()
    )
    if docs_count == 0:
        raise HTTPException(status_code=400, detail="Upload at least one document before starting an investigation plan.")
    plan = _latest_plan(db, investigation_id, ctx.organization_id)
    if not plan:
        raise HTTPException(status_code=404, detail="No investigation plan found. Generate a plan first.")
    await orchestrator_service.start_plan(db, plan, ctx.user.email)
    return {"started": True, "plan_id": plan.id, "status": plan.status}


@router.post("/api/orchestrator/investigations/{investigation_id}/pause")
def pause_investigation_plan(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    _get_org_inv(db, investigation_id, ctx.organization_id)
    plan = _latest_plan(db, investigation_id, ctx.organization_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found.")
    orchestrator_service.pause(db, plan)
    return {"paused": True, "status": plan.status}


@router.post("/api/orchestrator/investigations/{investigation_id}/resume")
async def resume_investigation_plan(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    _get_org_inv(db, investigation_id, ctx.organization_id)
    plan = _latest_plan(db, investigation_id, ctx.organization_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found.")
    await orchestrator_service.resume(db, plan, ctx.user.email)
    return {"resumed": True, "status": plan.status}


@router.post("/api/orchestrator/investigations/{investigation_id}/cancel")
async def cancel_investigation_plan(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    _get_org_inv(db, investigation_id, ctx.organization_id)
    plan = _latest_plan(db, investigation_id, ctx.organization_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found.")
    await orchestrator_service.cancel(db, plan, ctx.user.email)
    return {"cancelled": True, "status": plan.status}


@router.get("/api/orchestrator/investigations/{investigation_id}/status")
def get_orchestrator_status(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_inv(db, investigation_id, ctx.organization_id)
    plan_bundle = get_investigation_plan(investigation_id, ctx, db)
    consensus = consensus_engine.build_consensus(db, ctx.organization_id, investigation_id)
    return {**plan_bundle, "consensus": consensus}


@router.get("/api/orchestrator/investigations/{investigation_id}/findings")
def get_agent_findings(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_inv(db, investigation_id, ctx.organization_id)
    rows = (
        db.query(AgentFinding)
        .filter(AgentFinding.investigation_id == investigation_id, AgentFinding.organization_id == ctx.organization_id)
        .order_by(AgentFinding.created_at.desc())
        .all()
    )
    return [
        {
            "id": f.id,
            "agent_id": f.agent_id,
            "finding_code": f.finding_code,
            "category": f.category,
            "description": f.description,
            "evidence_references": f.evidence_references,
            "document_references": f.document_references,
            "verification_status": f.verification_status,
            "confidence": f.confidence,
            "uncertainty": f.uncertainty,
            "limitations": f.limitations,
            "recommended_action": f.recommended_action,
            "human_review_status": f.human_review_status,
        }
        for f in rows
    ]


@router.get("/api/orchestrator/investigations/{investigation_id}/disagreements")
def get_agent_disagreements(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_inv(db, investigation_id, ctx.organization_id)
    rows = (
        db.query(AgentDisagreement)
        .filter(AgentDisagreement.investigation_id == investigation_id, AgentDisagreement.organization_id == ctx.organization_id)
        .all()
    )
    return [
        {
            "id": d.id,
            "finding_a_id": d.finding_a_id,
            "disagreement_type": d.disagreement_type,
            "description": d.description,
            "resolving_evidence": d.resolving_evidence,
            "status": d.status,
            "resolution_note": d.resolution_note,
        }
        for d in rows
    ]


@router.post("/api/agent-findings/{finding_id}/verify")
async def verify_agent_finding_endpoint(
    finding_id: str,
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    f = db.query(AgentFinding).filter(AgentFinding.id == finding_id).first()
    if not f:
        raise HTTPException(status_code=404, detail="Agent finding not found.")
    if f.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    links = db.query(InvestigationDocument).filter(InvestigationDocument.investigation_id == f.investigation_id).all()
    audit_ids = [l.audit_id for l in links]
    ver, _ = await adversarial_verifier.verify_finding(db, ctx.organization_id, f.investigation_id, f, audit_ids)
    return {"finding_id": f.id, "outcome": ver.outcome, "rationale": ver.rationale}


@router.post("/api/agent-findings/{finding_id}/review")
def review_agent_finding_endpoint(
    finding_id: str,
    payload: FindingHumanReviewIn,
    ctx: AuthContext = Depends(require_permission("review_findings")),
    db: Session = Depends(get_db),
):
    f = db.query(AgentFinding).filter(AgentFinding.id == finding_id).first()
    if not f:
        raise HTTPException(status_code=404, detail="Agent finding not found.")
    if f.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    if payload.human_review_status not in ("Accepted", "Rejected", "Pending"):
        raise HTTPException(status_code=400, detail="Invalid human_review_status.")
    prev = f.human_review_status
    f.human_review_status = payload.human_review_status
    try:
        with integrity_service.lock_scope_for_events(db, "investigation", f.investigation_id):
            db.flush()
            investigation_event_service.record_event(
                db,
                f.investigation_id,
                "agent_finding_reviewed",
                f"Reviewer marked {f.finding_code} as {payload.human_review_status} (was {prev})",
                actor=ctx.user.email,
                details={"finding_id": f.id, "comment": payload.comment},
                commit=False,
            )
            db.commit()
    except Exception:
        db.rollback()
        raise
    return {"finding_id": f.id, "human_review_status": f.human_review_status}


@router.post("/api/disagreements/{disagreement_id}/resolve")
def resolve_disagreement(
    disagreement_id: str,
    payload: DisagreementResolveIn,
    ctx: AuthContext = Depends(require_permission("review_findings")),
    db: Session = Depends(get_db),
):
    d = db.query(AgentDisagreement).filter(AgentDisagreement.id == disagreement_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="Disagreement not found.")
    if d.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    d.status = "Resolved"
    d.resolution_note = payload.resolution_note
    try:
        with integrity_service.lock_scope_for_events(db, "investigation", d.investigation_id):
            db.flush()
            investigation_event_service.record_event(
                db,
                d.investigation_id,
                "disagreement_resolved",
                f"Resolved disagreement {d.id}: {payload.resolution_note}",
                actor=ctx.user.email,
                commit=False,
            )
            db.commit()
    except Exception:
        db.rollback()
        raise
    return {"id": d.id, "status": d.status, "resolution_note": d.resolution_note}


@router.get("/api/orchestrator/investigations/{investigation_id}/report")
def export_orchestrated_report(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("export_reports")),
    db: Session = Depends(get_db),
):
    inv = _get_org_inv(db, investigation_id, ctx.organization_id)
    plan = _latest_plan(db, investigation_id, ctx.organization_id)
    tasks = db.query(InvestigationPlanTask).filter(InvestigationPlanTask.plan_id == plan.id).all() if plan else []
    findings = db.query(AgentFinding).filter(AgentFinding.investigation_id == investigation_id).all()
    disagreements = db.query(AgentDisagreement).filter(AgentDisagreement.investigation_id == investigation_id).all()
    consensus = consensus_engine.build_consensus(db, ctx.organization_id, investigation_id)

    pdf_bytes = pdf_report_service.generate_orchestrated_investigation_pdf(
        db, inv, plan, tasks, findings, disagreements, consensus
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{investigation_id}_orchestrated_report.pdf"'},
    )


@router.post("/api/orchestrator/investigations/{investigation_id}/memory/inspect")
def inspect_investigation_memory(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_inv(db, investigation_id, ctx.organization_id)
    return memory_service.retrieve_relevant(db, ctx.organization_id, limit=20)


@router.post("/api/orchestrator/memory/{memory_id}/invalidate")
def invalidate_memory_record(
    memory_id: str,
    ctx: AuthContext = Depends(require_permission("review_findings")),
    db: Session = Depends(get_db),
):
    ok = memory_service.invalidate_memory(db, ctx.organization_id, memory_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Memory record not found in active organization.")
    return {"invalidated": True}


@router.get("/api/orchestrator/stream/{investigation_id}")
async def stream_orchestrator(
    investigation_id: str,
    last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID"),
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    _get_org_inv(db, investigation_id, ctx.organization_id)
    last_seq = int(last_event_id) if (last_event_id and last_event_id.isdigit()) else 0
    return StreamingResponse(
        streaming_service.subscribe(investigation_id, last_event_id=last_seq),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )
