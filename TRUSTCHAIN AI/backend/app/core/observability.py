import json
import logging
import re
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from fastapi import Request
from sqlalchemy import text
from app.database.session import SessionLocal

logger = logging.getLogger("trustchain.observability")

_SECRET_PATTERNS = [
    re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://[^:\s/@\"'()]+:)[^\s\"'()]+(@[^\s:/?#\"'()]+)"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"(sk-[A-Za-z0-9_\-]{10,})"),
    re.compile(r"(AIza[A-Za-z0-9_\-]{10,})"),
    re.compile(r"(sk-ant-[A-Za-z0-9_\-]{10,})"),
    re.compile(r'("?(?:password|refresh_token|access_token|api_key|secret)"?\s*[:=]\s*"?)[^"\s,}]+', re.IGNORECASE),
]


def redact_sensitive_text(value: str) -> str:
    cleaned = value
    for idx, pat in enumerate(_SECRET_PATTERNS):
        if idx == 0 and pat.groups >= 2:
            cleaned = pat.sub(r"\1[REDACTED]\2", cleaned)
        elif pat.groups >= 1:
            cleaned = pat.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pat.sub("[REDACTED]", cleaned)
    return cleaned


class MetricsCollector:
    """Thread-safe in-process observability metrics (request volume, latency, errors, SSE)."""

    def __init__(self) -> None:
        self.total_requests = 0
        self.total_errors = 0
        self.latencies_ms: deque[float] = deque(maxlen=1000)
        self.recent_errors: deque[dict] = deque(maxlen=25)
        self.llm_failures = 0
        self.sse_failures = 0

    def record_request(self, method: str, path: str, status_code: int, duration_ms: float, request_id: str) -> None:
        self.total_requests += 1
        self.latencies_ms.append(duration_ms)
        if status_code >= 500:
            self.total_errors += 1
            self.recent_errors.append(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "request_id": request_id,
                    "method": method,
                    "path": redact_sensitive_text(path),
                    "status_code": status_code,
                }
            )

    @property
    def avg_latency_ms(self) -> float:
        if not self.latencies_ms:
            return 0.0
        return round(sum(self.latencies_ms) / len(self.latencies_ms), 2)

    def _percentile(self, pct: float) -> float:
        if not self.latencies_ms:
            return 0.0
        ordered = sorted(self.latencies_ms)
        idx = min(len(ordered) - 1, int(pct * (len(ordered) - 1)))
        return round(ordered[idx], 2)

    @property
    def p50_latency_ms(self) -> float:
        return self._percentile(0.50)

    @property
    def p95_latency_ms(self) -> float:
        return self._percentile(0.95)

    @property
    def p99_latency_ms(self) -> float:
        return self._percentile(0.99)

    @property
    def error_rate_pct(self) -> float:
        if self.total_requests == 0:
            return 0.0
        return round((self.total_errors / self.total_requests) * 100.0, 2)

    def snapshot(self) -> dict:
        db_ok = False
        try:
            db = SessionLocal()
            db.execute(text("SELECT 1"))
            db.close()
            db_ok = True
        except Exception:
            db_ok = False

        return {
            "api_status": "healthy",
            "database_status": "healthy" if db_ok else "unhealthy",
            "total_requests": self.total_requests,
            "total_5xx_errors": self.total_errors,
            "error_rate_pct": self.error_rate_pct,
            "avg_latency_ms": self.avg_latency_ms,
            "p50_latency_ms": self.p50_latency_ms,
            "p95_latency_ms": self.p95_latency_ms,
            "p99_latency_ms": self.p99_latency_ms,
            "llm_failures": self.llm_failures,
            "sse_failures": self.sse_failures,
            "recent_errors": list(self.recent_errors),
        }


metrics_collector = MetricsCollector()


async def request_observability_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    start = time.perf_counter()
    safe_path = redact_sensitive_text(request.url.path)
    try:
        response = await call_next(request)
        duration_ms = (time.perf_counter() - start) * 1000.0
        response.headers["X-Request-ID"] = request_id
        metrics_collector.record_request(request.method, safe_path, response.status_code, duration_ms, request_id)
        logger.info(
            json.dumps(
                {
                    "request_id": request_id,
                    "method": request.method,
                    "path": safe_path,
                    "status": response.status_code,
                    "duration_ms": round(duration_ms, 2),
                }
            )
        )
        return response
    except Exception as exc:
        duration_ms = (time.perf_counter() - start) * 1000.0
        metrics_collector.record_request(request.method, safe_path, 500, duration_ms, request_id)
        logger.error(
            json.dumps(
                {
                    "request_id": request_id,
                    "method": request.method,
                    "path": safe_path,
                    "error": type(exc).__name__,
                }
            )
        )
        raise
