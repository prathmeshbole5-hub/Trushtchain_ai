from typing import Any
from sqlalchemy.orm import Session
from app.models.audit import Audit, Claim, DocumentChunk, Evidence
from app.models.investigation import InvestigationFinding
from app.models.orchestrator import AgentFinding
from app.services.agents.base_agent import (
    AgentFindingContract,
    AgentOutputContract,
    BaseAgent,
    sanitize_untrusted_text,
)
from app.services.domains.financial_engine import financial_engine
from app.services.domains.legal_compliance_engine import legal_compliance_engine
from app.services.domains.research_verification_engine import research_verification_engine
from app.services.risk_review_service import risk_review_service


class FinancialAgent(BaseAgent):
    agent_id = "financial_agent"
    name = "Financial Intelligence Agent"
    description = "Audits financial figures, arithmetic, and budget variances."
    supported_domains = ["financial"]
    capabilities = ["financial_calculation", "document_retrieval", "evidence_retrieval"]

    async def execute(self, db: Session, organization_id: str, investigation_id: str, task_id: str, audits: list[Audit], prior_context: dict[str, Any]) -> AgentOutputContract:
        self.assert_tool_permission("financial_calculation")
        out = await financial_engine.analyze(db, organization_id, investigation_id, audits)
        findings = [
            AgentFindingContract(
                finding_code=f"FIN-AG-{i+1:02d}",
                category="Financial",
                description=sanitize_untrusted_text(f"{f['financial_item']}: reported {f['reported_value']} (expected {f.get('expected_value') or 'N/A'}, diff {f.get('difference') or '0'})"),
                document_references=[f["document_filename"]],
                evidence_references=[f"p.{f.get('page_number') or '?'}"],
                verification_status="Pending verification",
                confidence=0.72,
                uncertainty=f.get("calculation_method", ""),
                recommended_action=f.get("recommended_review", "Review financial ledger."),
            )
            for i, f in enumerate(out.findings[:10])
        ]
        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=f"Financial Agent analyzed {len(audits)} document(s) and produced {len(findings)} finding(s).",
            findings=findings,
            document_references=[a.document_filename for a in audits],
            confidence=0.72,
            uncertainty="Requires independent ledger verification.",
            limitations="Automated arithmetic & variance extraction only.",
        )


class LegalAgent(BaseAgent):
    agent_id = "legal_agent"
    name = "Legal & Compliance Agent"
    description = "Extracts contractual obligations, clauses, and compliance rule coverage."
    supported_domains = ["legal_compliance"]
    capabilities = ["clause_extraction", "compliance_rule_check", "document_retrieval"]

    async def execute(self, db: Session, organization_id: str, investigation_id: str, task_id: str, audits: list[Audit], prior_context: dict[str, Any]) -> AgentOutputContract:
        self.assert_tool_permission("clause_extraction")
        out = await legal_compliance_engine.analyze(db, organization_id, investigation_id, audits)
        findings = [
            AgentFindingContract(
                finding_code=f"LEG-AG-{i+1:02d}",
                category="Legal & Compliance",
                description=sanitize_untrusted_text(f"Obligation ({f['responsible_party']}): {f['description']} [Deadline: {f['deadline_or_trigger']}]"),
                document_references=[f["document_filename"]],
                evidence_references=[f"p.{f.get('page_number') or '?'}"],
                verification_status="Pending verification",
                confidence=0.68,
                uncertainty="Not authoritative legal advice.",
                recommended_action="Review with legal counsel.",
            )
            for i, f in enumerate(out.findings[:10])
        ]
        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=f"Legal Agent extracted {len(findings)} contractual obligation(s).",
            findings=findings,
            document_references=[a.document_filename for a in audits],
            confidence=0.68,
            limitations="Document analysis only; not legal advice.",
        )


class ResearchAgent(BaseAgent):
    agent_id = "research_agent"
    name = "Research Verification Agent"
    description = "Evaluates research hypotheses, statistical ratios, and DOI citations."
    supported_domains = ["scientific_research"]
    capabilities = ["research_extraction", "citation_verification", "crossref_lookup"]

    async def execute(self, db: Session, organization_id: str, investigation_id: str, task_id: str, audits: list[Audit], prior_context: dict[str, Any]) -> AgentOutputContract:
        self.assert_tool_permission("research_extraction")
        out = await research_verification_engine.analyze(db, organization_id, investigation_id, audits)
        findings = [
            AgentFindingContract(
                finding_code=f"RES-AG-{i+1:02d}",
                category="Scientific Research",
                description=sanitize_untrusted_text(f"[{f['claim_type']}] {f['text'][:220]}"),
                document_references=[f["document_filename"]],
                evidence_references=[f"p.{f.get('page_number') or '?'}"],
                verification_status="Pending verification",
                confidence=0.70,
                uncertainty=f.get("statistical_check_status") or "Requires primary dataset check.",
                recommended_action="Verify methodology and raw data.",
            )
            for i, f in enumerate(out.findings[:10])
        ]
        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=f"Research Agent evaluated {len(findings)} research claim(s).",
            findings=findings,
            document_references=[a.document_filename for a in audits],
            confidence=0.70,
            limitations="DOI metadata match does not verify claim support.",
        )


class EvidenceAgent(BaseAgent):
    agent_id = "evidence_agent"
    name = "Evidence Retrieval Agent"
    description = "Retrieves supporting/contradicting chunks and flags insufficient evidence."
    supported_domains = ["financial", "legal_compliance", "scientific_research", "business_operations", "technical_engineering"]
    capabilities = ["semantic_retrieval", "source_verification", "provenance_lookup"]

    async def execute(self, db: Session, organization_id: str, investigation_id: str, task_id: str, audits: list[Audit], prior_context: dict[str, Any]) -> AgentOutputContract:
        self.assert_tool_permission("semantic_retrieval")
        audit_ids = [a.id for a in audits]
        claims = db.query(Claim).filter(Claim.audit_id.in_(audit_ids)).all() if audit_ids else []
        ev_items = db.query(Evidence).filter(Evidence.audit_id.in_(audit_ids)).all() if audit_ids else []
        unverified = [c for c in claims if c.status in ("Unverified", "Needs review")]

        findings = [
            AgentFindingContract(
                finding_code=f"EVD-AG-{i+1:02d}",
                category="Evidence Coverage",
                description=sanitize_untrusted_text(f"Claim {c.claim_code} ({c.status}): {c.text[:180]}"),
                document_references=[c.audit_id],
                evidence_references=[f"p.{c.page_number or '?'}"],
                verification_status="Insufficient evidence" if c.status == "Unverified" else "Partially supported",
                confidence=0.65,
                recommended_action="Supply primary supporting documentation.",
            )
            for i, c in enumerate(unverified[:8])
        ]
        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=f"Evidence Agent inspected {len(claims)} claims and {len(ev_items)} evidence matches; {len(unverified)} need additional evidence.",
            findings=findings,
            supporting_claim_ids=[c.id for c in claims[:15]],
            evidence_ids=[e.id for e in ev_items[:15]],
            document_references=[a.document_filename for a in audits],
            confidence=0.65,
        )


class ContradictionAgent(BaseAgent):
    agent_id = "contradiction_agent"
    name = "Contradiction Detection Agent"
    description = "Identifies cross-document discrepancies and inter-agent conflicts."
    supported_domains = ["financial", "legal_compliance", "scientific_research", "business_operations", "technical_engineering"]
    capabilities = ["cross_doc_comparison", "nli_verification", "evidence_retrieval"]

    async def execute(self, db: Session, organization_id: str, investigation_id: str, task_id: str, audits: list[Audit], prior_context: dict[str, Any]) -> AgentOutputContract:
        self.assert_tool_permission("cross_doc_comparison")
        inv_findings = (
            db.query(InvestigationFinding)
            .filter(
                InvestigationFinding.investigation_id == investigation_id,
                InvestigationFinding.finding_type == "cross_doc_contradiction",
            )
            .all()
        )
        findings = [
            AgentFindingContract(
                finding_code=f"CON-AG-{i+1:02d}",
                category="Contradiction",
                description=sanitize_untrusted_text(f"{f.title}: {f.description}"),
                document_references=f.related_documents or [],
                evidence_references=f.related_claims or [],
                verification_status="Contradicted by evidence",
                confidence=0.78,
                uncertainty="Does not auto-select which conflicting claim is true.",
                recommended_action="Reconcile conflicting figures with document owners.",
            )
            for i, f in enumerate(inv_findings[:10])
        ]
        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=f"Contradiction Agent surfaced {len(findings)} cross-document conflict(s).",
            findings=findings,
            document_references=[a.document_filename for a in audits],
            confidence=0.78,
        )


class RiskAgent(BaseAgent):
    agent_id = "risk_agent"
    name = "Risk Intelligence Agent"
    description = "Prioritizes findings using TrustChain's transparent multi-factor risk framework."
    supported_domains = ["financial", "legal_compliance", "scientific_research", "business_operations", "technical_engineering"]
    capabilities = ["risk_scoring", "finding_retrieval"]

    async def execute(self, db: Session, organization_id: str, investigation_id: str, task_id: str, audits: list[Audit], prior_context: dict[str, Any]) -> AgentOutputContract:
        self.assert_tool_permission("risk_scoring")
        risk_summary = risk_review_service.get_risk_summary(db, investigation_id)
        high_items = [
            f for f in risk_summary.get("prioritized_findings", [])
            if f["risk_category"] in ("Critical", "High")
        ]
        findings = [
            AgentFindingContract(
                finding_code=f"RSK-AG-{i+1:02d}",
                category=f"Risk ({f['risk_category']})",
                description=sanitize_untrusted_text(f"[{f['finding_code']}] {f['title']} (Score {f['risk_score']}/100)"),
                document_references=f.get("related_documents") or [],
                verification_status="Pending verification",
                confidence=0.80,
                uncertainty=f.get("risk_rationale") or "",
                recommended_action="Prioritize for human reviewer sign-off.",
            )
            for i, f in enumerate(high_items[:8])
        ]
        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=f"Risk Agent prioritized {len(high_items)} Critical/High risk finding(s).",
            findings=findings,
            confidence=0.80,
        )


class ReportAgent(BaseAgent):
    agent_id = "report_agent"
    name = "Report Synthesis Agent"
    description = "Consolidates verified findings, unresolved disagreements, and limitations into a draft report."
    supported_domains = ["financial", "legal_compliance", "scientific_research", "business_operations", "technical_engineering"]
    capabilities = ["readonly_finding_retrieval", "report_synthesis"]

    async def execute(self, db: Session, organization_id: str, investigation_id: str, task_id: str, audits: list[Audit], prior_context: dict[str, Any]) -> AgentOutputContract:
        self.assert_tool_permission("readonly_finding_retrieval")
        all_f = db.query(AgentFinding).filter(AgentFinding.investigation_id == investigation_id).all()
        verified_cnt = sum(1 for f in all_f if f.verification_status == "Verified by evidence")
        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=f"Report Synthesis Agent consolidated {len(all_f)} agent finding(s) ({verified_cnt} independently verified). Final approval requires explicit human action.",
            findings=[],
            document_references=[a.document_filename for a in audits],
            confidence=0.75,
            limitations="Draft synthesis only; unverified assertions remain marked pending.",
        )


AGENT_REGISTRY: dict[str, BaseAgent] = {
    "financial_agent": FinancialAgent(),
    "legal_agent": LegalAgent(),
    "research_agent": ResearchAgent(),
    "evidence_agent": EvidenceAgent(),
    "contradiction_agent": ContradictionAgent(),
    "risk_agent": RiskAgent(),
    "report_agent": ReportAgent(),
}


def list_agents_metadata() -> list[dict[str, Any]]:
    return [
        {
            "agent_id": ag.agent_id,
            "name": ag.name,
            "description": ag.description,
            "supported_domains": ag.supported_domains,
            "capabilities": ag.capabilities,
        }
        for ag in AGENT_REGISTRY.values()
    ]
