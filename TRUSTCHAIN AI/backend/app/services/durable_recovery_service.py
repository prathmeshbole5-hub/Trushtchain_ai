import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from sqlalchemy.orm import Session
from app.models.maturity import AgentExecutionCheckpoint, AgentWorkerLease
from app.models.orchestrator import InvestigationPlan, InvestigationPlanTask
from app.services.integrity_service import integrity_service
from app.services.investigation_event_service import investigation_event_service


class DurableRecoveryService:
    """
    Manages persistent worker leases, heartbeats, execution checkpoints,
    and crash recovery so interrupted investigations resume without
    repeating already-completed tasks.
    """

    LEASE_TTL_SECONDS = 120

    def acquire_lease(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        task_id: str,
        worker_id: str,
    ) -> AgentWorkerLease | None:
        now = datetime.now(timezone.utc)
        existing = (
            db.query(AgentWorkerLease)
            .filter(
                AgentWorkerLease.task_id == task_id,
                AgentWorkerLease.status == "active",
            )
            .first()
        )
        if existing:
            exp = existing.lease_expires_at
            exp_utc = exp.replace(tzinfo=timezone.utc) if exp.tzinfo is None else exp
            if exp_utc > now:
                return None  # Another active worker holds a valid lease
            existing.status = "expired"

        lease = AgentWorkerLease(
            id=f"LSE-{uuid.uuid4().hex[:8].upper()}",
            organization_id=organization_id,
            investigation_id=investigation_id,
            task_id=task_id,
            worker_id=worker_id,
            status="active",
            lease_expires_at=now + timedelta(seconds=self.LEASE_TTL_SECONDS),
            heartbeat_at=now,
        )
        db.add(lease)
        db.commit()
        db.refresh(lease)
        return lease

    def release_lease(self, db: Session, lease_id: str) -> None:
        lease = db.query(AgentWorkerLease).filter(AgentWorkerLease.id == lease_id).first()
        if lease:
            lease.status = "released"
            db.commit()

    def save_checkpoint(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        plan_id: str,
        last_completed_stage: int,
        completed_task_ids: list[str],
        event_sequence: int = 0,
    ) -> AgentExecutionCheckpoint:
        cp = AgentExecutionCheckpoint(
            id=f"CHK-{uuid.uuid4().hex[:8].upper()}",
            organization_id=organization_id,
            investigation_id=investigation_id,
            plan_id=plan_id,
            last_completed_stage=last_completed_stage,
            completed_task_ids=completed_task_ids,
            event_sequence=event_sequence,
            checkpoint_data={"saved_at": datetime.now(timezone.utc).isoformat()},
        )
        db.add(cp)
        db.commit()
        db.refresh(cp)
        return cp

    def get_recovery_state(self, db: Session, organization_id: str, investigation_id: str) -> dict[str, Any]:
        plan = (
            db.query(InvestigationPlan)
            .filter(
                InvestigationPlan.investigation_id == investigation_id,
                InvestigationPlan.organization_id == organization_id,
            )
            .order_by(InvestigationPlan.created_at.desc())
            .first()
        )
        tasks = (
            db.query(InvestigationPlanTask)
            .filter(InvestigationPlanTask.plan_id == plan.id)
            .order_by(InvestigationPlanTask.task_order.asc())
            .all()
            if plan
            else []
        )
        leases = (
            db.query(AgentWorkerLease)
            .filter(
                AgentWorkerLease.investigation_id == investigation_id,
                AgentWorkerLease.organization_id == organization_id,
            )
            .order_by(AgentWorkerLease.created_at.desc())
            .limit(20)
            .all()
        )
        checkpoints = (
            db.query(AgentExecutionCheckpoint)
            .filter(
                AgentExecutionCheckpoint.investigation_id == investigation_id,
                AgentExecutionCheckpoint.organization_id == organization_id,
            )
            .order_by(AgentExecutionCheckpoint.created_at.desc())
            .limit(10)
            .all()
        )

        now = datetime.now(timezone.utc)
        expired_active = 0
        for ls in leases:
            exp = ls.lease_expires_at.replace(tzinfo=timezone.utc) if ls.lease_expires_at.tzinfo is None else ls.lease_expires_at
            if ls.status == "active" and exp <= now:
                expired_active += 1

        recoverable_tasks = [
            t.id for t in tasks if t.status in ("running", "failed", "paused")
        ]
        return {
            "investigation_id": investigation_id,
            "plan_id": plan.id if plan else None,
            "plan_status": plan.status if plan else None,
            "completed_tasks": [t.id for t in tasks if t.status == "completed"],
            "recoverable_tasks": recoverable_tasks,
            "expired_leases": expired_active,
            "latest_checkpoint": {
                "id": checkpoints[0].id,
                "last_completed_stage": checkpoints[0].last_completed_stage,
                "completed_task_ids": checkpoints[0].completed_task_ids,
                "created_at": checkpoints[0].created_at,
            }
            if checkpoints
            else None,
            "leases": [
                {
                    "id": l.id,
                    "task_id": l.task_id,
                    "worker_id": l.worker_id,
                    "status": l.status,
                    "lease_expires_at": l.lease_expires_at,
                }
                for l in leases
            ],
        }

    def recover_investigation(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        actor_email: str,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        leases = (
            db.query(AgentWorkerLease)
            .filter(
                AgentWorkerLease.investigation_id == investigation_id,
                AgentWorkerLease.organization_id == organization_id,
                AgentWorkerLease.status == "active",
            )
            .all()
        )
        expired_count = 0
        for ls in leases:
            exp = ls.lease_expires_at.replace(tzinfo=timezone.utc) if ls.lease_expires_at.tzinfo is None else ls.lease_expires_at
            if exp <= now:
                ls.status = "expired"
                expired_count += 1

        plan = (
            db.query(InvestigationPlan)
            .filter(
                InvestigationPlan.investigation_id == investigation_id,
                InvestigationPlan.organization_id == organization_id,
            )
            .order_by(InvestigationPlan.created_at.desc())
            .first()
        )
        if not plan:
            return {"recovered": False, "reason": "No plan found."}

        tasks = db.query(InvestigationPlanTask).filter(InvestigationPlanTask.plan_id == plan.id).all()
        reset_ids: list[str] = []
        skipped_completed: list[str] = []
        for t in tasks:
            if t.status == "completed":
                skipped_completed.append(t.id)
            elif t.status in ("running", "failed", "paused"):
                t.status = "queued"
                t.retry_count += 1
                reset_ids.append(t.id)

        try:
            with integrity_service.lock_scope_for_events(db, "investigation", investigation_id):
                if reset_ids:
                    plan.status = "approved"
                db.flush()
                investigation_event_service.record_event(
                    db,
                    investigation_id,
                    "orchestration_recovered",
                    f"Recovered {len(reset_ids)} task(s); preserved {len(skipped_completed)} completed task(s); expired {expired_count} stale lease(s).",
                    actor=actor_email,
                    commit=False,
                )
                db.commit()
        except Exception:
            db.rollback()
            raise
        return {
            "recovered": True,
            "plan_id": plan.id,
            "reset_task_ids": reset_ids,
            "preserved_completed_task_ids": skipped_completed,
            "expired_leases_cleared": expired_count,
        }


durable_recovery_service = DurableRecoveryService()
