import uuid
from typing import Any
from sqlalchemy.orm import Session
from app.models.investigation import ApprovalRecord, Investigation, InvestigationFinding
from app.schemas.investigation import FindingReviewIn, InvestigationApprovalIn, RiskOverrideIn
from app.services.integrity_service import integrity_service
from app.services.investigation_event_service import investigation_event_service


RISK_FORMULA_DOC = (
    "Risk Score = 0.30*Impact + 0.25*Severity + 0.20*EvidenceWeakness + "
    "0.15*Uncertainty + 0.10*DecisionRelevance (0-100 scale). "
    "This score prioritizes reviewer attention and does NOT represent the probability a claim is false."
)


class RiskReviewService:
    """
    Computes transparent, multi-factor risk scores for findings and manages
    human review, priority overrides, and investigation approvals with immutable AuditEvents.
    """

    @staticmethod
    def score_finding(
        finding_type: str,
        is_financial_or_compliance: bool = False,
        evidence_weakness: float = 50.0,
        uncertainty: float = 50.0,
    ) -> tuple[float, str, str]:
        if finding_type == "cross_doc_contradiction":
            impact = 90.0 if is_financial_or_compliance else 78.0
            severity = 88.0
            decision_rel = 85.0
        elif finding_type == "unsupported_claim":
            impact = 74.0 if is_financial_or_compliance else 62.0
            severity = 68.0
            decision_rel = 72.0
        elif finding_type == "cross_doc_missing_info":
            impact = 72.0 if is_financial_or_compliance else 60.0
            severity = 65.0
            decision_rel = 75.0
        elif finding_type == "reference_inconsistency":
            impact = 58.0
            severity = 55.0
            decision_rel = 60.0
        elif finding_type == "cross_doc_neutral":
            impact = 40.0
            severity = 35.0
            decision_rel = 50.0
        else:
            impact = 45.0
            severity = 40.0
            decision_rel = 55.0

        score = round(
            0.30 * impact
            + 0.25 * severity
            + 0.20 * evidence_weakness
            + 0.15 * uncertainty
            + 0.10 * decision_rel,
            1,
        )
        category = (
            "Critical"
            if score >= 80
            else "High"
            if score >= 60
            else "Medium"
            if score >= 40
            else "Low"
            if score >= 20
            else "Informational"
        )
        rationale = (
            f"Score {score}/100 ({category}): Impact={impact:.0f}, Severity={severity:.0f}, "
            f"EvidenceWeakness={evidence_weakness:.0f}, Uncertainty={uncertainty:.0f}, DecisionRelevance={decision_rel:.0f}."
        )
        return score, category, rationale

    def get_risk_summary(self, db: Session, investigation_id: str) -> dict[str, Any]:
        findings = (
            db.query(InvestigationFinding)
            .filter(InvestigationFinding.investigation_id == investigation_id)
            .order_by(InvestigationFinding.risk_score.desc())
            .all()
        )
        counts = {"Critical": 0, "High": 0, "Medium": 0, "Low": 0, "Informational": 0}
        for f in findings:
            counts[f.risk_category] = counts.get(f.risk_category, 0) + 1

        return {
            "investigation_id": investigation_id,
            "formula": RISK_FORMULA_DOC,
            "distribution": [{"category": k, "count": v} for k, v in counts.items()],
            "counts": counts,
            "prioritized_findings": [
                {
                    "id": f.id,
                    "finding_code": f.finding_code,
                    "finding_type": f.finding_type,
                    "title": f.title,
                    "description": f.description,
                    "risk_score": f.risk_score,
                    "risk_category": f.risk_category,
                    "risk_rationale": f.risk_rationale,
                    "risk_override_reason": f.risk_override_reason,
                    "review_status": f.review_status,
                    "assigned_reviewer": f.assigned_reviewer,
                    "related_documents": f.related_documents,
                    "related_claims": f.related_claims,
                }
                for f in findings
            ],
        }

    def override_risk(self, db: Session, finding: InvestigationFinding, payload: RiskOverrideIn) -> InvestigationFinding:
        prev_cat = finding.risk_category
        finding.risk_category = payload.risk_category
        finding.risk_override_reason = f"Overridden from {prev_cat} to {payload.risk_category} by {payload.reviewer_identifier}: {payload.reason}"
        try:
            with integrity_service.lock_scope_for_events(db, "investigation", finding.investigation_id):
                db.flush()
                investigation_event_service.record_event(
                    db,
                    investigation_id=finding.investigation_id,
                    event_type="risk_priority_overridden",
                    actor=payload.reviewer_identifier,
                    message=f"Risk priority on {finding.finding_code} changed from {prev_cat} to {payload.risk_category}",
                    details={"finding_id": finding.id, "previous": prev_cat, "new": payload.risk_category, "reason": payload.reason},
                    commit=False,
                )
                db.commit()
                db.refresh(finding)
                return finding
        except Exception:
            db.rollback()
            raise

    def review_finding(self, db: Session, finding: InvestigationFinding, payload: FindingReviewIn) -> InvestigationFinding:
        prev_status = finding.review_status
        finding.review_status = payload.review_status
        if payload.assigned_reviewer is not None:
            finding.assigned_reviewer = payload.assigned_reviewer
        if payload.due_date is not None:
            finding.due_date = payload.due_date
        if payload.resolution_note is not None:
            finding.resolution_note = payload.resolution_note
        try:
            with integrity_service.lock_scope_for_events(db, "investigation", finding.investigation_id):
                db.flush()
                investigation_event_service.record_event(
                    db,
                    investigation_id=finding.investigation_id,
                    event_type="finding_reviewed",
                    actor=payload.reviewer_identifier,
                    message=f"Finding {finding.finding_code} status changed from '{prev_status}' to '{payload.review_status}'",
                    details={
                        "finding_id": finding.id,
                        "previous_status": prev_status,
                        "new_status": payload.review_status,
                        "assigned_reviewer": finding.assigned_reviewer,
                        "comment": payload.resolution_note,
                    },
                    commit=False,
                )
                db.commit()
                db.refresh(finding)
                return finding
        except Exception:
            db.rollback()
            raise

    def record_approval(
        self,
        db: Session,
        investigation: Investigation,
        payload: InvestigationApprovalIn,
    ) -> ApprovalRecord:
        prev = investigation.approval_status
        investigation.approval_status = payload.approval_status
        rec = ApprovalRecord(
            id=str(uuid.uuid4()),
            investigation_id=investigation.id,
            previous_status=prev,
            new_status=payload.approval_status,
            reviewer=payload.reviewer,
            comment=payload.comment,
        )
        try:
            with integrity_service.lock_scope_for_events(db, "investigation", investigation.id):
                db.add(rec)
                db.flush()
                investigation_event_service.record_event(
                    db,
                    investigation_id=investigation.id,
                    event_type="investigation_approval_recorded",
                    actor=payload.reviewer,
                    message=f"Investigation approval updated from '{prev}' to '{payload.approval_status}'",
                    details={"previous_status": prev, "new_status": payload.approval_status, "comment": payload.comment},
                    commit=False,
                )
                db.commit()
                db.refresh(rec)
                return rec
        except Exception:
            db.rollback()
            raise


risk_review_service = RiskReviewService()
