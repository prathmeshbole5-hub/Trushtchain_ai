import asyncio
import json
import logging
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Optional
import httpx
from app.core.config import settings
from app.core.observability import metrics_collector
from app.services.cost_routing_service import cost_routing_service

logger = logging.getLogger("trustchain.llm")


@dataclass
class LLMCallTelemetry:
    provider: str
    model: Optional[str]
    duration_ms: float
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    provider_reported_usage: bool
    failure_type: Optional[str]
    retry_count: int
    fallback_used: bool
    timestamp: str


class LLMProvider:
    """
    Provider-agnostic abstraction layer for structured LLM completions.
    Supports OpenAI, Google Gemini, Anthropic, retry/backoff, provider fallback,
    explicit heuristic fallback, and sanitized usage/cost telemetry.
    Never logs or exposes API keys.
    """

    def __init__(self) -> None:
        self.timeout = settings.LLM_TIMEOUT_SECONDS
        self._recent_telemetry: deque[LLMCallTelemetry] = deque(maxlen=50)

    def resolve_active_provider(self) -> tuple[str, Optional[str]]:
        pref = (settings.LLM_PROVIDER or "auto").lower()
        if pref == "heuristic":
            return "heuristic", None
        if pref == "openai" and settings.OPENAI_API_KEY:
            return "openai", settings.OPENAI_MODEL
        if pref == "gemini" and settings.GEMINI_API_KEY:
            return "gemini", settings.GEMINI_MODEL
        if pref == "anthropic" and settings.ANTHROPIC_API_KEY:
            return "anthropic", settings.ANTHROPIC_MODEL

        if pref == "auto":
            if settings.OPENAI_API_KEY:
                return "openai", settings.OPENAI_MODEL
            if settings.GEMINI_API_KEY:
                return "gemini", settings.GEMINI_MODEL
            if settings.ANTHROPIC_API_KEY:
                return "anthropic", settings.ANTHROPIC_MODEL

        return "heuristic", None

    def _candidate_providers(self) -> list[tuple[str, str]]:
        pref = (settings.LLM_PROVIDER or "auto").lower()
        if pref == "heuristic":
            return []
        ordered: list[tuple[str, str]] = []
        mapping = [
            ("openai", settings.OPENAI_API_KEY, settings.OPENAI_MODEL),
            ("gemini", settings.GEMINI_API_KEY, settings.GEMINI_MODEL),
            ("anthropic", settings.ANTHROPIC_API_KEY, settings.ANTHROPIC_MODEL),
        ]
        if pref in ("openai", "gemini", "anthropic"):
            for name, key, model in mapping:
                if name == pref and key:
                    ordered.append((name, model))
            return ordered
        for name, key, model in mapping:
            if key:
                ordered.append((name, model))
        return ordered

    @property
    def is_ai_available(self) -> bool:
        provider, _ = self.resolve_active_provider()
        return provider != "heuristic"

    def get_recent_telemetry(self) -> list[dict[str, Any]]:
        return [asdict(t) for t in list(self._recent_telemetry)]

    @staticmethod
    def _classify_error(exc: Exception) -> str:
        if isinstance(exc, httpx.TimeoutException):
            return "timeout"
        if isinstance(exc, httpx.HTTPStatusError):
            code = exc.response.status_code
            if code in (401, 403):
                return "auth_error"
            if code == 429:
                return "rate_limit"
            if code >= 500:
                return "provider_outage"
            return f"http_{code}"
        if isinstance(exc, (json.JSONDecodeError, KeyError, IndexError, ValueError)):
            return "malformed_response"
        return "network_error"

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        investigation_id: Optional[str] = None,
        organization_id: Optional[str] = None,
        task_type: str = "structured_analysis",
    ) -> Optional[dict[str, Any]]:
        candidates = self._candidate_providers()
        if not candidates:
            return None

        max_retries = max(0, int(settings.LLM_MAX_RETRIES))
        for idx, (provider, model) in enumerate(candidates):
            retries = 0
            last_failure: Optional[str] = None
            t0 = time.perf_counter()

            while retries <= max_retries:
                try:
                    parsed, in_tok, out_tok, reported = await self._dispatch_provider(
                        provider, model, system_prompt, user_prompt
                    )
                    dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    est_cost = cost_routing_service.estimate_cost(model, in_tok, out_tok)
                    self._recent_telemetry.append(
                        LLMCallTelemetry(
                            provider=provider,
                            model=model,
                            duration_ms=dur_ms,
                            input_tokens=in_tok,
                            output_tokens=out_tok,
                            estimated_cost_usd=est_cost,
                            provider_reported_usage=reported,
                            failure_type=None,
                            retry_count=retries,
                            fallback_used=(idx > 0),
                            timestamp=datetime.now(timezone.utc).isoformat(),
                        )
                    )
                    if organization_id:
                        self._persist_cost_best_effort(
                            organization_id, investigation_id, task_type, provider, model, in_tok, out_tok, dur_ms
                        )
                    return parsed
                except Exception as exc:
                    last_failure = self._classify_error(exc)
                    metrics_collector.llm_failures += 1
                    logger.warning(
                        "LLM call failed provider=%s model=%s failure=%s attempt=%s",
                        provider, model, last_failure, retries + 1,
                    )
                    # Do not retry auth failures or malformed responses
                    if last_failure in ("auth_error", "malformed_response") or retries >= max_retries:
                        break
                    retries += 1
                    await asyncio.sleep(min(0.5 * (2 ** (retries - 1)), 2.0))

            dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self._recent_telemetry.append(
                LLMCallTelemetry(
                    provider=provider,
                    model=model,
                    duration_ms=dur_ms,
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost_usd=0.0,
                    provider_reported_usage=False,
                    failure_type=last_failure,
                    retry_count=retries,
                    fallback_used=(idx > 0),
                    timestamp=datetime.now(timezone.utc).isoformat(),
                )
            )

        logger.warning("All configured LLM providers failed; falling back explicitly to heuristic analysis.")
        return None

    async def probe_provider(self, provider_name: Optional[str] = None) -> dict[str, Any]:
        target_provider, target_model = self.resolve_active_provider()
        if provider_name:
            target_provider = provider_name.lower()
            target_model = {
                "openai": settings.OPENAI_MODEL,
                "gemini": settings.GEMINI_MODEL,
                "anthropic": settings.ANTHROPIC_MODEL,
            }.get(target_provider)

        key_map = {
            "openai": settings.OPENAI_API_KEY,
            "gemini": settings.GEMINI_API_KEY,
            "anthropic": settings.ANTHROPIC_API_KEY,
        }
        if target_provider == "heuristic" or not key_map.get(target_provider):
            return {
                "provider": target_provider,
                "model": target_model,
                "status": "blocked_no_credentials",
                "reachable": False,
                "note": "No API key configured for this provider.",
            }

        t0 = time.perf_counter()
        try:
            parsed, in_tok, out_tok, reported = await self._dispatch_provider(
                target_provider,
                target_model or "",
                "Return JSON only.",
                'Reply with {"ok": true}',
            )
            dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "provider": target_provider,
                "model": target_model,
                "status": "passed",
                "reachable": True,
                "duration_ms": dur_ms,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "provider_reported_usage": reported,
                "estimated_cost_usd": cost_routing_service.estimate_cost(target_model or "", in_tok, out_tok),
                "response_keys": list(parsed.keys()) if isinstance(parsed, dict) else [],
            }
        except Exception as exc:
            return {
                "provider": target_provider,
                "model": target_model,
                "status": "failed",
                "reachable": False,
                "failure_type": self._classify_error(exc),
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

    @staticmethod
    def _persist_cost_best_effort(
        organization_id: str,
        investigation_id: Optional[str],
        task_type: str,
        provider: str,
        model: str,
        in_tok: int,
        out_tok: int,
        dur_ms: float,
    ) -> None:
        try:
            from app.database.session import SessionLocal

            db = SessionLocal()
            try:
                cost_routing_service.record_usage(
                    db, organization_id, investigation_id, task_type, provider, model, in_tok, out_tok, dur_ms
                )
            finally:
                db.close()
        except Exception:
            pass

    async def _dispatch_provider(
        self, provider: str, model: str, system_prompt: str, user_prompt: str
    ) -> tuple[dict[str, Any], int, int, bool]:
        if provider == "openai":
            return await self._call_openai(model, system_prompt, user_prompt)
        if provider == "gemini":
            return await self._call_gemini(model, system_prompt, user_prompt)
        if provider == "anthropic":
            return await self._call_anthropic(model, system_prompt, user_prompt)
        raise ValueError(f"Unsupported provider: {provider}")

    async def _call_openai(self, model: str, system_prompt: str, user_prompt: str) -> tuple[dict[str, Any], int, int, bool]:
        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
            in_tok = int(usage.get("prompt_tokens") or max(1, len(system_prompt + user_prompt) // 4))
            out_tok = int(usage.get("completion_tokens") or max(1, len(content) // 4))
            return self._parse_json(content), in_tok, out_tok, bool(usage)

    async def _call_gemini(self, model: str, system_prompt: str, user_prompt: str) -> tuple[dict[str, Any], int, int, bool]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {
            "x-goog-api-key": settings.GEMINI_API_KEY or "",
            "Content-Type": "application/json",
        }
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            usage = data.get("usageMetadata") or {}
            in_tok = int(usage.get("promptTokenCount") or max(1, len(system_prompt + user_prompt) // 4))
            out_tok = int(usage.get("candidatesTokenCount") or max(1, len(text) // 4))
            return self._parse_json(text), in_tok, out_tok, bool(usage)

    async def _call_anthropic(self, model: str, system_prompt: str, user_prompt: str) -> tuple[dict[str, Any], int, int, bool]:
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": settings.ANTHROPIC_API_KEY or "",
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "max_tokens": 4096,
            "temperature": 0.1,
            "system": f"{system_prompt}\nReturn ONLY valid JSON.",
            "messages": [{"role": "user", "content": user_prompt}],
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            text = data["content"][0]["text"]
            usage = data.get("usage") or {}
            in_tok = int(usage.get("input_tokens") or max(1, len(system_prompt + user_prompt) // 4))
            out_tok = int(usage.get("output_tokens") or max(1, len(text) // 4))
            return self._parse_json(text), in_tok, out_tok, bool(usage)

    @staticmethod
    def _parse_json(raw: str) -> dict[str, Any]:
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            cleaned = "\n".join(lines).strip()
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
        return {"items": parsed}


llm_provider = LLMProvider()
