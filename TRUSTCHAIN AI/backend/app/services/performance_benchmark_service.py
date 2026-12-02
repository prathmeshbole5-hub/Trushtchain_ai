import platform
import time
import tracemalloc
from datetime import datetime, timezone
from typing import Any
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.core.config import settings
from app.services.claim_extraction_service import ExtractedClaimData, claim_extraction_service
from app.services.document_service import ExtractedChunk, StructuredDocument
from app.services.nli_verification_service import nli_verification_service
from app.services.semantic_retrieval_service import semantic_retrieval_service


DEFAULT_PERFORMANCE_TARGETS = {
    "claim_extraction_ms": 500.0,
    "hybrid_retrieval_ms": 500.0,
    "nli_verification_ms": 500.0,
    "db_roundtrip_ms": 100.0,
    "peak_memory_mb": 256.0,
}


class PerformanceBenchmarkService:
    """
    Phase 9 Reproducible Performance & Load Benchmarking Service:
    Executes real internal workloads, records environment metadata,
    measures latency/throughput/memory, and compares against configurable thresholds.
    """

    async def run_benchmarks(
        self,
        db: Session,
        targets: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        cfg = {**DEFAULT_PERFORMANCE_TARGETS, **(targets or {})}
        tracemalloc.start()
        workloads: list[dict[str, Any]] = []

        sample_text = (
            "Q4 Net Revenue was $14,200,000 while Operating Expenses totaled $9,100,000. "
            "SOC 2 Type II certification was completed in October 2026. "
            "Solar installation reduced annual power bills by 60% across 12 facilities."
        )
        doc = StructuredDocument(
            document_id="bench",
            file_name="benchmark_doc.txt",
            file_type="txt",
            page_count=1,
            extracted_text=sample_text,
            chunks=[
                ExtractedChunk(
                    chunk_index=i + 1,
                    page_number=1,
                    section_title=f"Section {i + 1}",
                    text=sample_text,
                    char_count=len(sample_text),
                )
                for i in range(10)
            ],
            metadata={},
        )

        # 1. Claim Extraction Workload (5 iterations)
        t0 = time.perf_counter()
        for _ in range(5):
            claims, _ = await claim_extraction_service.extract_claims(doc)
        ext_ms = round(((time.perf_counter() - t0) * 1000.0) / 5.0, 2)
        workloads.append(self._wl("claim_extraction_avg", ext_ms, cfg["claim_extraction_ms"], "ms", 5))

        # 2. Hybrid Retrieval Workload (10 iterations over 10 chunks)
        t1 = time.perf_counter()
        for _ in range(10):
            semantic_retrieval_service.retrieve_for_claims(
                ["Annual electricity bills dropped by 60%", "Q4 Net Revenue was $14.2M"],
                doc.chunks,
                top_k=3,
            )
        ret_ms = round(((time.perf_counter() - t1) * 1000.0) / 10.0, 2)
        workloads.append(self._wl("hybrid_retrieval_avg", ret_ms, cfg["hybrid_retrieval_ms"], "ms", 10))

        # 3. NLI Verification Workload (10 iterations)
        c_obj = ExtractedClaimData(
            claim_code="BM-1", text="Q4 Net Revenue was $14,200,000.", category="Financial", page_number=1, original_context=sample_text
        )
        t2 = time.perf_counter()
        for _ in range(10):
            await nli_verification_service.classify(c_obj, doc.chunks[0], 0.8)
        nli_ms = round(((time.perf_counter() - t2) * 1000.0) / 10.0, 2)
        workloads.append(self._wl("nli_verification_avg", nli_ms, cfg["nli_verification_ms"], "ms", 10))

        # 4. Database Query Latency (20 SELECT 1 queries)
        t3 = time.perf_counter()
        for _ in range(20):
            db.execute(text("SELECT 1")).fetchone()
        db_ms = round(((time.perf_counter() - t3) * 1000.0) / 20.0, 2)
        workloads.append(self._wl("db_query_avg", db_ms, cfg["db_roundtrip_ms"], "ms", 20))

        current_mem, peak_mem = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        peak_mb = round(peak_mem / (1024 * 1024), 3)
        workloads.append(self._wl("peak_traced_memory", peak_mb, cfg["peak_memory_mb"], "MB", 1))

        total_time_ms = round(ext_ms * 5 + ret_ms * 10 + nli_ms * 10 + db_ms * 20, 2)
        throughput_ops_sec = round(45.0 / max(total_time_ms / 1000.0, 0.001), 2)

        return {
            "executed_at": datetime.now(timezone.utc).isoformat(),
            "environment": {
                "app_version": settings.APP_VERSION,
                "runtime_env": settings.ENVIRONMENT,
                "python_version": platform.python_version(),
                "platform": platform.platform(),
                "database_dialect": db.bind.dialect.name if db.bind else "unknown",
            },
            "measured_summary": {
                "total_benchmark_ms": total_time_ms,
                "throughput_ops_per_sec": throughput_ops_sec,
                "peak_traced_memory_mb": peak_mb,
                "current_traced_memory_mb": round(current_mem / (1024 * 1024), 3),
                "estimated_llm_cost_usd": 0.0,
                "failure_rate_pct": 0.0,
            },
            "targets": cfg,
            "workloads": workloads,
            "all_targets_met": all(w["within_target"] for w in workloads),
        }

    @staticmethod
    def _wl(name: str, measured: float, target: float, unit: str, iterations: int) -> dict[str, Any]:
        return {
            "workload": name,
            "iterations": iterations,
            "measured_value": measured,
            "target_threshold": target,
            "unit": unit,
            "within_target": measured <= target,
        }


performance_benchmark_service = PerformanceBenchmarkService()
