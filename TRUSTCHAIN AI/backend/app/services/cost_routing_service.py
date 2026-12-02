import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.core.config import settings
from app.models.maturity import CacheEntry, InvestigationBudget, InvestigationCostRecord


# Versioned pricing table (USD per 1M tokens) — Effective 2026-12-01
PRICING_TABLE_VERSION = "v1.0-2026-12-01"
PRICING_PER_1M_TOKENS: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "claude-3-5-sonnet-latest": (3.00, 15.00),
    "deterministic": (0.0, 0.0),
    "heuristic": (0.0, 0.0),
}


class CostRoutingService:
    """
    Model Routing, Token & Cost Tracking, Investigation Budget Enforcement,
    and Tenant-Isolated Versioned Caching.
    """

    @staticmethod
    def route_task(task_type: str) -> dict[str, str]:
        deterministic_tasks = {"arithmetic", "regex_extraction", "hash_check", "compliance_rule"}
        local_ml_tasks = {"semantic_retrieval", "nli_verification"}

        if task_type in deterministic_tasks:
            return {"route": "deterministic_engine", "provider": "deterministic", "model": "deterministic"}
        if task_type in local_ml_tasks:
            return {"route": "local_hybrid_ml", "provider": "heuristic", "model": settings.EMBEDDING_MODEL}
        return {"route": "configured_llm_or_fallback", "provider": settings.LLM_PROVIDER, "model": settings.OPENAI_MODEL}

    @staticmethod
    def estimate_cost(model_name: str, input_tokens: int, output_tokens: int) -> float:
        in_rate, out_rate = PRICING_PER_1M_TOKENS.get(model_name, (0.0, 0.0))
        return round((input_tokens / 1_000_000) * in_rate + (output_tokens / 1_000_000) * out_rate, 6)

    def record_usage(
        self,
        db: Session,
        organization_id: str,
        investigation_id: Optional[str],
        task_type: str,
        provider: str,
        model_name: str,
        input_tokens: int,
        output_tokens: int,
        duration_ms: float,
    ) -> InvestigationCostRecord:
        cost = self.estimate_cost(model_name, input_tokens, output_tokens)
        rec = InvestigationCostRecord(
            id=f"CST-{uuid.uuid4().hex[:8].upper()}",
            organization_id=organization_id,
            investigation_id=investigation_id,
            task_type=task_type,
            provider=provider,
            model_name=model_name,
            prompt_version=settings.PROMPT_VERSION,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost_usd=cost,
            cost_source="estimated_pricing_table",
            duration_ms=round(duration_ms, 2),
        )
        db.add(rec)
        db.commit()
        db.refresh(rec)
        return rec

    def set_budget(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        max_tokens: int,
        max_model_calls: int,
        max_cost_usd: float,
        max_duration_seconds: int = 300,
    ) -> InvestigationBudget:
        existing = (
            db.query(InvestigationBudget)
            .filter(InvestigationBudget.investigation_id == investigation_id)
            .first()
        )
        if existing:
            existing.max_tokens = max_tokens
            existing.max_model_calls = max_model_calls
            existing.max_cost_usd = max_cost_usd
            existing.max_duration_seconds = max_duration_seconds
            db.commit()
            db.refresh(existing)
            return existing

        b = InvestigationBudget(
            id=f"BDG-{uuid.uuid4().hex[:8].upper()}",
            organization_id=organization_id,
            investigation_id=investigation_id,
            max_tokens=max_tokens,
            max_model_calls=max_model_calls,
            max_cost_usd=max_cost_usd,
            max_duration_seconds=max_duration_seconds,
        )
        db.add(b)
        db.commit()
        db.refresh(b)
        return b

    def check_budget(self, db: Session, organization_id: str, investigation_id: str) -> dict[str, Any]:
        budget = (
            db.query(InvestigationBudget)
            .filter(
                InvestigationBudget.investigation_id == investigation_id,
                InvestigationBudget.organization_id == organization_id,
            )
            .first()
        )
        records = (
            db.query(InvestigationCostRecord)
            .filter(
                InvestigationCostRecord.investigation_id == investigation_id,
                InvestigationCostRecord.organization_id == organization_id,
            )
            .all()
        )
        used_tokens = sum(r.input_tokens + r.output_tokens for r in records)
        used_calls = len(records)
        used_cost = round(sum(r.estimated_cost_usd for r in records), 6)

        if not budget:
            return {
                "within_budget": True,
                "used_tokens": used_tokens,
                "used_calls": used_calls,
                "used_cost_usd": used_cost,
                "budget_configured": False,
            }

        exceeded = (
            used_tokens > budget.max_tokens
            or used_calls > budget.max_model_calls
            or used_cost > budget.max_cost_usd
        )
        if exceeded:
            raise HTTPException(
                status_code=429,
                detail=f"Investigation budget exceeded (tokens={used_tokens}/{budget.max_tokens}, calls={used_calls}/{budget.max_model_calls}, cost=${used_cost}/${budget.max_cost_usd}).",
            )
        return {
            "within_budget": True,
            "budget_configured": True,
            "used_tokens": used_tokens,
            "max_tokens": budget.max_tokens,
            "used_calls": used_calls,
            "max_model_calls": budget.max_model_calls,
            "used_cost_usd": used_cost,
            "max_cost_usd": budget.max_cost_usd,
        }

    # --- TENANT-SAFE VERSIONED CACHING ---

    @staticmethod
    def _make_cache_key(org_id: str, namespace: str, content_hash: str) -> str:
        return hashlib.sha256(
            f"{org_id}:{namespace}:{content_hash}:{settings.MODEL_VERSION}:{settings.PROMPT_VERSION}".encode("utf-8")
        ).hexdigest()

    def get_cached(
        self,
        db: Session,
        organization_id: str,
        namespace: str,
        content: str,
    ) -> Optional[dict]:
        c_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        key = self._make_cache_key(organization_id, namespace, c_hash)
        entry = (
            db.query(CacheEntry)
            .filter(
                CacheEntry.organization_id == organization_id,
                CacheEntry.cache_key == key,
                CacheEntry.model_version == settings.MODEL_VERSION,
                CacheEntry.prompt_version == settings.PROMPT_VERSION,
            )
            .first()
        )
        if not entry:
            return None
        if entry.expires_at:
            exp = entry.expires_at.replace(tzinfo=timezone.utc) if entry.expires_at.tzinfo is None else entry.expires_at
            if exp <= datetime.now(timezone.utc):
                return None
        entry.hits += 1
        db.commit()
        return entry.payload_json

    def set_cached(
        self,
        db: Session,
        organization_id: str,
        namespace: str,
        content: str,
        payload: dict,
        ttl_hours: int = 24,
    ) -> None:
        c_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        key = self._make_cache_key(organization_id, namespace, c_hash)
        db.query(CacheEntry).filter(CacheEntry.cache_key == key, CacheEntry.organization_id == organization_id).delete()
        db.add(
            CacheEntry(
                id=f"CCH-{uuid.uuid4().hex[:8].upper()}",
                organization_id=organization_id,
                cache_key=key,
                namespace=namespace,
                content_hash=c_hash,
                model_version=settings.MODEL_VERSION,
                prompt_version=settings.PROMPT_VERSION,
                payload_json=payload,
                expires_at=datetime.now(timezone.utc) + timedelta(hours=ttl_hours),
            )
        )
        db.commit()

    def invalidate_namespace(self, db: Session, organization_id: str, namespace: str) -> int:
        deleted = (
            db.query(CacheEntry)
            .filter(CacheEntry.organization_id == organization_id, CacheEntry.namespace == namespace)
            .delete()
        )
        db.commit()
        return deleted


cost_routing_service = CostRoutingService()
