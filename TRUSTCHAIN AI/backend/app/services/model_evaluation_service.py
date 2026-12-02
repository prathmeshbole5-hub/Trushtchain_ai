import uuid
from typing import Any
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.llm_provider import llm_provider
from app.models.audit import AuditFeedback, Evidence, ModelEvaluation
from app.schemas.audit import CalibrationOverviewOut, ModelEvaluationOut, ModelRegistryOut
from app.services.nli_verification_service import nli_verification_service
from app.services.ocr_service import ocr_service
from app.services.semantic_retrieval_service import semantic_retrieval_service


class ModelEvaluationService:
    """
    Tracks active model configurations, runs verified-feedback evaluations
    including Brier score & Expected Calibration Error (ECE), and compares
    model versions/configurations.
    """

    def get_registry(self) -> ModelRegistryOut:
        provider, llm_model = llm_provider.resolve_active_provider()
        return ModelRegistryOut(
            active_llm_provider=provider,
            active_llm_model=llm_model,
            model_version=settings.MODEL_VERSION,
            prompt_version=settings.PROMPT_VERSION,
            embedding_model=settings.EMBEDDING_MODEL,
            embedding_backend=semantic_retrieval_service.backend_name,
            nli_model=settings.NLI_MODEL,
            nli_backend=nli_verification_service.backend_name,
            ocr_backend=ocr_service.detect_backend(),
            retrieval_config={
                "top_k": settings.RETRIEVAL_TOP_K,
                "tfidf_weight": settings.TFIDF_WEIGHT,
                "semantic_weight": settings.SEMANTIC_WEIGHT,
            },
        )

    def compute_calibration(self, db: Session) -> CalibrationOverviewOut:
        verified = (
            db.query(AuditFeedback)
            .filter(AuditFeedback.verification_status == "Verified")
            .all()
        )
        if not verified:
            return CalibrationOverviewOut(
                sample_size=0,
                brier_score=None,
                expected_calibration_error=None,
                reliability_bins=[],
                confusion_matrix={"tp": 0, "fp": 0, "fn": 0},
                note="No verified feedback labels available yet. Calibration metrics require verified reviewer outcomes.",
            )

        tp = sum(1 for f in verified if f.feedback_category == "Finding confirmed")
        fn = sum(1 for f in verified if f.feedback_category == "Missed issue")
        fp = len(verified) - tp - fn

        # Pair each verified feedback item with an observed model confidence (from NLI/similarity when available)
        pairs: list[tuple[float, int]] = []
        for fb in verified:
            if fb.feedback_category == "Missed issue":
                continue
            y = 1 if fb.feedback_category == "Finding confirmed" else 0
            conf = 0.75  # default prior for heuristic findings without explicit probability
            if fb.finding_type == "evidence":
                ev = db.query(Evidence).filter(Evidence.id == fb.finding_id).first()
                if ev:
                    conf = max(
                        ev.nli_entailment_score or 0.0,
                        ev.nli_contradiction_score or 0.0,
                        ev.hybrid_score or ev.similarity_score or 0.5,
                    )
            elif fb.finding_type == "claim":
                evs = db.query(Evidence).filter(Evidence.claim_id == fb.finding_id).all()
                if evs:
                    conf = max((e.hybrid_score or e.similarity_score or 0.5) for e in evs)
            conf = min(0.99, max(0.01, float(conf)))
            pairs.append((conf, y))

        if not pairs:
            return CalibrationOverviewOut(
                sample_size=len(verified),
                brier_score=None,
                expected_calibration_error=None,
                reliability_bins=[],
                confusion_matrix={"tp": tp, "fp": fp, "fn": fn},
                note="Only 'Missed issue' labels present; Brier score requires positive/negative finding predictions.",
            )

        brier = round(sum((p - y) ** 2 for p, y in pairs) / len(pairs), 4)

        # 5-bin Expected Calibration Error (ECE)
        bins_def = [(0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.01)]
        reliability_bins: list[dict[str, Any]] = []
        ece = 0.0
        for lo, hi in bins_def:
            in_bin = [(p, y) for p, y in pairs if lo <= p < hi]
            if not in_bin:
                continue
            avg_conf = sum(p for p, _ in in_bin) / len(in_bin)
            avg_acc = sum(y for _, y in in_bin) / len(in_bin)
            ece += (len(in_bin) / len(pairs)) * abs(avg_acc - avg_conf)
            reliability_bins.append(
                {
                    "bin": f"{int(lo * 100)}-{int(min(hi, 1.0) * 100)}%",
                    "avg_confidence": round(avg_conf * 100, 1),
                    "observed_accuracy": round(avg_acc * 100, 1),
                    "count": len(in_bin),
                }
            )

        return CalibrationOverviewOut(
            sample_size=len(pairs),
            brier_score=brier,
            expected_calibration_error=round(ece, 4),
            reliability_bins=reliability_bins,
            confusion_matrix={"tp": tp, "fp": fp, "fn": fn},
            note=f"Calibration computed across {len(pairs)} verified finding predictions (Brier: {brier}, ECE: {ece:.4f}).",
        )

    def run_and_store_evaluation(self, db: Session) -> ModelEvaluationOut:
        reg = self.get_registry()
        cal = self.compute_calibration(db)
        tp = cal.confusion_matrix.get("tp", 0)
        fp = cal.confusion_matrix.get("fp", 0)
        fn = cal.confusion_matrix.get("fn", 0)

        precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else None
        recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else None
        f1 = (
            round(2 * precision * recall / (precision + recall), 4)
            if (precision is not None and recall is not None and (precision + recall) > 0)
            else None
        )

        ev = ModelEvaluation(
            id=str(uuid.uuid4()),
            model_version=reg.model_version,
            model_provider=reg.active_llm_provider,
            embedding_model=reg.embedding_model,
            nli_model=reg.nli_model,
            retrieval_config=reg.retrieval_config,
            sample_size=cal.sample_size,
            precision=precision,
            recall=recall,
            f1_score=f1,
            brier_score=cal.brier_score,
            expected_calibration_error=cal.expected_calibration_error,
            metrics_payload={
                "confusion_matrix": cal.confusion_matrix,
                "embedding_backend": reg.embedding_backend,
                "nli_backend": reg.nli_backend,
            },
        )
        db.add(ev)
        db.commit()
        db.refresh(ev)
        return ModelEvaluationOut.model_validate(ev)

    def list_evaluations(self, db: Session) -> list[ModelEvaluationOut]:
        rows = db.query(ModelEvaluation).order_by(ModelEvaluation.created_at.desc()).limit(25).all()
        return [ModelEvaluationOut.model_validate(r) for r in rows]

    def compare_evaluations(self, db: Session) -> dict[str, Any]:
        evals = self.list_evaluations(db)
        if len(evals) < 2:
            return {
                "comparable": False,
                "note": "At least 2 stored evaluation runs are required to compare model versions or retrieval configurations.",
                "evaluations": [e.model_dump(mode="json") for e in evals],
            }
        latest, previous = evals[0], evals[1]
        return {
            "comparable": True,
            "latest": latest.model_dump(mode="json"),
            "previous": previous.model_dump(mode="json"),
            "deltas": {
                "precision_delta": round((latest.precision or 0) - (previous.precision or 0), 4)
                if latest.precision is not None and previous.precision is not None
                else None,
                "recall_delta": round((latest.recall or 0) - (previous.recall or 0), 4)
                if latest.recall is not None and previous.recall is not None
                else None,
                "f1_delta": round((latest.f1_score or 0) - (previous.f1_score or 0), 4)
                if latest.f1_score is not None and previous.f1_score is not None
                else None,
                "brier_delta": round((latest.brier_score or 0) - (previous.brier_score or 0), 4)
                if latest.brier_score is not None and previous.brier_score is not None
                else None,
            },
            "note": f"Comparing v{latest.model_version} (n={latest.sample_size}) against v{previous.model_version} (n={previous.sample_size}).",
        }


model_evaluation_service = ModelEvaluationService()
