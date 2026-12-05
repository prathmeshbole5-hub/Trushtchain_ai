from typing import Any
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.models.audit import (
    Audit,
    AuditFeedback,
    AuditIssue,
    Claim,
    Evidence,
    MissingInformation,
    Source,
)
from app.models.investigation import Investigation, InvestigationDocument, InvestigationFinding
from app.models.maturity import InvestigationCostRecord
from app.models.orchestrator import AgentFinding, AgentVerification


class QualitySummaryService:
    """
    Phase 9 Explainable Investigation Quality Summary & Finding Provenance Service:
    - Exposes transparent counts and explanations without an arbitrary overall Trust Score
    - Distinguishes AI-generated, evidence-supported, independently verified, human-confirmed,
      unresolved, and rejected findings
    """

    METRIC_EXPLANATIONS = {
        "documents_processed": "Total uploaded documents parsed and indexed within this scope.",
        "claims_extracted": "Auditable factual, numerical, date, or compliance assertions extracted from text.",
        "claims_verified": "Claims backed by supporting retrieved evidence and NLI/deterministic checks.",
        "claims_insufficient_evidence": "Claims lacking sufficient supporting evidence in the analyzed corpus.",
        "contradictions_detected": "Internal or cross-document numerical, date, or polarity conflicts.",
        "missing_information_detected": "Required methodology, calculation, assumption, or citation gaps not located.",
        "unsupported_assertions": "Claims flagged as unverified or lacking supporting internal/external citations.",
        "human_review_required": "Items awaiting explicit human reviewer verification or sign-off.",
        "unresolved_findings": "Findings or agent disagreements still Open, Under review, or Escalated.",
        "processing_duration_seconds": "Measured wall-clock execution duration for pipeline processing.",
        "estimated_cost_usd": "Estimated model inference cost from persisted usage records (0 if heuristic).",
    }

    def summarize_audit(
        self,
        db: Session,
        audit: Audit,
        claims: list[Claim] | None = None,
        issues: list[AuditIssue] | None = None,
        missing: list[MissingInformation] | None = None,
        sources: list[Source] | None = None,
        feedback: list[AuditFeedback] | None = None,
        evidence_count: int | None = None,
    ) -> dict[str, Any]:
        claims = claims if claims is not None else db.query(Claim).filter(Claim.audit_id == audit.id).all()
        if evidence_count is None:
            evidence_count = int(db.query(func.count(Evidence.id)).filter(Evidence.audit_id == audit.id).scalar() or 0)
        issues = issues if issues is not None else db.query(AuditIssue).filter(AuditIssue.audit_id == audit.id).all()
        missing = missing if missing is not None else db.query(MissingInformation).filter(MissingInformation.audit_id == audit.id).all()
        sources = sources if sources is not None else db.query(Source).filter(Source.audit_id == audit.id).all()
        feedback = feedback if feedback is not None else db.query(AuditFeedback).filter(AuditFeedback.audit_id == audit.id).all()

        verified_claims = sum(1 for c in claims if c.status == "Supported by available evidence")
        insufficient_claims = sum(
            1 for c in claims if c.status in ("Unverified", "Insufficient evidence", "Needs review")
        )
        unsupported_assertions = sum(1 for c in claims if c.status == "Unverified")
        human_confirmed = sum(1 for f in feedback if f.feedback_category == "Finding confirmed")
        rejected = sum(1 for f in feedback if f.feedback_category in ("False positive", "Finding not confirmed"))
        independently_verified = sum(1 for s in sources if s.verification_status == "Verified")

        duration = (
            round((audit.completed_at - audit.started_at).total_seconds(), 2)
            if audit.started_at and audit.completed_at
            else None
        )

        return {
            "scope_type": "audit",
            "scope_id": audit.id,
            "documents_processed": 1,
            "claims_extracted": len(claims),
            "claims_verified": verified_claims,
            "claims_insufficient_evidence": insufficient_claims,
            "contradictions_detected": len(issues),
            "missing_information_detected": len(missing),
            "unsupported_assertions": unsupported_assertions,
            "human_review_required": sum(1 for i in issues if i.review_status == "Needs Review") + insufficient_claims,
            "unresolved_findings": sum(1 for i in issues if i.review_status in ("Needs Review", "Open")),
            "processing_duration_seconds": duration,
            "estimated_cost_usd": 0.0,
            "finding_provenance": {
                "ai_generated": len(claims) + len(issues),
                "evidence_supported": verified_claims,
                "independently_verified": independently_verified,
                "human_confirmed": human_confirmed,
                "unresolved": sum(1 for i in issues if i.review_status in ("Needs Review", "Open")),
                "rejected": rejected,
            },
            "evidence_items_count": evidence_count,
            "metric_explanations": self.METRIC_EXPLANATIONS,
            "limitations_note": (
                "No arbitrary composite trust score is computed. Metrics reflect evidence available inside "
                "the analyzed document unless external sources are explicitly verified."
            ),
        }

    def summarize_investigation(
        self,
        db: Session,
        inv: Investigation,
        links: list[InvestigationDocument] | None = None,
        audits: list[Audit] | None = None,
        claims: list[Claim] | None = None,
        inv_findings: list[InvestigationFinding] | None = None,
        ag_findings: list[AgentFinding] | None = None,
    ) -> dict[str, Any]:
        if links is None:
            links = (
                db.query(InvestigationDocument)
                .filter(InvestigationDocument.investigation_id == inv.id)
                .all()
            )
        audit_ids = [l.audit_id for l in links]
        if audits is None:
            audits = db.query(Audit).filter(Audit.id.in_(audit_ids)).all() if audit_ids else []
        if claims is None:
            claims = db.query(Claim).filter(Claim.audit_id.in_(audit_ids)).all() if audit_ids else []
        issues = db.query(AuditIssue).filter(AuditIssue.audit_id.in_(audit_ids)).all() if audit_ids else []
        missing = db.query(MissingInformation).filter(MissingInformation.audit_id.in_(audit_ids)).all() if audit_ids else []
        sources = db.query(Source).filter(Source.audit_id.in_(audit_ids)).all() if audit_ids else []
        if inv_findings is None:
            inv_findings = db.query(InvestigationFinding).filter(InvestigationFinding.investigation_id == inv.id).all()
        if ag_findings is None:
            ag_findings = db.query(AgentFinding).filter(AgentFinding.investigation_id == inv.id).all()
        ag_verifications = db.query(AgentVerification).filter(AgentVerification.investigation_id == inv.id).all()
        cost_records = (
            db.query(InvestigationCostRecord)
            .filter(InvestigationCostRecord.investigation_id == inv.id)
            .all()
        )

        verified_claims = sum(1 for c in claims if c.status == "Supported by available evidence")
        insufficient_claims = sum(
            1 for c in claims if c.status in ("Unverified", "Insufficient evidence", "Needs review")
        )
        unsupported_assertions = sum(1 for c in claims if c.status == "Unverified") + sum(
            1 for f in ag_findings if f.verification_status == "Insufficient evidence"
        )
        contradictions = sum(1 for f in inv_findings if f.finding_type == "cross_doc_contradiction") + len(issues)
        missing_count = sum(1 for f in inv_findings if f.finding_type == "cross_doc_missing_info") + len(missing)
        unresolved = sum(
            1 for f in inv_findings if f.review_status in ("Open", "Under review", "Escalated")
        ) + sum(1 for af in ag_findings if af.human_review_status == "Pending")
        human_confirmed = sum(1 for f in inv_findings if f.review_status == "Resolved") + sum(
            1 for af in ag_findings if af.human_review_status == "Accepted"
        )
        rejected = sum(1 for f in inv_findings if f.review_status == "Rejected") + sum(
            1 for af in ag_findings if af.human_review_status == "Rejected"
        )
        independently_verified = sum(
            1 for v in ag_verifications if v.outcome == "Verified by evidence"
        ) + sum(1 for s in sources if s.verification_status == "Verified")

        duration = (
            round((inv.completed_at - inv.started_at).total_seconds(), 2)
            if inv.started_at and inv.completed_at
            else None
        )
        total_cost = round(sum(c.estimated_cost_usd for c in cost_records), 6)

        return {
            "scope_type": "investigation",
            "scope_id": inv.id,
            "documents_processed": len(audits),
            "claims_extracted": len(claims),
            "claims_verified": verified_claims,
            "claims_insufficient_evidence": insufficient_claims,
            "contradictions_detected": contradictions,
            "missing_information_detected": missing_count,
            "unsupported_assertions": unsupported_assertions,
            "human_review_required": unresolved,
            "unresolved_findings": unresolved,
            "processing_duration_seconds": duration,
            "estimated_cost_usd": total_cost,
            "finding_provenance": {
                "ai_generated": len(inv_findings) + len(ag_findings),
                "evidence_supported": verified_claims + sum(1 for af in ag_findings if af.verification_status == "Verified by evidence"),
                "independently_verified": independently_verified,
                "human_confirmed": human_confirmed,
                "unresolved": unresolved,
                "rejected": rejected,
            },
            "metric_explanations": self.METRIC_EXPLANATIONS,
            "limitations_note": (
                "Multi-agent agreement alone never promotes an unverified finding to verified. "
                "Human review and independent evidence verification remain distinct statuses."
            ),
        }


quality_summary_service = QualitySummaryService()
