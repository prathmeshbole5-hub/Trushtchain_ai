from app.services.claim_extraction_service import ExtractedClaimData
from app.services.document_service import ExtractedChunk
from app.services.nli_verification_service import nli_verification_service
from app.services.semantic_retrieval_service import semantic_retrieval_service


BENCHMARK_CASES = [
    {
        "id": "BM-01",
        "type": "paraphrased_support",
        "claim": "The project will reduce annual electricity expenditure by 60%.",
        "evidence": "The proposed solar installation is expected to lower the institution's yearly power bills substantially.",
        "expected_relevant": True,
        "expected_nli": "Entailment",
        "claim_page": 1,
        "evidence_page": 3,
    },
    {
        "id": "BM-02",
        "type": "numerical_contradiction",
        "claim": "Annual savings = Rs. 18 lakh per year.",
        "evidence": "In the final reconciliation, annual savings = Rs. 12 lakh per year.",
        "expected_relevant": True,
        "expected_nli": "Contradiction",
        "claim_page": 2,
        "evidence_page": 5,
    },
    {
        "id": "BM-03",
        "type": "supported_match",
        "claim": "Monthly transaction throughput reached 48,000 documents in November 2025.",
        "evidence": "Operations logs confirm monthly transaction throughput reached 48,000 documents in November 2025.",
        "expected_relevant": True,
        "expected_nli": "Entailment",
        "claim_page": 1,
        "evidence_page": 4,
    },
    {
        "id": "BM-04",
        "type": "neutral_unrelated",
        "claim": "AES-256 encryption is enabled for all stored invoices.",
        "evidence": "Campus parking permits will be digitized using license plate recognition cameras.",
        "expected_relevant": False,
        "expected_nli": "Neutral",
        "claim_page": 2,
        "evidence_page": 6,
    },
]


class BenchmarkService:
    """
    Reproducible evaluation benchmark suite measuring Retrieval Recall@1 and
    NLI classification accuracy against a fixed labeled dataset.
    """

    async def run_benchmark(self) -> dict:
        chunks = [
            ExtractedChunk(
                chunk_index=i + 1,
                page_number=c["evidence_page"],
                section_title=c["id"],
                text=c["evidence"],
                char_count=len(c["evidence"]),
            )
            for i, c in enumerate(BENCHMARK_CASES)
        ]

        retrieval_hits = 0
        retrieval_total = sum(1 for c in BENCHMARK_CASES if c["expected_relevant"])
        nli_correct = 0
        case_results = []

        for idx, case in enumerate(BENCHMARK_CASES):
            retrieved = semantic_retrieval_service.retrieve_for_claims(
                claim_texts=[case["claim"]],
                chunks=chunks,
                top_k=1,
                min_hybrid_score=0.05,
            )[0]
            top_chunk = retrieved[0].chunk if retrieved else None
            hit = bool(top_chunk and top_chunk.chunk_index == idx + 1)
            if case["expected_relevant"] and hit:
                retrieval_hits += 1

            target_chunk = chunks[idx]
            score = retrieved[0].hybrid_score if (retrieved and hit) else 0.1
            nli_res = await nli_verification_service.classify(
                claim=ExtractedClaimData(
                    claim_code=case["id"],
                    text=case["claim"],
                    category="Quantitative",
                    page_number=case["claim_page"],
                    original_context=case["claim"],
                    numerical_values=[],
                ),
                chunk=target_chunk,
                hybrid_score=score,
            )
            if nli_res.label == case["expected_nli"]:
                nli_correct += 1

            case_results.append(
                {
                    "id": case["id"],
                    "type": case["type"],
                    "retrieval_hit": hit,
                    "expected_nli": case["expected_nli"],
                    "predicted_nli": nli_res.label,
                    "nli_match": nli_res.label == case["expected_nli"],
                }
            )

        recall_at_1 = round(retrieval_hits / retrieval_total, 4) if retrieval_total else 0.0
        nli_acc = round(nli_correct / len(BENCHMARK_CASES), 4)
        return {
            "benchmark_size": len(BENCHMARK_CASES),
            "retrieval_backend": semantic_retrieval_service.backend_name,
            "nli_backend": nli_verification_service.backend_name,
            "retrieval_recall_at_1": recall_at_1,
            "nli_accuracy": nli_acc,
            "cases": case_results,
        }


benchmark_service = BenchmarkService()
