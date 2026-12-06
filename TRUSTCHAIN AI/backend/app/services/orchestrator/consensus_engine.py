from typing import Any
from sqlalchemy.orm import Session
from app.models.orchestrator import AgentDisagreement, AgentFinding, InvestigationPlan, InvestigationPlanTask


class EvidenceConsensusService:
    """
    Synthesizes multi-agent findings without majority voting or arbitrary Trust Scores.
    Preserves uncertainty, task failures, and unresolved disagreements.
    """

    def build_consensus(self, db: Session, organization_id: str, investigation_id: str) -> dict[str, Any]:
        findings = (
            db.query(AgentFinding)
            .filter(
                AgentFinding.investigation_id == investigation_id,
                AgentFinding.organization_id == organization_id,
            )
            .all()
        )
        disagreements = (
            db.query(AgentDisagreement)
            .filter(
                AgentDisagreement.investigation_id == investigation_id,
                AgentDisagreement.organization_id == organization_id,
            )
            .all()
        )
        latest_plan = (
            db.query(InvestigationPlan)
            .filter(
                InvestigationPlan.investigation_id == investigation_id,
                InvestigationPlan.organization_id == organization_id,
            )
            .order_by(InvestigationPlan.created_at.desc())
            .first()
        )
        failed_tasks: list[dict[str, str]] = []
        completed_tasks_count = 0
        total_tasks_count = 0
        if latest_plan:
            tasks = (
                db.query(InvestigationPlanTask)
                .filter(InvestigationPlanTask.plan_id == latest_plan.id)
                .all()
            )
            total_tasks_count = len(tasks)
            completed_tasks_count = sum(1 for t in tasks if t.status == "completed")
            failed_tasks = [
                {
                    "task_id": t.id,
                    "agent_id": t.agent_id,
                    "task_name": t.task_name,
                    "error_message": t.error_message or "Task failed",
                }
                for t in tasks
                if t.status == "failed"
            ]

        counts = {
            "Verified by evidence": 0,
            "Partially supported": 0,
            "Contradicted by evidence": 0,
            "Insufficient evidence": 0,
            "Pending verification": 0,
        }
        for f in findings:
            counts[f.verification_status] = counts.get(f.verification_status, 0) + 1

        unresolved_disagreements = [d for d in disagreements if d.status == "Unresolved"]
        if failed_tasks and completed_tasks_count == 0:
            consolidated_assessment = "Execution failed"
        elif counts["Contradicted by evidence"] >= 2 or len(unresolved_disagreements) >= 2:
            consolidated_assessment = "Significant concerns"
        elif (
            counts["Contradicted by evidence"] >= 1
            or len(unresolved_disagreements) >= 1
            or counts["Insufficient evidence"] >= 1
            or failed_tasks
        ):
            consolidated_assessment = "Review required"
        else:
            consolidated_assessment = "Evidence-supported"

        failure_note = (
            f" Warning: {len(failed_tasks)} agent task(s) failed ({', '.join(ft['agent_id'] for ft in failed_tasks)})."
            if failed_tasks
            else ""
        )
        return {
            "investigation_id": investigation_id,
            "consolidated_assessment": consolidated_assessment,
            "total_agent_findings": len(findings),
            "verification_breakdown": counts,
            "unresolved_disagreements_count": len(unresolved_disagreements),
            "total_disagreements_count": len(disagreements),
            "total_tasks_count": total_tasks_count,
            "completed_tasks_count": completed_tasks_count,
            "failed_tasks_count": len(failed_tasks),
            "failed_tasks": failed_tasks,
            "reasoning_summary": (
                f"Consolidated {len(findings)} agent finding(s) across {completed_tasks_count}/{total_tasks_count or 1} completed task(s): "
                f"{counts['Verified by evidence']} verified by evidence, "
                f"{counts['Partially supported']} partially supported, {counts['Contradicted by evidence']} contradicted, "
                f"and {counts['Insufficient evidence'] + counts['Pending verification']} pending/insufficient.{failure_note}"
            ),
            "limitations": (
                "Agent consensus is evidence-relative, not majority voting. "
                "Unresolved disagreements, failed tasks, and pending findings require explicit human review."
            ),
        }


consensus_engine = EvidenceConsensusService()
