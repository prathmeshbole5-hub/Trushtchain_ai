import uuid
from collections import Counter
from typing import Any
from sqlalchemy.orm import Session
from app.models.audit import Audit
from app.models.investigation import Investigation, InvestigationFinding
from app.models.maturity import ExecutiveReport, ScheduledReport
from app.models.orchestrator import AgentDisagreement, AgentFinding


class ExecutiveService:
    """
    Organization-scoped Executive Intelligence & Decision Reporting.
    Computes overview, risk trends (distinguishing frequency from severity),
    and generates persisted executive reports.
    """

    def get_overview(self, db: Session, organization_id: str) -> dict[str, Any]:
        invs = db.query(Investigation).filter(Investigation.organization_id == organization_id).all()
        inv_ids = [i.id for i in invs]
        audits = db.query(Audit).filter(Audit.organization_id == organization_id).all()
        findings = (
            db.query(InvestigationFinding).filter(InvestigationFinding.investigation_id.in_(inv_ids)).all()
            if inv_ids
            else []
        )
        ag_findings = db.query(AgentFinding).filter(AgentFinding.organization_id == organization_id).all()
        disagreements = db.query(AgentDisagreement).filter(AgentDisagreement.organization_id == organization_id).all()

        return {
            "organization_id": organization_id,
            "total_investigations": len(invs),
            "total_audits": len(audits),
            "completed_investigations": sum(1 for i in invs if i.processing_status == "completed"),
            "pending_reviews": sum(1 for i in invs if i.approval_status in ("Pending review", "In review")),
            "approved_investigations": sum(1 for i in invs if i.approval_status in ("Approved", "Approval with conditions")),
            "rejected_investigations": sum(1 for i in invs if i.approval_status == "Rejected"),
            "unresolved_findings": sum(1 for f in findings if f.review_status in ("Open", "Under review", "Escalated")),
            "high_priority_findings": sum(1 for f in findings if f.risk_category in ("Critical", "High")),
            "agent_findings_total": len(ag_findings),
            "unresolved_disagreements": sum(1 for d in disagreements if d.status == "Unresolved"),
        }

    def get_risk_trends(self, db: Session, organization_id: str) -> dict[str, Any]:
        inv_ids = [
            row[0]
            for row in db.query(Investigation.id)
            .filter(Investigation.organization_id == organization_id)
            .all()
        ]
        findings = (
            db.query(InvestigationFinding).filter(InvestigationFinding.investigation_id.in_(inv_ids)).all()
            if inv_ids
            else []
        )
        type_counts = Counter(f.finding_type for f in findings)
        sev_counts = Counter(f.risk_category for f in findings)
        return {
            "recurring_categories": [{"category": k, "frequency": v} for k, v in type_counts.most_common()],
            "severity_distribution": [{"severity": k, "count": v} for k, v in sev_counts.items()],
            "note": "Frequency counts recurring categories separately from risk severity.",
        }

    def generate_report(
        self,
        db: Session,
        organization_id: str,
        title: str,
        date_range_label: str,
        actor_email: str,
    ) -> ExecutiveReport:
        overview = self.get_overview(db, organization_id)
        trends = self.get_risk_trends(db, organization_id)
        payload = {
            "overview": overview,
            "risk_trends": trends,
            "limitations": "Reflects persisted organization data only; does not imply external truth verification.",
        }
        rep = ExecutiveReport(
            id=f"EXR-{uuid.uuid4().hex[:8].upper()}",
            organization_id=organization_id,
            title=title,
            date_range_label=date_range_label,
            report_json=payload,
            generated_by=actor_email,
        )
        db.add(rep)
        db.commit()
        db.refresh(rep)
        return rep

    def create_schedule(
        self,
        db: Session,
        organization_id: str,
        frequency: str,
        channel: str,
        actor_email: str,
    ) -> ScheduledReport:
        sched = ScheduledReport(
            id=f"SCH-{uuid.uuid4().hex[:8].upper()}",
            organization_id=organization_id,
            frequency=frequency,
            channel=channel,
            is_active=True,
            created_by=actor_email,
        )
        db.add(sched)
        db.commit()
        db.refresh(sched)
        return sched


executive_service = ExecutiveService()
