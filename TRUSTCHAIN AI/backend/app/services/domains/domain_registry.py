import uuid
from typing import Any
from sqlalchemy.orm import Session
from app.models.audit import Audit
from app.models.domain import DomainEngineRun
from app.services.domains.business_technical_engines import (
    business_intelligence_engine,
    technical_verification_engine,
)
from app.services.domains.domain_base import DomainEngineBase
from app.services.domains.financial_engine import financial_engine
from app.services.domains.legal_compliance_engine import legal_compliance_engine
from app.services.domains.research_verification_engine import research_verification_engine


ENGINE_REGISTRY: dict[str, DomainEngineBase] = {
    "financial": financial_engine,
    "legal_compliance": legal_compliance_engine,
    "scientific_research": research_verification_engine,
    "business_operations": business_intelligence_engine,
    "technical_engineering": technical_verification_engine,
}


def list_registered_domains() -> list[dict[str, Any]]:
    return [
        {
            "domain_key": eng.domain_key,
            "engine_name": eng.engine_name,
            "description": eng.description,
            "supported_document_types": eng.supported_document_types,
        }
        for eng in ENGINE_REGISTRY.values()
    ]


async def run_selected_engines(
    db: Session,
    organization_id: str,
    investigation_id: str,
    audits: list[Audit],
    domain_keys: list[str],
) -> list[dict[str, Any]]:
    results = []
    for key in domain_keys:
        engine = ENGINE_REGISTRY.get(key)
        if not engine:
            continue
        out = await engine.analyze(db, organization_id, investigation_id, audits)
        run_status = "warning" if out.summary.get("precondition_failed") or out.summary.get("warnings") else "completed"
        if out.summary.get("precondition_failed"):
            run_status = "precondition_failed"
        run_obj = DomainEngineRun(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
            investigation_id=investigation_id,
            engine_name=out.engine_name,
            status=run_status,
            findings_count=out.findings_count,
            summary_json=out.summary,
        )
        db.add(run_obj)
        results.append(
            {
                "domain_key": out.domain_key,
                "engine_name": out.engine_name,
                "status": run_status,
                "findings_count": out.findings_count,
                "summary": out.summary,
                "findings": out.findings,
            }
        )
    db.commit()
    return results
