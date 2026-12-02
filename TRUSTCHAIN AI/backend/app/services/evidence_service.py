from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional
from app.services.claim_extraction_service import ExtractedClaimData
from app.services.document_service import ExtractedChunk
from app.services.nli_verification_service import nli_verification_service
from app.services.semantic_retrieval_service import semantic_retrieval_service


@dataclass
class EvidenceMatchData:
    evidence_code: str
    claim_code: str
    evidence_text: str
    source_document: str
    page_number: Optional[int]
    relationship_type: str  # Supporting | Contradicting | Neutral | Insufficient to determine
    similarity_score: float
    tfidf_score: float
    semantic_score: float
    hybrid_score: float
    retrieval_method: str
    nli_label: str
    nli_entailment_score: float
    nli_contradiction_score: float
    nli_neutral_score: float
    nli_model_name: str
    verification_status: str
    rationale: str
    source_metadata: dict[str, Any] = field(default_factory=dict)


class EvidenceService:
    """
    Phase 3 Hybrid Evidence Intelligence:
    1. Hybrid TF-IDF + Semantic retrieval via SemanticRetrievalService.
    2. NLI-based claim-evidence verification via NLIVerificationService.
    """

    async def match_evidence(
        self,
        claims: list[ExtractedClaimData],
        chunks: list[ExtractedChunk],
        source_document: str,
    ) -> list[EvidenceMatchData]:
        if not claims or not chunks:
            return []

        claim_texts = [c.text for c in claims]
        retrieved_per_claim = semantic_retrieval_service.retrieve_for_claims(
            claim_texts=claim_texts,
            chunks=chunks,
        )

        matches: list[EvidenceMatchData] = []
        ev_counter = 1

        for claim, candidates in zip(claims, retrieved_per_claim):
            for cand in candidates:
                nli_res = await nli_verification_service.classify(
                    claim=claim,
                    chunk=cand.chunk,
                    hybrid_score=cand.hybrid_score,
                )

                if nli_res.label == "Entailment":
                    rel_type = "Supporting"
                elif nli_res.label == "Contradiction":
                    rel_type = "Contradicting"
                elif cand.hybrid_score < 0.16:
                    rel_type = "Insufficient to determine"
                else:
                    rel_type = "Neutral"

                limitations = (
                    "High retrieval similarity indicates topical relevance only, not factual correctness or claim support."
                )
                if nli_res.backend == "heuristic_nli_fallback":
                    limitations += " Classified via heuristic NLI fallback (external NLI model unavailable)."

                matches.append(
                    EvidenceMatchData(
                        evidence_code=f"EVD-{ev_counter:03d}",
                        claim_code=claim.claim_code,
                        evidence_text=cand.chunk.text,
                        source_document=source_document,
                        page_number=cand.chunk.page_number,
                        relationship_type=rel_type,
                        similarity_score=cand.hybrid_score,
                        tfidf_score=cand.tfidf_score,
                        semantic_score=cand.semantic_score,
                        hybrid_score=cand.hybrid_score,
                        retrieval_method=cand.retrieval_method,
                        nli_label=nli_res.label,
                        nli_entailment_score=nli_res.entailment_score,
                        nli_contradiction_score=nli_res.contradiction_score,
                        nli_neutral_score=nli_res.neutral_score,
                        nli_model_name=nli_res.model_name,
                        verification_status=f"NLI ({nli_res.backend})",
                        rationale=nli_res.rationale,
                        source_metadata={
                            "original_source": source_document,
                            "chunk_index": cand.chunk.chunk_index,
                            "section_title": cand.chunk.section_title,
                            "page_or_section": f"Page {cand.chunk.page_number}" if cand.chunk.page_number else (cand.chunk.section_title or "Unknown"),
                            "retrieval_method": cand.retrieval_method,
                            "retrieval_relevance_score": cand.hybrid_score,
                            "verification_method": f"NLI ({nli_res.backend})",
                            "verification_result": rel_type,
                            "source_publication_date": None,
                            "retrieval_date": datetime.now(timezone.utc).isoformat(),
                            "evidence_limitations": limitations,
                            "embedding_model": cand.embedding_model,
                            "nli_backend": nli_res.backend,
                        },
                    )
                )
                ev_counter += 1

        return matches


evidence_service = EvidenceService()
