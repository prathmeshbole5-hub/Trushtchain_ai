from typing import Any
from sqlalchemy.orm import Session
from app.models.orchestrator import AgentDisagreement, AgentFinding


class EvidenceConsensusService:
    """
    Synthesizes multi-agent findings without majority voting or arbitrary Trust Scores.
    Preserves uncertainty and unresolved disagreements.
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
        return {
            "investigation_id": investigation_id,
            "total_agent_findings": len(findings),
            "verification_breakdown": counts,
            "unresolved_disagreements_count": len(unresolved_disagreements),
            "total_disagreements_count": len(disagreements),
            "reasoning_summary": (
                f"Consolidated {len(findings)} agent finding(s): {counts['Verified by evidence']} verified by evidence, "
                f"{counts['Partially supported']} partially supported, {counts['Contradicted by evidence']} contradicted, "
                f"and {counts['Insufficient evidence'] + counts['Pending verification']} pending/insufficient."
            ),
            "limitations": (
                "Agent consensus is evidence-relative, not majority voting. "
                "Unresolved disagreements and pending findings require explicit human review."
            ),
        }


consensus_engine = EvidenceConsensusService()
