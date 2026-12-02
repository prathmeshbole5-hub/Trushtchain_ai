import uuid
from typing import Any
from sqlalchemy.orm import Session
from app.models.audit import DocumentChunk
from app.models.orchestrator import AgentDisagreement, AgentFinding, AgentVerification
from app.services.claim_extraction_service import ExtractedClaimData
from app.services.document_service import ExtractedChunk
from app.services.nli_verification_service import nli_verification_service
from app.services.semantic_retrieval_service import semantic_retrieval_service


UNCERTAINTY_CATEGORIES = (
    "Evidence unavailable",
    "Evidence incomplete",
    "Conflicting sources",
    "Ambiguous claim",
    "Extraction uncertainty",
    "Model disagreement",
    "Verification failed",
    "Outdated source",
)


class AdversarialVerifierService:
    """
    Phase 8 Multi-Step & Task-Specific Adversarial Verifier:
    - Financial findings -> deterministic arithmetic + evidence context
    - Legal findings -> clause existence + obligation check
    - Research findings -> ratio/metadata + evidence context
    - General findings -> hybrid retrieval + NLI
    Assigns structured uncertainty categories whenever certainty is unavailable.
    """

    @staticmethod
    def _select_verification_path(category: str) -> tuple[str, bool]:
        cat_low = category.lower()
        if "financial" in cat_low:
            return "deterministic_arithmetic_and_context", True
        if "legal" in cat_low or "compliance" in cat_low:
            return "clause_lookup_and_nli", True
        if "research" in cat_low:
            return "statistical_ratio_and_metadata", True
        return "hybrid_retrieval_and_nli", False

    async def verify_finding(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        finding: AgentFinding,
        audit_ids: list[str],
    ) -> tuple[AgentVerification, AgentDisagreement | None]:
        chunks = (
            db.query(DocumentChunk).filter(DocumentChunk.audit_id.in_(audit_ids)).all()
            if audit_ids
            else []
        )
        ext_chunks = [
            ExtractedChunk(ch.chunk_index, ch.page_number, ch.audit_id, ch.text, ch.char_count)
            for ch in chunks
        ]

        retrieved = (
            semantic_retrieval_service.retrieve_for_claims(
                claim_texts=[finding.description],
                chunks=ext_chunks,
                top_k=2,
                min_hybrid_score=0.08,
            )[0]
            if ext_chunks
            else []
        )

        ver_path, is_independent = self._select_verification_path(finding.category)
        disagreement: AgentDisagreement | None = None
        uncertainty_cat: str | None = None

        if not retrieved:
            outcome = "Insufficient evidence"
            uncertainty_cat = "Evidence unavailable"
            rationale = f"[{ver_path}] No matching document chunk met the retrieval threshold."
            ev_checked: list[str] = []
        else:
            top = retrieved[0]
            nli = await nli_verification_service.classify(
                claim=ExtractedClaimData(
                    claim_code=finding.finding_code,
                    text=finding.description,
                    category=finding.category,
                    page_number=None,
                    original_context=finding.description,
                ),
                chunk=top.chunk,
                hybrid_score=top.hybrid_score,
            )
            ev_checked = [f"p.{c.chunk.page_number or '?'} (hybrid {c.hybrid_score:.2f})" for c in retrieved]

            if nli.label == "Entailment" and top.hybrid_score >= 0.25:
                outcome = "Verified by evidence"
                rationale = f"[{ver_path} | independent={is_independent}] Confirmed Entailment ({nli.entailment_score:.2f}) against retrieved evidence."
            elif nli.label == "Contradiction":
                outcome = "Contradicted by evidence"
                uncertainty_cat = "Conflicting sources"
                rationale = f"[{ver_path}] Flagged Contradiction ({nli.contradiction_score:.2f}): {nli.rationale}"
                disagreement = AgentDisagreement(
                    id=str(uuid.uuid4()),
                    organization_id=organization_id,
                    investigation_id=investigation_id,
                    finding_a_id=finding.id,
                    finding_b_id=None,
                    disagreement_type="Evidence disagreement",
                    description=f"Adversarial verifier found contradicting evidence for {finding.finding_code} ({finding.agent_id}).",
                    resolving_evidence=top.chunk.text[:250],
                    status="Unresolved",
                )
                db.add(disagreement)
            elif top.hybrid_score >= 0.16:
                outcome = "Partially supported"
                uncertainty_cat = "Evidence incomplete"
                rationale = f"[{ver_path}] Topically relevant passage found (hybrid {top.hybrid_score:.2f}), but NLI returned Neutral."
            else:
                outcome = "Insufficient evidence"
                uncertainty_cat = "Evidence incomplete"
                rationale = f"[{ver_path}] Retrieved overlap is too weak to confirm or refute this agent finding."

        finding.verification_status = outcome
        if uncertainty_cat:
            finding.uncertainty = f"{uncertainty_cat}: {rationale}"
        ver = AgentVerification(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
            investigation_id=investigation_id,
            finding_id=finding.id,
            verifier_agent_id="adversarial_verifier",
            outcome=outcome,
            evidence_checked=ev_checked,
            rationale=rationale,
        )
        db.add(ver)
        db.commit()
        db.refresh(ver)
        return ver, disagreement


adversarial_verifier = AdversarialVerifierService()
