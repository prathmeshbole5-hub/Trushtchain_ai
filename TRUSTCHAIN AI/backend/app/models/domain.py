from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Float, Integer, JSON, String, Text
from app.database.session import Base


def utcnow():
    return datetime.now(timezone.utc)


class DomainClassification(Base):
    __tablename__ = "domain_classifications"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    audit_id = Column(String(36), nullable=False, index=True)
    detected_domains = Column(JSON, default=list)
    selected_domains = Column(JSON, default=list)
    confidence_scores = Column(JSON, default=dict)
    confirmed_by_user = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class DomainEngineRun(Base):
    __tablename__ = "domain_engine_runs"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    engine_name = Column(String(64), nullable=False)
    status = Column(String(32), default="completed", nullable=False)
    findings_count = Column(Integer, default=0, nullable=False)
    summary_json = Column(JSON, default=dict)
    executed_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class FinancialFinding(Base):
    __tablename__ = "financial_findings"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    audit_id = Column(String(36), nullable=False, index=True)
    finding_type = Column(String(64), nullable=False)  # arithmetic_check | budget_variance | cross_doc_financial | anomaly
    financial_item = Column(String(256), nullable=False)
    reported_value = Column(String(128), nullable=False)
    expected_value = Column(String(128), nullable=True)
    difference = Column(String(128), nullable=True)
    currency = Column(String(32), nullable=True)
    reporting_period = Column(String(64), nullable=True)
    calculation_method = Column(Text, nullable=False)
    page_number = Column(Integer, nullable=True)
    document_filename = Column(String(512), nullable=False)
    uncertainty_note = Column(Text, nullable=True)
    recommended_review = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ContractClause(Base):
    __tablename__ = "contract_clauses"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    audit_id = Column(String(36), nullable=False, index=True)
    clause_type = Column(String(64), nullable=False)
    title = Column(String(256), nullable=False)
    excerpt = Column(Text, nullable=False)
    page_number = Column(Integer, nullable=True)
    document_filename = Column(String(512), nullable=False)
    parties = Column(JSON, default=list)
    effective_date = Column(String(64), nullable=True)
    expiration_date = Column(String(64), nullable=True)
    governing_law = Column(String(128), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ContractObligation(Base):
    __tablename__ = "contract_obligations"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    audit_id = Column(String(36), nullable=False, index=True)
    description = Column(Text, nullable=False)
    responsible_party = Column(String(256), nullable=False)
    deadline_or_trigger = Column(String(256), nullable=False, default="Not specified in document")
    source_clause = Column(String(128), nullable=False)
    page_number = Column(Integer, nullable=True)
    document_filename = Column(String(512), nullable=False)
    status = Column(String(64), default="Extracted — Needs Review", nullable=False)
    review_notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ResearchClaim(Base):
    __tablename__ = "research_claims"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    audit_id = Column(String(36), nullable=False, index=True)
    claim_type = Column(String(64), nullable=False)  # hypothesis | methodology | sample_size | statistical_result | conclusion | limitation
    text = Column(Text, nullable=False)
    sample_size_value = Column(Integer, nullable=True)
    statistical_check_status = Column(String(128), nullable=True)
    page_number = Column(Integer, nullable=True)
    document_filename = Column(String(512), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class CitationVerification(Base):
    __tablename__ = "citation_verifications"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    audit_id = Column(String(36), nullable=False, index=True)
    citation_text = Column(Text, nullable=False)
    doi = Column(String(128), nullable=True)
    title = Column(String(512), nullable=True)
    authors = Column(JSON, default=list)
    publication_year = Column(String(16), nullable=True)
    venue = Column(String(256), nullable=True)
    status = Column(String(64), default="Not checked", nullable=False)
    note = Column(Text, nullable=True)
    page_number = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class KnowledgeEntity(Base):
    __tablename__ = "knowledge_entities"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    entity_type = Column(String(64), nullable=False, index=True)
    name = Column(String(256), nullable=False)
    normalized_name = Column(String(256), nullable=False, index=True)
    source_documents = Column(JSON, default=list)
    metadata_json = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class KnowledgeRelationship(Base):
    __tablename__ = "knowledge_relationships"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    investigation_id = Column(String(36), nullable=False, index=True)
    source_entity_id = Column(String(64), nullable=False, index=True)
    target_entity_id = Column(String(64), nullable=False, index=True)
    relationship_type = Column(String(64), nullable=False)
    confidence = Column(Float, default=1.0, nullable=False)
    is_possible_match = Column(Boolean, default=False, nullable=False)
    evidence_reference = Column(String(256), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ExternalEvidenceRecord(Base):
    __tablename__ = "external_evidence_records"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    claim_id = Column(String(64), nullable=False, index=True)
    audit_id = Column(String(36), nullable=False, index=True)
    source_category = Column(String(64), nullable=False)
    source_name = Column(String(512), nullable=False)
    source_url = Column(String(1024), nullable=True)
    publication_date = Column(String(64), nullable=True)
    retrieved_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    freshness_status = Column(String(64), default="Publication date unknown", nullable=False)
    nli_relationship = Column(String(64), nullable=True)
    authority_note = Column(Text, nullable=True)
    excerpt = Column(Text, nullable=True)
    verification_status = Column(String(64), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class BenchmarkRun(Base):
    __tablename__ = "benchmark_runs"

    id = Column(String(64), primary_key=True, index=True)
    organization_id = Column(String(36), nullable=False, index=True)
    dataset_name = Column(String(128), nullable=False)
    dataset_version = Column(String(32), nullable=False)
    engine_name = Column(String(64), nullable=False)
    model_provider = Column(String(64), nullable=False)
    model_version = Column(String(64), nullable=False)
    sample_size = Column(Integer, nullable=False)
    metrics_json = Column(JSON, default=dict)
    errors_json = Column(JSON, default=list)
    executed_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
