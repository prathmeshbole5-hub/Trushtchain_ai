import uuid
from collections import defaultdict
from sqlalchemy.orm import Session
from app.models.audit import AuditFeedback, ModelEvaluation
from app.schemas.audit import FeedbackAnalyticsOut, FeedbackCreateIn, FeedbackOut
from app.services.decision_trace_service import decision_trace_service


ERROR_DOMAIN_BY_CATEGORY = {
    "Finding confirmed": None,
    "Finding not confirmed": "Evidence classification errors",
    "False positive": "Contradiction detection errors",
    "Missed issue": "Missing information errors",
    "Incorrect claim extraction": "Claim extraction errors",
    "Incorrect evidence match": "Retrieval errors",
    "Incorrect classification": "Evidence classification errors",
    "Incorrect assessment": "Assessment errors",
}

ALL_ERROR_DOMAINS = [
    "Document extraction errors",
    "Claim extraction errors",
    "Retrieval errors",
    "Evidence classification errors",
    "Contradiction detection errors",
    "Missing information errors",
    "Assessment errors",
]


class FeedbackService:
    """
    Manages human-in-the-loop feedback submissions and computes rigorous,
    sample-size-aware self-audit performance metrics from verified labels.
    """

    def submit_feedback(self, db: Session, audit_id: str, payload: FeedbackCreateIn) -> FeedbackOut:
        error_domain = ERROR_DOMAIN_BY_CATEGORY.get(payload.feedback_category)
        if payload.feedback_category == "False positive":
            if payload.finding_type == "claim":
                error_domain = "Claim extraction errors"
            elif payload.finding_type == "evidence":
                error_domain = "Retrieval errors"
            elif payload.finding_type == "missing_info":
                error_domain = "Missing information errors"

        fb = AuditFeedback(
            id=str(uuid.uuid4()),
            audit_id=audit_id,
            finding_id=payload.finding_id,
            finding_code=payload.finding_code,
            finding_type=payload.finding_type,
            feedback_category=payload.feedback_category,
            reviewer_comment=payload.reviewer_comment,
            reviewer_identifier=payload.reviewer_identifier or "Lead Reviewer",
            verification_status=payload.verification_status or "Verified",
            error_domain=error_domain,
        )
        db.add(fb)
        db.commit()
        db.refresh(fb)

        # Record in immutable audit trail
        decision_trace_service.record_event(
            db,
            audit_id=audit_id,
            event_type="reviewer_feedback_submitted",
            actor=fb.reviewer_identifier,
            message=f"Reviewer submitted '{fb.feedback_category}' on {fb.finding_type} {fb.finding_code or fb.finding_id}",
            details={
                "feedback_id": fb.id,
                "finding_type": fb.finding_type,
                "feedback_category": fb.feedback_category,
                "verification_status": fb.verification_status,
            },
        )
        return FeedbackOut.model_validate(fb)

    def list_audit_feedback(self, db: Session, audit_id: str) -> list[FeedbackOut]:
        rows = (
            db.query(AuditFeedback)
            .filter(AuditFeedback.audit_id == audit_id)
            .order_by(AuditFeedback.created_at.desc())
            .all()
        )
        return [FeedbackOut.model_validate(r) for r in rows]

    def get_analytics(self, db: Session, organization_id: str | None = None) -> FeedbackAnalyticsOut:
        from app.models.audit import Audit

        q = db.query(AuditFeedback)
        if organization_id:
            org_audit_ids = [
                row[0] for row in db.query(Audit.id).filter(Audit.organization_id == organization_id).all()
            ]
            if not org_audit_ids:
                all_fb = []
            else:
                all_fb = q.filter(AuditFeedback.audit_id.in_(org_audit_ids)).order_by(AuditFeedback.created_at.asc()).all()
        else:
            all_fb = q.order_by(AuditFeedback.created_at.asc()).all()
        verified_fb = [f for f in all_fb if f.verification_status == "Verified"]

        confirmed = sum(1 for f in verified_fb if f.feedback_category == "Finding confirmed")
        unconfirmed = sum(1 for f in verified_fb if f.feedback_category == "Finding not confirmed")
        false_positives = sum(
            1
            for f in verified_fb
            if f.feedback_category
            in (
                "False positive",
                "Incorrect claim extraction",
                "Incorrect evidence match",
                "Incorrect classification",
                "Incorrect assessment",
                "Finding not confirmed",
            )
        )
        missed_issues = sum(1 for f in verified_fb if f.feedback_category == "Missed issue")
        audits_with_feedback = len({f.audit_id for f in all_fb})

        # Confusion matrix counts from verified labels:
        # TP = Finding confirmed
        # FP = False positive / incorrect finding categories / not confirmed
        # FN = Missed issue
        tp = confirmed
        fp = false_positives
        fn = missed_issues
        sample_size = len(verified_fb)

        precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else None
        recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else None
        f1_score = (
            round(2 * precision * recall / (precision + recall), 4)
            if (precision is not None and recall is not None and (precision + recall) > 0)
            else None
        )
        fpr = round(fp / (fp + tp), 4) if (fp + tp) > 0 else None
        fnr = round(fn / (fn + tp), 4) if (fn + tp) > 0 else None

        # Domain-specific accuracies when verified samples exist
        claim_fb = [f for f in verified_fb if f.finding_type == "claim"]
        claim_acc = (
            round(sum(1 for f in claim_fb if f.feedback_category == "Finding confirmed") / len(claim_fb), 4)
            if claim_fb
            else None
        )
        ev_fb = [f for f in verified_fb if f.finding_type == "evidence"]
        ev_acc = (
            round(sum(1 for f in ev_fb if f.feedback_category == "Finding confirmed") / len(ev_fb), 4)
            if ev_fb
            else None
        )

        metrics_available = sample_size >= 1 and (tp + fp + fn) > 0
        if sample_size == 0:
            metrics_note = "No verified reviewer feedback submitted yet. Submit verified feedback on audit findings to compute precision, recall, and error breakdowns."
        elif sample_size < 5:
            metrics_note = f"Preliminary metrics computed from {sample_size} verified feedback record(s). Collect at least 10+ verified labels for statistically reliable evaluation."
        else:
            metrics_note = f"Metrics computed from {sample_size} verified human feedback record(s) across {audits_with_feedback} audit(s)."

        # Feedback distribution
        dist_counts: dict[str, int] = defaultdict(int)
        for f in all_fb:
            dist_counts[f.feedback_category] += 1
        feedback_distribution = [{"name": k, "value": v} for k, v in dist_counts.items()]

        # Error categories
        err_counts: dict[str, int] = {d: 0 for d in ALL_ERROR_DOMAINS}
        for f in verified_fb:
            if f.error_domain and f.error_domain in err_counts:
                err_counts[f.error_domain] += 1
        error_categories = [{"name": k, "count": v} for k, v in err_counts.items()]

        # Performance over time (grouped by date)
        by_day: dict[str, dict[str, int]] = defaultdict(lambda: {"confirmed": 0, "issues": 0})
        for f in verified_fb:
            day = f.created_at.strftime("%Y-%m-%d")
            if f.feedback_category == "Finding confirmed":
                by_day[day]["confirmed"] += 1
            else:
                by_day[day]["issues"] += 1
        performance_over_time = []
        for day in sorted(by_day.keys()):
            c = by_day[day]["confirmed"]
            iss = by_day[day]["issues"]
            tot = c + iss
            performance_over_time.append(
                {
                    "date": day,
                    "confirmed": c,
                    "errors": iss,
                    "confirmation_rate": round((c / tot) * 100, 1) if tot else 0,
                }
            )

        # Persist a snapshot if metrics are available and sample size changed
        if metrics_available:
            latest = db.query(ModelEvaluation).order_by(ModelEvaluation.created_at.desc()).first()
            if not latest or latest.sample_size != sample_size:
                db.add(
                    ModelEvaluation(
                        id=str(uuid.uuid4()),
                        model_version="1.0",
                        sample_size=sample_size,
                        precision=precision,
                        recall=recall,
                        f1_score=f1_score,
                        metrics_payload={"fpr": fpr, "fnr": fnr},
                    )
                )
                db.commit()

        return FeedbackAnalyticsOut(
            total_findings_reviewed=len(all_fb),
            verified_sample_size=sample_size,
            confirmed_findings=confirmed,
            unconfirmed_findings=unconfirmed,
            false_positives=false_positives,
            missed_issues=missed_issues,
            audits_with_feedback=audits_with_feedback,
            metrics_available=metrics_available,
            metrics_note=metrics_note,
            precision=precision,
            recall=recall,
            f1_score=f1_score,
            false_positive_rate=fpr,
            false_negative_rate=fnr,
            claim_extraction_accuracy=claim_acc,
            evidence_classification_accuracy=ev_acc,
            feedback_distribution=feedback_distribution,
            error_categories=error_categories,
            performance_over_time=performance_over_time,
            recent_feedback=[FeedbackOut.model_validate(r) for r in list(reversed(all_fb[-15:]))],
        )


feedback_service = FeedbackService()
