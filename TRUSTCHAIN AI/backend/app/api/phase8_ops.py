from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from app.core.security import AuthContext, require_permission
from app.database.session import get_db
from app.models.investigation import Investigation
from app.models.maturity import RedTeamExecution
from app.services.cost_routing_service import cost_routing_service
from app.services.durable_recovery_service import durable_recovery_service
from app.services.red_team_service import RED_TEAM_CASES, red_team_service

router = APIRouter()


class BudgetSetIn(BaseModel):
    max_tokens: int = Field(default=100000, ge=100)
    max_model_calls: int = Field(default=50, ge=1)
    max_cost_usd: float = Field(default=2.0, ge=0.01)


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


# --- BUDGET ENFORCEMENT ---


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
