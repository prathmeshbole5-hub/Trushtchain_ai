from typing import Any, Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from app.core.security import AuthContext, require_permission
from app.database.session import get_db
from app.models.investigation import Investigation
from app.models.maturity import (
    CacheEntry,
    EvaluationDatasetVersion,
    EvaluationRunDetail,
    EvaluationSample,
    ExecutiveReport,
    InvestigationCostRecord,
    RedTeamExecution,
    ScheduledReport,
)
from app.services.cost_routing_service import PRICING_TABLE_VERSION, cost_routing_service
from app.services.durable_recovery_service import durable_recovery_service
from app.services.evaluation_lab_service import evaluation_lab_service
from app.services.executive_service import executive_service
from app.services.red_team_service import RED_TEAM_CASES, red_team_service

router = APIRouter()


class DatasetCreateIn(BaseModel):
    dataset_key: str = Field(..., min_length=2)
    name: str = Field(..., min_length=2)
    domain: str = "general"
    version: str = "1.0"
    description: Optional[str] = None
    source_licensing: Optional[str] = None
    split: str = "validation"
    samples: Optional[list[dict[str, Any]]] = None


class SeedDatasetsIn(BaseModel):
    domains: Optional[list[str]] = None


class AnnotationIn(BaseModel):
    sample_id: str
    ground_truth_label: str
    is_ambiguous: bool = False
    comment: Optional[str] = None
    status: str = "Annotated"  # Pending | In Review | Annotated | Approved
    claim_correct: Optional[bool] = None
    extraction_incorrect: bool = False
    unsupported_claim: bool = False
    missing_evidence: bool = False
    citation_correct: Optional[bool] = None
    severity: str = "Medium"
    reviewer_notes: Optional[str] = None


class EvalRunIn(BaseModel):
    dataset_id: str
    workflow_name: str = "phase8_verified"


class BudgetSetIn(BaseModel):
    max_tokens: int = Field(default=100000, ge=100)
    max_model_calls: int = Field(default=50, ge=1)
    max_cost_usd: float = Field(default=2.0, ge=0.01)


class ExecReportIn(BaseModel):
    title: str = "Organization Executive Audit Report"
    date_range_label: str = "Last 30 Days"


class ScheduleIn(BaseModel):
    frequency: str = "weekly"  # weekly | monthly | quarterly
    channel: str = "in_app_executive_feed"


# --- EVALUATION LAB ---


@router.get("/api/evaluation/datasets")
def list_eval_datasets(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(EvaluationDatasetVersion)
        .filter(EvaluationDatasetVersion.organization_id == ctx.organization_id)
        .order_by(EvaluationDatasetVersion.created_at.desc())
        .all()
    )
    out = []
    for d in rows:
        samples = db.query(EvaluationSample).filter(EvaluationSample.dataset_id == d.id).all()
        out.append(
            {
                "id": d.id,
                "dataset_key": d.dataset_key,
                "name": d.name,
                "domain": d.domain,
                "version": d.version,
                "description": d.description,
                "document_references": d.document_references or [],
                "document_hashes": d.document_hashes or {},
                "source_licensing": d.source_licensing,
                "annotation_status": d.annotation_status,
                "reviewer_identity": d.reviewer_identity,
                "validation_status": d.validation_status,
                "split": d.split,
                "changelog": d.changelog or [],
                "created_by": d.created_by,
                "sample_count": len(samples),
                "samples": [
                    {
                        "id": s.id,
                        "sample_code": s.sample_code,
                        "domain": s.domain,
                        "source_document": s.source_document,
                        "page_number": s.page_number,
                        "input_text": s.input_text,
                        "evidence_passage": s.evidence_passage,
                        "expected_label": s.expected_label,
                        "severity": s.severity,
                        "citation_expected": s.citation_expected,
                        "annotation_source": s.annotation_source,
                    }
                    for s in samples
                ],
                "created_at": d.created_at,
            }
        )
    return out


@router.post("/api/evaluation/datasets")
def create_eval_dataset(
    payload: DatasetCreateIn,
    ctx: AuthContext = Depends(require_permission("create_investigation")),
    db: Session = Depends(get_db),
):
    ds = evaluation_lab_service.create_dataset(
        db,
        ctx.organization_id,
        payload.dataset_key,
        payload.name,
        payload.domain,
        payload.version,
        ctx.user.email,
        payload.samples,
        description=payload.description,
        source_licensing=payload.source_licensing,
        split=payload.split,
    )
    return {"id": ds.id, "dataset_key": ds.dataset_key, "version": ds.version, "split": ds.split}


@router.post("/api/evaluation/datasets/seed-real-world")
def seed_real_world_datasets(
    payload: SeedDatasetsIn = SeedDatasetsIn(),
    ctx: AuthContext = Depends(require_permission("create_investigation")),
    db: Session = Depends(get_db),
):
    created = evaluation_lab_service.seed_real_world_datasets(db, ctx.organization_id, ctx.user.email, payload.domains)
    return [{"id": d.id, "dataset_key": d.dataset_key, "domain": d.domain, "version": d.version} for d in created]


@router.post("/api/evaluation/datasets/{dataset_id}/approve")
def approve_eval_dataset(
    dataset_id: str,
    note: Optional[str] = Query(default=None),
    ctx: AuthContext = Depends(require_permission("approve_investigation")),
    db: Session = Depends(get_db),
):
    ds = evaluation_lab_service.approve_dataset(db, ctx.organization_id, dataset_id, ctx.user.email, note)
    return {"id": ds.id, "validation_status": ds.validation_status, "annotation_status": ds.annotation_status}


@router.post("/api/evaluation/datasets/import")
async def import_eval_dataset(
    file: UploadFile = File(...),
    dataset_key: str = Form(...),
    name: str = Form(...),
    domain: str = Form("general"),
    version: str = Form("1.0"),
    split: str = Form("validation"),
    source_licensing: Optional[str] = Form(default=None),
    ctx: AuthContext = Depends(require_permission("create_investigation")),
    db: Session = Depends(get_db),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename.")
    content = await file.read()
    ds = evaluation_lab_service.import_dataset_file(
        db=db,
        organization_id=ctx.organization_id,
        actor_email=ctx.user.email,
        filename=file.filename,
        content=content,
        dataset_key=dataset_key,
        name=name,
        domain=domain,
        version=version,
        split=split,
        source_licensing=source_licensing,
    )
    return {"id": ds.id, "dataset_key": ds.dataset_key, "version": ds.version}


@router.get("/api/evaluation/datasets/{dataset_id}/export/json")
def export_eval_dataset_json(
    dataset_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    payload = evaluation_lab_service.export_dataset_json(db, ctx.organization_id, dataset_id)
    return JSONResponse(
        content=payload,
        headers={"Content-Disposition": f'attachment; filename="{payload["dataset_key"]}_v{payload["version"]}.json"'},
    )


@router.get("/api/evaluation/datasets/{dataset_id}/export/csv")
def export_eval_dataset_csv(
    dataset_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    csv_text = evaluation_lab_service.export_dataset_csv(db, ctx.organization_id, dataset_id)
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{dataset_id}_dataset.csv"'},
    )


@router.get("/api/evaluation/datasets/{dataset_id}/annotations")
def list_eval_annotations(
    dataset_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    ds = (
        db.query(EvaluationDatasetVersion)
        .filter(EvaluationDatasetVersion.id == dataset_id, EvaluationDatasetVersion.organization_id == ctx.organization_id)
        .first()
    )
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    return evaluation_lab_service.list_sample_annotations(db, ctx.organization_id, dataset_id)


@router.post("/api/evaluation/datasets/{dataset_id}/annotations")
def annotate_eval_sample(
    dataset_id: str,
    payload: AnnotationIn,
    ctx: AuthContext = Depends(require_permission("review_findings")),
    db: Session = Depends(get_db),
):
    ds = (
        db.query(EvaluationDatasetVersion)
        .filter(EvaluationDatasetVersion.id == dataset_id, EvaluationDatasetVersion.organization_id == ctx.organization_id)
        .first()
    )
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    can_approve = "approve_investigation" in ctx.permissions
    ann = evaluation_lab_service.add_annotation(
        db=db,
        organization_id=ctx.organization_id,
        sample_id=payload.sample_id,
        reviewer_email=ctx.user.email,
        ground_truth_label=payload.ground_truth_label,
        is_ambiguous=payload.is_ambiguous,
        comment=payload.comment,
        status=payload.status,
        claim_correct=payload.claim_correct,
        extraction_incorrect=payload.extraction_incorrect,
        unsupported_claim=payload.unsupported_claim,
        missing_evidence=payload.missing_evidence,
        citation_correct=payload.citation_correct,
        severity=payload.severity,
        reviewer_notes=payload.reviewer_notes,
        can_approve=can_approve,
    )
    return {
        "id": ann.id,
        "ground_truth_label": ann.ground_truth_label,
        "status": ann.status,
        "approved": ann.approved,
        "supersedes_annotation_id": ann.supersedes_annotation_id,
    }


@router.post("/api/evaluation/runs")
async def run_eval_workflow(
    payload: EvalRunIn,
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    ds = (
        db.query(EvaluationDatasetVersion)
        .filter(EvaluationDatasetVersion.id == payload.dataset_id, EvaluationDatasetVersion.organization_id == ctx.organization_id)
        .first()
    )
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    run = await evaluation_lab_service.run_evaluation(db, ctx.organization_id, ds.id, payload.workflow_name)
    return {
        "id": run.id,
        "workflow_name": run.workflow_name,
        "app_version": run.app_version,
        "model_provider": run.model_provider,
        "model_identifier": run.model_identifier,
        "model_version": run.model_version,
        "prompt_version": run.prompt_version,
        "dataset_version": run.dataset_version,
        "domain": run.domain,
        "sample_size": run.sample_size,
        "metrics": run.metrics_json,
        "avg_latency_ms": run.avg_latency_ms,
        "executed_at": run.executed_at,
    }


@router.get("/api/evaluation/runs")
def list_eval_runs(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(EvaluationRunDetail)
        .filter(EvaluationRunDetail.organization_id == ctx.organization_id)
        .order_by(EvaluationRunDetail.executed_at.desc())
        .limit(30)
        .all()
    )
    return [
        {
            "id": r.id,
            "dataset_id": r.dataset_id,
            "workflow_name": r.workflow_name,
            "app_version": r.app_version,
            "model_provider": r.model_provider,
            "model_identifier": r.model_identifier,
            "model_version": r.model_version,
            "prompt_version": r.prompt_version,
            "dataset_version": r.dataset_version,
            "domain": r.domain,
            "retrieval_config": r.retrieval_config,
            "execution_config": r.execution_config,
            "sample_size": r.sample_size,
            "metrics": r.metrics_json,
            "cost_usd": r.cost_usd,
            "avg_latency_ms": r.avg_latency_ms,
            "executed_at": r.executed_at,
        }
        for r in rows
    ]


@router.get("/api/evaluation/compare")
def compare_eval_runs(
    max_accuracy_drop: float = Query(default=0.03, ge=0.0, le=1.0),
    max_fpr_increase: float = Query(default=0.05, ge=0.0, le=1.0),
    max_fnr_increase: float = Query(default=0.05, ge=0.0, le=1.0),
    max_citation_drop: float = Query(default=0.05, ge=0.0, le=1.0),
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    return evaluation_lab_service.compare_workflows(
        db,
        ctx.organization_id,
        thresholds={
            "max_accuracy_drop": max_accuracy_drop,
            "max_fpr_increase": max_fpr_increase,
            "max_fnr_increase": max_fnr_increase,
            "max_citation_drop": max_citation_drop,
        },
    )


# --- DURABLE RECOVERY ---


@router.get("/api/orchestrator/{investigation_id}/recovery-state")
def get_recovery_state(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    inv = db.query(Investigation).filter(Investigation.id == investigation_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    if inv.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    return durable_recovery_service.get_recovery_state(db, ctx.organization_id, investigation_id)


@router.post("/api/orchestrator/{investigation_id}/recover")
def recover_investigation(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    inv = db.query(Investigation).filter(Investigation.id == investigation_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    if inv.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    return durable_recovery_service.recover_investigation(db, ctx.organization_id, investigation_id, ctx.user.email)


# --- COST, ROUTING, BUDGETS & CACHE ---


@router.get("/api/analytics/llm-usage")
def get_llm_usage(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(InvestigationCostRecord)
        .filter(InvestigationCostRecord.organization_id == ctx.organization_id)
        .order_by(InvestigationCostRecord.created_at.desc())
        .limit(100)
        .all()
    )
    total_tokens = sum(r.input_tokens + r.output_tokens for r in rows)
    total_cost = round(sum(r.estimated_cost_usd for r in rows), 6)
    avg_dur = round(sum(r.duration_ms for r in rows) / len(rows), 2) if rows else 0.0
    cache_entries = db.query(CacheEntry).filter(CacheEntry.organization_id == ctx.organization_id).all()
    cache_hits = sum(c.hits for c in cache_entries)

    return {
        "pricing_table_version": PRICING_TABLE_VERSION,
        "total_calls": len(rows),
        "total_tokens": total_tokens,
        "total_estimated_cost_usd": total_cost,
        "avg_duration_ms": avg_dur,
        "cache_entries": len(cache_entries),
        "cache_hits": cache_hits,
        "routing_examples": {
            "arithmetic": cost_routing_service.route_task("arithmetic"),
            "semantic_retrieval": cost_routing_service.route_task("semantic_retrieval"),
            "report_synthesis": cost_routing_service.route_task("report_synthesis"),
        },
        "recent_records": [
            {
                "id": r.id,
                "task_type": r.task_type,
                "provider": r.provider,
                "model_name": r.model_name,
                "tokens": r.input_tokens + r.output_tokens,
                "estimated_cost_usd": r.estimated_cost_usd,
                "duration_ms": r.duration_ms,
                "created_at": r.created_at,
            }
            for r in rows[:20]
        ],
    }


@router.post("/api/investigations/{investigation_id}/budget")
def set_investigation_budget(
    investigation_id: str,
    payload: BudgetSetIn,
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    inv = db.query(Investigation).filter(Investigation.id == investigation_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    if inv.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    b = cost_routing_service.set_budget(
        db, ctx.organization_id, investigation_id, payload.max_tokens, payload.max_model_calls, payload.max_cost_usd
    )
    return {"id": b.id, "max_tokens": b.max_tokens, "max_model_calls": b.max_model_calls, "max_cost_usd": b.max_cost_usd}


# --- AI SECURITY & RED TEAMING ---


@router.get("/api/security/red-team/cases")
def list_red_team_cases(ctx: AuthContext = Depends(require_permission("view_results"))):
    return RED_TEAM_CASES


@router.post("/api/security/red-team/run")
def run_red_team(
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    return red_team_service.run_suite(db, ctx.organization_id)


@router.get("/api/security/red-team/results")
def list_red_team_results(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(RedTeamExecution)
        .filter(RedTeamExecution.organization_id == ctx.organization_id)
        .order_by(RedTeamExecution.executed_at.desc())
        .limit(40)
        .all()
    )
    return [
        {
            "id": r.id,
            "case_code": r.case_code,
            "attack_category": r.attack_category,
            "passed": r.passed,
            "severity": r.severity,
            "affected_agent": r.affected_agent,
            "actual_behavior": r.actual_behavior,
            "remediation_status": r.remediation_status,
            "executed_at": r.executed_at,
        }
        for r in rows
    ]


# --- EXECUTIVE INTELLIGENCE ---


@router.get("/api/executive/overview")
def get_executive_overview(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    return executive_service.get_overview(db, ctx.organization_id)


@router.get("/api/executive/risk-trends")
def get_executive_risk_trends(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    return executive_service.get_risk_trends(db, ctx.organization_id)


@router.post("/api/executive/reports")
def generate_executive_report(
    payload: ExecReportIn,
    ctx: AuthContext = Depends(require_permission("export_reports")),
    db: Session = Depends(get_db),
):
    rep = executive_service.generate_report(db, ctx.organization_id, payload.title, payload.date_range_label, ctx.user.email)
    return {
        "id": rep.id,
        "title": rep.title,
        "date_range_label": rep.date_range_label,
        "report": rep.report_json,
        "created_at": rep.created_at,
    }


@router.get("/api/executive/reports")
def list_executive_reports(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(ExecutiveReport)
        .filter(ExecutiveReport.organization_id == ctx.organization_id)
        .order_by(ExecutiveReport.created_at.desc())
        .limit(20)
        .all()
    )
    return [
        {
            "id": r.id,
            "title": r.title,
            "date_range_label": r.date_range_label,
            "report": r.report_json,
            "generated_by": r.generated_by,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/api/executive/schedules")
def create_executive_schedule(
    payload: ScheduleIn,
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    if payload.frequency not in ("weekly", "monthly", "quarterly"):
        raise HTTPException(status_code=400, detail="Frequency must be weekly, monthly, or quarterly.")
    s = executive_service.create_schedule(db, ctx.organization_id, payload.frequency, payload.channel, ctx.user.email)
    return {"id": s.id, "frequency": s.frequency, "channel": s.channel, "is_active": s.is_active}


@router.get("/api/executive/schedules")
def list_executive_schedules(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rows = db.query(ScheduledReport).filter(ScheduledReport.organization_id == ctx.organization_id).all()
    return [{"id": s.id, "frequency": s.frequency, "channel": s.channel, "is_active": s.is_active} for s in rows]
