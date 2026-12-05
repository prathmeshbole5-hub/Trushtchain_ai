from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from app.core.security import AuthContext, require_permission
from app.database.session import get_db
from app.models.audit import Audit, Claim
from app.models.domain import (
    BenchmarkRun,
    CitationVerification,
    ContractClause,
    ContractObligation,
    DomainEngineRun,
    ExternalEvidenceRecord,
    FinancialFinding,
    KnowledgeEntity,
    KnowledgeRelationship,
    ResearchClaim,
)
from app.models.investigation import Investigation, InvestigationDocument
from app.services.domain_benchmark_service import domain_benchmark_service
from app.services.domains.domain_classifier import domain_classifier
from app.services.domains.domain_registry import list_registered_domains, run_selected_engines
from app.services.external_evidence_service import external_evidence_service
from app.services.knowledge_graph_service import knowledge_graph_service

router = APIRouter()


class DomainSelectIn(BaseModel):
    selected_domains: Optional[list[str]] = None
    confirmed_by_user: bool = False


class RunDomainEnginesIn(BaseModel):
    domains: list[str] = Field(default_factory=lambda: ["financial", "legal_compliance", "scientific_research"])


class ExternalVerifyIn(BaseModel):
    source_category: str = "Academic publications"


class BenchmarkRunIn(BaseModel):
    dataset_key: str = "financial_audit_v1"


@router.get("/api/domains")
def get_domains(ctx: AuthContext = Depends(require_permission("view_results"))):
    return list_registered_domains()


@router.post("/api/documents/{audit_id}/classify-domain")
def classify_document_domain(
    audit_id: str,
    payload: DomainSelectIn,
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    audit = db.query(Audit).filter(Audit.id == audit_id).first()
    if not audit:
        raise HTTPException(status_code=404, detail="Audit document not found.")
    if audit.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    dc = domain_classifier.classify_audit(
        db, ctx.organization_id, audit, payload.selected_domains, payload.confirmed_by_user
    )
    return {
        "id": dc.id,
        "audit_id": dc.audit_id,
        "detected_domains": dc.detected_domains,
        "selected_domains": dc.selected_domains,
        "confidence_scores": dc.confidence_scores,
        "confirmed_by_user": dc.confirmed_by_user,
    }


@router.post("/api/investigations/{investigation_id}/run-domain-engines")
async def run_investigation_domain_engines(
    investigation_id: str,
    payload: RunDomainEnginesIn,
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    inv = db.query(Investigation).filter(Investigation.id == investigation_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    if inv.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")

    links = (
        db.query(InvestigationDocument)
        .filter(InvestigationDocument.investigation_id == investigation_id)
        .order_by(InvestigationDocument.added_at.asc(), InvestigationDocument.id.asc())
        .all()
    )
    audits = [db.query(Audit).filter(Audit.id == l.audit_id).first() for l in links]
    audits = [a for a in audits if a is not None]

    engine_results = await run_selected_engines(
        db, ctx.organization_id, investigation_id, audits, payload.domains
    )
    kg_summary = knowledge_graph_service.build_for_investigation(
        db, ctx.organization_id, investigation_id, audits
    )
    return {
        "investigation_id": investigation_id,
        "engines_executed": engine_results,
        "knowledge_graph": kg_summary,
    }


@router.get("/api/investigations/{investigation_id}/domain-results")
def get_domain_results(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    inv = db.query(Investigation).filter(Investigation.id == investigation_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    if inv.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    runs = (
        db.query(DomainEngineRun)
        .filter(DomainEngineRun.investigation_id == investigation_id, DomainEngineRun.organization_id == ctx.organization_id)
        .order_by(DomainEngineRun.executed_at.desc())
        .all()
    )
    return [
        {
            "id": r.id,
            "engine_name": r.engine_name,
            "status": r.status,
            "findings_count": r.findings_count,
            "summary": r.summary_json,
            "executed_at": r.executed_at,
        }
        for r in runs
    ]


@router.get("/api/investigations/{investigation_id}/financial-analysis")
def get_financial_analysis(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(FinancialFinding)
        .filter(FinancialFinding.investigation_id == investigation_id, FinancialFinding.organization_id == ctx.organization_id)
        .all()
    )
    return [
        {
            "id": r.id,
            "investigation_id": r.investigation_id,
            "finding_type": r.finding_type,
            "financial_item": r.financial_item,
            "reported_value": r.reported_value,
            "expected_value": r.expected_value,
            "difference": r.difference,
            "currency": r.currency,
            "calculation_method": r.calculation_method,
            "page_number": r.page_number,
            "source_page": r.page_number,
            "document_filename": r.document_filename,
            "source_document": r.document_filename,
            "uncertainty_note": r.uncertainty_note,
            "recommended_review": r.recommended_review,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.get("/api/investigations/{investigation_id}/contract-analysis")
def get_contract_analysis(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    clauses = (
        db.query(ContractClause)
        .filter(ContractClause.investigation_id == investigation_id, ContractClause.organization_id == ctx.organization_id)
        .all()
    )
    obligations = (
        db.query(ContractObligation)
        .filter(ContractObligation.investigation_id == investigation_id, ContractObligation.organization_id == ctx.organization_id)
        .all()
    )
    latest_run = (
        db.query(DomainEngineRun)
        .filter(
            DomainEngineRun.investigation_id == investigation_id,
            DomainEngineRun.organization_id == ctx.organization_id,
            DomainEngineRun.engine_name == "LegalComplianceEngine",
        )
        .order_by(DomainEngineRun.executed_at.desc())
        .first()
    )
    summary = (latest_run.summary_json or {}) if latest_run else {}
    compliance_checks = list(summary.get("compliance_checks") or [])
    located_count = sum(1 for c in compliance_checks if "located" in str(c.get("status", "")).lower() and "not located" not in str(c.get("status", "")).lower())
    not_located_count = sum(1 for c in compliance_checks if "not located" in str(c.get("status", "")).lower())
    needs_review_count = max(0, len(compliance_checks) - located_count - not_located_count)
    return {
        "disclaimer": summary.get("disclaimer") or "Document analysis only; does not constitute authoritative legal advice.",
        "run_status": latest_run.status if latest_run else None,
        "executed_at": latest_run.executed_at if latest_run else None,
        "clauses_count": len(clauses),
        "obligations_count": len(obligations),
        "compliance_checks": compliance_checks,
        "compliance_summary": {
            "total_checks": len(compliance_checks),
            "located_count": located_count,
            "not_located_count": not_located_count,
            "needs_review_count": needs_review_count,
        },
        "clauses": [
            {
                "id": c.id,
                "clause_type": c.clause_type,
                "title": c.title,
                "excerpt": c.excerpt,
                "page_number": c.page_number,
                "document_filename": c.document_filename,
                "parties": c.parties,
                "effective_date": c.effective_date,
                "expiration_date": c.expiration_date,
                "governing_law": c.governing_law,
            }
            for c in clauses
        ],
        "obligations": [
            {
                "id": o.id,
                "description": o.description,
                "responsible_party": o.responsible_party,
                "deadline_or_trigger": o.deadline_or_trigger,
                "source_clause": o.source_clause,
                "page_number": o.page_number,
                "document_filename": o.document_filename,
                "status": o.status,
            }
            for o in obligations
        ],
    }


@router.get("/api/investigations/{investigation_id}/research-analysis")
def get_research_analysis(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    claims = (
        db.query(ResearchClaim)
        .filter(ResearchClaim.investigation_id == investigation_id, ResearchClaim.organization_id == ctx.organization_id)
        .all()
    )
    citations = (
        db.query(CitationVerification)
        .filter(CitationVerification.investigation_id == investigation_id, CitationVerification.organization_id == ctx.organization_id)
        .all()
    )
    latest_run = (
        db.query(DomainEngineRun)
        .filter(
            DomainEngineRun.investigation_id == investigation_id,
            DomainEngineRun.organization_id == ctx.organization_id,
            DomainEngineRun.engine_name == "ResearchVerificationEngine",
        )
        .order_by(DomainEngineRun.executed_at.desc())
        .first()
    )
    summary = (latest_run.summary_json or {}) if latest_run else {}
    return {
        "run_status": latest_run.status if latest_run else None,
        "executed_at": latest_run.executed_at if latest_run else None,
        "research_claims_count": len(claims),
        "citations_checked": len(citations),
        "note": summary.get("note") or "Metadata matching does not prove that a cited source supports the surrounding claim.",
        "research_claims": [
            {
                "id": c.id,
                "claim_type": c.claim_type,
                "text": c.text,
                "sample_size_value": c.sample_size_value,
                "statistical_check_status": c.statistical_check_status,
                "page_number": c.page_number,
                "document_filename": c.document_filename,
            }
            for c in claims
        ],
        "citations": [
            {
                "id": ct.id,
                "doi": ct.doi,
                "title": ct.title,
                "authors": ct.authors,
                "publication_year": ct.publication_year,
                "venue": ct.venue,
                "status": ct.status,
                "note": ct.note,
                "page_number": ct.page_number,
            }
            for ct in citations
        ],
    }


# --- KNOWLEDGE GRAPH ---


@router.get("/api/knowledge-graph/entities")
def list_kg_entities(
    entity_type: Optional[str] = None,
    q: Optional[str] = None,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    query = db.query(KnowledgeEntity).filter(KnowledgeEntity.organization_id == ctx.organization_id)
    if entity_type and entity_type != "all":
        query = query.filter(KnowledgeEntity.entity_type == entity_type)
    if q:
        query = query.filter(KnowledgeEntity.name.ilike(f"%{q.strip()}%"))
    rows = query.limit(100).all()
    return [
        {
            "id": e.id,
            "investigation_id": e.investigation_id,
            "entity_type": e.entity_type,
            "name": e.name,
            "source_documents": e.source_documents,
        }
        for e in rows
    ]


@router.get("/api/knowledge-graph/relationships")
def list_kg_relationships(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(KnowledgeRelationship)
        .filter(KnowledgeRelationship.organization_id == ctx.organization_id)
        .limit(150)
        .all()
    )
    return [
        {
            "id": r.id,
            "investigation_id": r.investigation_id,
            "source_entity_id": r.source_entity_id,
            "target_entity_id": r.target_entity_id,
            "relationship_type": r.relationship_type,
            "confidence": r.confidence,
            "is_possible_match": r.is_possible_match,
            "evidence_reference": r.evidence_reference,
        }
        for r in rows
    ]


@router.get("/api/knowledge-graph/investigations/{investigation_id}")
def get_investigation_kg(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    entities = (
        db.query(KnowledgeEntity)
        .filter(KnowledgeEntity.investigation_id == investigation_id, KnowledgeEntity.organization_id == ctx.organization_id)
        .all()
    )
    rels = (
        db.query(KnowledgeRelationship)
        .filter(KnowledgeRelationship.investigation_id == investigation_id, KnowledgeRelationship.organization_id == ctx.organization_id)
        .all()
    )
    return {
        "investigation_id": investigation_id,
        "entities": [
            {
                "id": e.id,
                "entity_type": e.entity_type,
                "name": e.name,
                "source_documents": e.source_documents,
            }
            for e in entities
        ],
        "relationships": [
            {
                "id": r.id,
                "source_entity_id": r.source_entity_id,
                "target_entity_id": r.target_entity_id,
                "relationship_type": r.relationship_type,
                "confidence": r.confidence,
                "is_possible_match": r.is_possible_match,
                "evidence_reference": r.evidence_reference,
            }
            for r in rels
        ],
    }


# --- EXTERNAL EVIDENCE ---


@router.post("/api/claims/{claim_id}/external-verify")
async def external_verify_claim(
    claim_id: str,
    payload: ExternalVerifyIn,
    ctx: AuthContext = Depends(require_permission("run_audit")),
    db: Session = Depends(get_db),
):
    claim = db.query(Claim).filter(Claim.id == claim_id).first()
    if not claim:
        raise HTTPException(status_code=404, detail="Claim not found.")
    audit = db.query(Audit).filter(Audit.id == claim.audit_id).first()
    if not audit or audit.organization_id != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")

    rec = await external_evidence_service.verify_claim(db, ctx.organization_id, claim, payload.source_category)
    return {
        "id": rec.id,
        "claim_id": rec.claim_id,
        "source_category": rec.source_category,
        "source_name": rec.source_name,
        "source_url": rec.source_url,
        "publication_date": rec.publication_date,
        "retrieved_at": rec.retrieved_at,
        "freshness_status": rec.freshness_status,
        "nli_relationship": rec.nli_relationship,
        "authority_note": rec.authority_note,
        "verification_status": rec.verification_status,
    }


# --- BENCHMARK LAB ---


@router.get("/api/benchmarks/datasets")
def get_benchmark_datasets(ctx: AuthContext = Depends(require_permission("view_results"))):
    return domain_benchmark_service.list_datasets()


@router.post("/api/benchmarks/run-domain")
def run_domain_benchmark(
    payload: BenchmarkRunIn,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    run = domain_benchmark_service.run_dataset(db, ctx.organization_id, payload.dataset_key)
    return {
        "id": run.id,
        "dataset_name": run.dataset_name,
        "dataset_version": run.dataset_version,
        "engine_name": run.engine_name,
        "sample_size": run.sample_size,
        "metrics": run.metrics_json,
        "errors": run.errors_json,
        "executed_at": run.executed_at,
    }


@router.get("/api/benchmarks/runs")
def list_benchmark_runs(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(BenchmarkRun)
        .filter(BenchmarkRun.organization_id == ctx.organization_id)
        .order_by(BenchmarkRun.executed_at.desc())
        .limit(30)
        .all()
    )
    return [
        {
            "id": r.id,
            "dataset_name": r.dataset_name,
            "dataset_version": r.dataset_version,
            "engine_name": r.engine_name,
            "model_provider": r.model_provider,
            "model_version": r.model_version,
            "sample_size": r.sample_size,
            "metrics": r.metrics_json,
            "errors": r.errors_json,
            "executed_at": r.executed_at,
        }
        for r in rows
    ]


@router.get("/api/benchmarks/compare")
def compare_benchmark_runs(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    return domain_benchmark_service.compare_runs(db, ctx.organization_id)
