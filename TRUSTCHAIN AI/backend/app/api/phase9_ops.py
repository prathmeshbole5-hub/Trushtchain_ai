from datetime import datetime, timezone
from typing import Any, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from app.core.llm_provider import llm_provider
from app.core.security import AuthContext, get_current_user, require_permission
from app.database.session import get_db
from app.models.security import User
from app.services.backup_service import backup_service
from app.services.connector_service import connector_service
from app.services.demo_service import demo_service
from app.services.load_test_service import load_test_service
from app.services.performance_benchmark_service import performance_benchmark_service
from app.services.readiness_service import readiness_service
from app.services.security_validation_service import security_validation_service

router = APIRouter()


class OnboardingProgressIn(BaseModel):
    step: int = Field(default=0, ge=0, le=10)
    completed: Optional[bool] = None
    skipped: Optional[bool] = None


class ConnectorConfigureIn(BaseModel):
    connector_type: str
    scopes: Optional[list[str]] = None
    credentials: Optional[dict[str, Any]] = None
    config: Optional[dict[str, Any]] = None


class BackupVerifyIn(BaseModel):
    backup_filename: str
    expected_sha256: str


class PerfTargetsIn(BaseModel):
    claim_extraction_ms: float = 500.0
    hybrid_retrieval_ms: float = 500.0
    nli_verification_ms: float = 500.0
    db_roundtrip_ms: float = 100.0
    peak_memory_mb: float = 256.0


class LoadTestIn(BaseModel):
    concurrency_levels: list[int] = Field(default_factory=lambda: [1, 5, 10])


class ProbeAIIn(BaseModel):
    provider: Optional[str] = None


# --- ONBOARDING (PER-USER, NO SENSITIVE ORG EXPOSURE) ---


@router.get("/api/onboarding/status")
def get_onboarding_status(user: User = Depends(get_current_user)):
    return {
        "user_id": user.id,
        "onboarding_completed": bool(user.onboarding_completed),
        "onboarding_skipped": bool(user.onboarding_skipped),
        "onboarding_step": int(user.onboarding_step or 0),
        "onboarding_completed_at": user.onboarding_completed_at,
        "should_show": not bool(user.onboarding_completed or user.onboarding_skipped),
    }


@router.post("/api/onboarding/progress")
def update_onboarding_progress(
    payload: OnboardingProgressIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user.onboarding_step = payload.step
    if payload.completed is True:
        user.onboarding_completed = True
        user.onboarding_completed_at = datetime.now(timezone.utc)
    if payload.skipped is True:
        user.onboarding_skipped = True
    if payload.completed is False and payload.skipped is False:
        user.onboarding_completed = False
        user.onboarding_skipped = False
    db.commit()
    db.refresh(user)
    return {
        "onboarding_completed": bool(user.onboarding_completed),
        "onboarding_skipped": bool(user.onboarding_skipped),
        "onboarding_step": int(user.onboarding_step or 0),
        "should_show": not bool(user.onboarding_completed or user.onboarding_skipped),
    }


# --- INTEGRATION CONNECTORS ---


@router.get("/api/connectors")
def list_connectors(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    return connector_service.list_registry_and_configs(db, ctx.organization_id)


@router.post("/api/connectors/configure")
def configure_connector(
    payload: ConnectorConfigureIn,
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    cfg = connector_service.configure_connector(
        db=db,
        organization_id=ctx.organization_id,
        connector_type=payload.connector_type,
        actor_email=ctx.user.email,
        scopes=payload.scopes,
        credentials_payload=payload.credentials,
        config_json=payload.config,
    )
    return {
        "id": cfg.id,
        "connector_type": cfg.connector_type,
        "status": cfg.status,
        "scopes": cfg.scopes,
        "has_encrypted_credentials": bool(cfg.encrypted_credentials),
    }


@router.post("/api/connectors/{connector_id}/disconnect")
def disconnect_connector(
    connector_id: str,
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    cfg = connector_service.disconnect_connector(db, ctx.organization_id, connector_id, ctx.user.email)
    return {"id": cfg.id, "connector_type": cfg.connector_type, "status": cfg.status}


@router.post("/api/connectors/{connector_id}/sync")
def sync_connector(
    connector_id: str,
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    return connector_service.trigger_sync(db, ctx.organization_id, connector_id, ctx.user.email)


@router.get("/api/connectors/imports")
def list_connector_imports(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    return connector_service.list_import_logs(db, ctx.organization_id)


# --- BACKUP & RESTORE ---


@router.post("/api/ops/backup")
def create_backup(
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    return backup_service.create_backup(db, ctx.organization_id)


@router.post("/api/ops/backup/verify")
def verify_backup_restore(
    payload: BackupVerifyIn,
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    res = backup_service.verify_backup_restore(
        payload.backup_filename, payload.expected_sha256, db=db, organization_id=ctx.organization_id
    )
    readiness_service.record_verification(
        db=db,
        organization_id=ctx.organization_id,
        item_key="rel_backup",
        category="Reliability",
        title="Backup & restore integrity verified",
        status="Passed" if res.get("verified") else "Failed",
        evidence_summary=f"Checksummed backup restore check ({payload.backup_filename}): verified={res.get('verified')}",
        evidence_details=res,
        actor_email=ctx.user.email,
    )
    if payload.backup_filename.endswith(".dump"):
        readiness_service.record_verification(
            db=db,
            organization_id=ctx.organization_id,
            item_key="stg_pg_backup",
            category="Staging Gates",
            title="PostgreSQL backup & restore verified",
            status="Passed" if res.get("verified") else "Failed",
            evidence_summary=f"PostgreSQL pg_dump verification ({payload.backup_filename}): verified={res.get('verified')}",
            evidence_details=res,
            actor_email=ctx.user.email,
        )
    return res


@router.post("/api/ops/probe-ai")
async def probe_live_ai_provider(
    payload: ProbeAIIn = ProbeAIIn(),
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    res = await llm_provider.probe_provider(payload.provider)
    status = "Passed" if res.get("status") == "passed" else ("Blocked" if res.get("status") == "blocked_no_credentials" else "Failed")
    readiness_service.record_verification(
        db=db,
        organization_id=ctx.organization_id,
        item_key="stg_live_ai",
        category="Staging Gates",
        title="Live AI provider verified",
        status=status,
        evidence_summary=f"Provider={res.get('provider')} status={res.get('status')} ({res.get('failure_type') or 'ok'})",
        evidence_details=res,
        actor_email=ctx.user.email,
    )
    return res


@router.post("/api/ops/load-test")
async def run_load_test_suite(
    payload: LoadTestIn = LoadTestIn(),
    ctx: AuthContext = Depends(require_permission("view_monitoring")),
    db: Session = Depends(get_db),
):
    report = await load_test_service.run_load_suite(db, ctx.organization_id, payload.concurrency_levels)
    max_users = max([l["concurrent_users"] for l in report["levels"]], default=0)
    readiness_service.record_verification(
        db=db,
        organization_id=ctx.organization_id,
        item_key="stg_load_test",
        category="Staging Gates",
        title="Multi-user load testing executed",
        status="Passed" if report["all_passed"] else "Failed",
        evidence_summary=f"Tested up to {max_users} concurrent users in {report['test_duration_seconds']}s (peak mem {report['peak_traced_memory_mb']} MB).",
        evidence_details=report,
        actor_email=ctx.user.email,
    )
    return report


# --- SECURITY VALIDATION ---


@router.post("/api/security/validate")
def run_security_validation(
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    report = security_validation_service.run_validation_suite(db, ctx.organization_id)
    by_code = {c["test_case"]: c for c in report["cases"]}
    readiness_service.record_verification(
        db, ctx.organization_id, "sec_isolation", "Security", "Cross-tenant isolation validated",
        "Passed" if by_code.get("SEC-06", {}).get("passed") else "Failed",
        by_code.get("SEC-06", {}).get("actual_result", ""), report, ctx.user.email,
    )
    readiness_service.record_verification(
        db, ctx.organization_id, "sec_rbac", "Security", "RBAC & authorization tests passing",
        "Passed" if by_code.get("SEC-02", {}).get("passed") else "Failed",
        by_code.get("SEC-02", {}).get("actual_result", ""), report, ctx.user.email,
    )
    readiness_service.record_verification(
        db, ctx.organization_id, "sec_upload", "Security", "File upload validation & path traversal tested",
        "Passed" if by_code.get("SEC-03", {}).get("passed") else "Failed",
        by_code.get("SEC-03", {}).get("actual_result", ""), report, ctx.user.email,
    )
    readiness_service.record_verification(
        db, ctx.organization_id, "stg_cross_tenant", "Staging Gates", "Cross-tenant access testing passed",
        "Passed" if by_code.get("SEC-06", {}).get("passed") else "Failed",
        by_code.get("SEC-06", {}).get("actual_result", ""), report, ctx.user.email,
    )
    readiness_service.record_verification(
        db, ctx.organization_id, "stg_refresh_token", "Staging Gates", "Refresh token lifecycle & reuse rejection verified",
        "Passed" if by_code.get("SEC-01", {}).get("passed") else "Failed",
        by_code.get("SEC-01", {}).get("actual_result", ""), report, ctx.user.email,
    )
    return report


# --- PERFORMANCE BENCHMARKS ---


@router.post("/api/performance/run")
async def run_performance_benchmarks(
    payload: PerfTargetsIn = PerfTargetsIn(),
    ctx: AuthContext = Depends(require_permission("view_monitoring")),
    db: Session = Depends(get_db),
):
    report = await performance_benchmark_service.run_benchmarks(db, payload.model_dump())
    readiness_service.record_verification(
        db, ctx.organization_id, "perf_benchmarks", "Performance", "Reproducible workload benchmarks executed",
        "Passed" if report["all_targets_met"] else "Failed",
        f"Throughput {report['measured_summary']['throughput_ops_per_sec']} ops/s across {len(report['workloads'])} workloads.",
        report, ctx.user.email,
    )
    readiness_service.record_verification(
        db, ctx.organization_id, "perf_memory", "Performance", "Traced memory usage measured",
        "Passed" if report["measured_summary"]["peak_traced_memory_mb"] <= payload.peak_memory_mb else "Failed",
        f"Peak traced memory: {report['measured_summary']['peak_traced_memory_mb']} MB (target <= {payload.peak_memory_mb} MB).",
        report["measured_summary"], ctx.user.email,
    )
    return report


# --- END-TO-END DEMONSTRATION ---


@router.get("/api/demo/answer-key")
def get_demo_answer_key(ctx: AuthContext = Depends(require_permission("view_results"))):
    return demo_service.get_answer_key()


@router.post("/api/demo/run")
async def run_e2e_demo(
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    res = await demo_service.run_end_to_end_demo(db, ctx.organization_id, ctx.user.email)
    readiness_service.record_verification(
        db, ctx.organization_id, "stg_demo", "Staging Gates", "Full staging demonstration verified",
        "Passed" if res.get("claims_count", 0) >= 4 and res.get("pdf_report_bytes", 0) > 1000 else "Failed",
        f"Demo audit {res.get('audit_id')} completed: claims={res.get('claims_count')}, issues={res.get('issues_count')}, pdf={res.get('pdf_report_bytes')} bytes.",
        res, ctx.user.email,
    )
    return res


@router.post("/api/demo/reset")
def reset_e2e_demo(
    ctx: AuthContext = Depends(require_permission("create_investigation")),
    db: Session = Depends(get_db),
):
    return demo_service.reset_demo_data(db, ctx.organization_id, ctx.user.email)


# --- LAUNCH READINESS ---


@router.get("/api/readiness/summary")
def get_launch_readiness(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    return readiness_service.evaluate_readiness(db, ctx.organization_id)
