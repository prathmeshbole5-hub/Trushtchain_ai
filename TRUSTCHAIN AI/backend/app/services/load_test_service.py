import asyncio
import platform
import time
import tracemalloc
import uuid
from datetime import datetime, timezone
from typing import Any
import httpx
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.llm_provider import llm_provider
from app.models.maturity import InvestigationCostRecord


class LoadTestService:
    """
    Phase 9.14 Reproducible Multi-User Load & Concurrency Testing Framework.
    Executes concurrent user flows (auth, dashboard, upload, pipeline processing,
    results, PDF export) via ASGI transport without nested lifespan teardown.
    Measures real p50/p95/p99 latency, RPS, error rate, CPU, and memory.
    """

    @staticmethod
    def _percentile(values: list[float], pct: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        idx = min(len(ordered) - 1, int(pct * (len(ordered) - 1)))
        return round(ordered[idx], 2)

    async def run_load_suite(
        self,
        db: Session,
        organization_id: str,
        concurrency_levels: list[int] | None = None,
    ) -> dict[str, Any]:
        from app.main import app

        levels = [c for c in (concurrency_levels or [1, 5, 10]) if 1 <= c <= 25]
        tracemalloc.start()
        cpu_start = time.process_time()
        suite_start = time.perf_counter()

        level_reports: list[dict[str, Any]] = []
        provider, model_id = llm_provider.resolve_active_provider()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver", timeout=30.0) as client:
            email = f"load_{uuid.uuid4().hex[:6]}@loadtest.local"
            reg = await client.post(
                "/api/auth/register",
                json={
                    "email": email,
                    "full_name": "Load Runner",
                    "password": "LoadPassword123!",
                    "organization_name": f"Load Org {uuid.uuid4().hex[:4]}",
                },
            )
            reg_data = reg.json()
            token = reg_data["access_token"]
            org_id = reg_data["user"]["organizations"][0]["organization_id"]
            headers = {"Authorization": f"Bearer {token}", "X-Organization-Id": org_id}

            sample_doc = (
                b"[Page 1]\nQ4 Revenue is $5,200,000 and Operating Cost is $3,100,000.\n"
                b"[Page 2]\nQ4 Revenue is $4,800,000 per revised ledger; methodology omitted.\n"
            )

            for users in levels:
                t_level_start = time.perf_counter()

                async def _single_user_flow(idx: int) -> tuple[float, float, bool]:
                    t0 = time.perf_counter()
                    try:
                        d_res = await client.get("/api/dashboard", headers=headers)
                        if d_res.status_code != 200:
                            return (time.perf_counter() - t0) * 1000.0, 0.0, True

                        up = await client.post(
                            "/api/audits/upload",
                            headers=headers,
                            files={"file": (f"load_{users}_{idx}.txt", sample_doc, "text/plain")},
                        )
                        if up.status_code != 200:
                            return (time.perf_counter() - t0) * 1000.0, 0.0, True
                        aid = up.json()["id"]

                        t_q0 = time.perf_counter()
                        st = await client.post(f"/api/audits/{aid}/start", headers=headers)
                        if st.status_code != 200:
                            return (time.perf_counter() - t0) * 1000.0, 0.0, True

                        status = "processing"
                        for _ in range(60):
                            det = await client.get(f"/api/audits/{aid}", headers=headers)
                            if det.status_code == 200:
                                status = det.json()["processing_status"]
                                if status in ("completed", "failed"):
                                    break
                            await asyncio.sleep(0.08)
                        q_ms = (time.perf_counter() - t_q0) * 1000.0

                        res = await client.get(f"/api/audits/{aid}/results", headers=headers)
                        pdf = await client.get(f"/api/audits/{aid}/export/pdf", headers=headers)
                        failed = status != "completed" or res.status_code != 200 or pdf.status_code != 200
                        return (time.perf_counter() - t0) * 1000.0, q_ms, failed
                    except Exception:
                        return (time.perf_counter() - t0) * 1000.0, 0.0, True

                results = await asyncio.gather(*[_single_user_flow(i) for i in range(users)])
                latencies = [r[0] for r in results]
                queue_wait_ms = [r[1] for r in results]
                errors = sum(1 for r in results if r[2])

                wall_sec = max(time.perf_counter() - t_level_start, 0.001)
                total_ops = users * 5
                level_reports.append(
                    {
                        "concurrent_users": users,
                        "total_workflows": users,
                        "total_http_operations": total_ops,
                        "wall_duration_seconds": round(wall_sec, 3),
                        "requests_per_second": round(total_ops / wall_sec, 2),
                        "worker_throughput_audits_per_sec": round(users / wall_sec, 2),
                        "p50_latency_ms": self._percentile(latencies, 0.50),
                        "p95_latency_ms": self._percentile(latencies, 0.95),
                        "p99_latency_ms": self._percentile(latencies, 0.99),
                        "avg_queue_processing_ms": round(sum(queue_wait_ms) / max(len(queue_wait_ms), 1), 2),
                        "error_count": errors,
                        "error_rate_pct": round((errors / users) * 100.0, 2),
                    }
                )

        cpu_sec = round(time.process_time() - cpu_start, 3)
        total_wall = round(time.perf_counter() - suite_start, 3)
        current_mem, peak_mem = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        cost_rows = db.query(InvestigationCostRecord).filter(InvestigationCostRecord.organization_id == organization_id).all()
        tokens = sum(r.input_tokens + r.output_tokens for r in cost_rows)
        est_cost = round(sum(r.estimated_cost_usd for r in cost_rows), 6)

        return {
            "executed_at": datetime.now(timezone.utc).isoformat(),
            "environment": {
                "app_version": settings.APP_VERSION,
                "runtime_env": settings.ENVIRONMENT,
                "python_version": platform.python_version(),
                "platform": platform.platform(),
                "database_dialect": db.bind.dialect.name if db.bind else "unknown",
                "db_pool_size": settings.DB_POOL_SIZE if not settings.DATABASE_URL.startswith("sqlite") else 1,
                "worker_mode": "redis_distributed_worker" if settings.REDIS_URL else "local_asyncio_worker",
                "ai_provider": provider,
                "ai_model": model_id or "heuristic_fallback",
            },
            "test_duration_seconds": total_wall,
            "cpu_time_seconds": cpu_sec,
            "peak_traced_memory_mb": round(peak_mem / (1024 * 1024), 3),
            "current_traced_memory_mb": round(current_mem / (1024 * 1024), 3),
            "token_consumption": tokens,
            "estimated_cost_usd": est_cost,
            "levels": level_reports,
            "all_passed": all(r["error_count"] == 0 for r in level_reports),
        }


load_test_service = LoadTestService()
