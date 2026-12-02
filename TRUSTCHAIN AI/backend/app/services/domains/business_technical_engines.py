from sqlalchemy.orm import Session
from app.models.audit import Audit, Claim
from app.services.domains.domain_base import DomainAnalysisOutput, DomainEngineBase


class BusinessIntelligenceEngine(DomainEngineBase):
    domain_key = "business_operations"
    engine_name = "BusinessIntelligenceEngine"
    description = "Evaluates operational KPIs, capacity claims, milestones, and vendor deliverables."
    supported_document_types = ["Business proposals", "Operational reports", "Project plans"]

    async def analyze(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        audits: list[Audit],
    ) -> DomainAnalysisOutput:
        findings = []
        for a in audits:
            claims = db.query(Claim).filter(Claim.audit_id == a.id, Claim.category.in_(("Operational", "Performance"))).all()
            for c in claims:
                findings.append(
                    {
                        "audit_id": a.id,
                        "document": a.document_filename,
                        "claim_code": c.claim_code,
                        "category": c.category,
                        "text": c.text,
                        "page_number": c.page_number,
                        "status": c.status,
                    }
                )
        return DomainAnalysisOutput(
            engine_name=self.engine_name,
            domain_key=self.domain_key,
            findings_count=len(findings),
            summary={"operational_claims_reviewed": len(findings)},
            findings=findings,
        )


class TechnicalVerificationEngine(DomainEngineBase):
    domain_key = "technical_engineering"
    engine_name = "TechnicalVerificationEngine"
    description = "Evaluates technical architecture, security protocols, latency/uptime SLAs, and infrastructure specs."
    supported_document_types = ["Technical feasibility reports", "Architecture specs", "Security whitepapers"]

    async def analyze(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        audits: list[Audit],
    ) -> DomainAnalysisOutput:
        findings = []
        for a in audits:
            claims = db.query(Claim).filter(Claim.audit_id == a.id, Claim.category == "Technical").all()
            for c in claims:
                findings.append(
                    {
                        "audit_id": a.id,
                        "document": a.document_filename,
                        "claim_code": c.claim_code,
                        "text": c.text,
                        "page_number": c.page_number,
                        "status": c.status,
                    }
                )
        return DomainAnalysisOutput(
            engine_name=self.engine_name,
            domain_key=self.domain_key,
            findings_count=len(findings),
            summary={"technical_claims_reviewed": len(findings)},
            findings=findings,
        )


business_intelligence_engine = BusinessIntelligenceEngine()
technical_verification_engine = TechnicalVerificationEngine()
