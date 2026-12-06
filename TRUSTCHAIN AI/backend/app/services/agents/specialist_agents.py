from typing import Any
from sqlalchemy.orm import Session
from app.models.audit import Audit, AuditIssue, Claim, DocumentChunk, Evidence
from app.models.investigation import InvestigationFinding
from app.models.orchestrator import AgentDisagreement, AgentFinding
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
        completed_audits = [a for a in audits if a.processing_status == "completed"]
        if not completed_audits:
            raise RuntimeError("Financial Agent precondition failed: no completed extracted documents are available.")

        out = await financial_engine.analyze(db, organization_id, investigation_id, completed_audits)
        if out.summary.get("precondition_failed"):
            warn_list = out.summary.get("warnings") or ["Document chunks unavailable for financial analysis."]
            raise RuntimeError("; ".join(str(w) for w in warn_list))

        findings = [
            AgentFindingContract(
                finding_code=f"FIN-AG-{i+1:02d}",
                category="Financial",
                description=sanitize_untrusted_text(f"{f['financial_item']}: reported {f['reported_value']} (expected {f.get('expected_value') or 'N/A'}, diff {f.get('difference') or '0'})"),
                document_references=[f["document_filename"]],
                evidence_references=[f"p.{f.get('page_number') or f.get('source_page') or '?'}"],
                verification_status="Pending verification",
                confidence=0.78 if f.get("finding_type") == "arithmetic_check" else 0.72,
                uncertainty=f.get("calculation_method", ""),
                recommended_action=f.get("recommended_review", "Review financial ledger."),
            )
            for i, f in enumerate(out.findings[:10])
        ]
        if not findings:
            for i, chk in enumerate((out.summary.get("arithmetic_checks") or [])[:5]):
                findings.append(
                    AgentFindingContract(
                        finding_code=f"FIN-AG-{i+1:02d}",
                        category="Financial",
                        description=sanitize_untrusted_text(
                            f"Arithmetic check {chk.get('check_name')}: status={chk.get('status')}, "
                            f"reported={chk.get('reported_value')}, expected={chk.get('expected_value')}, diff={chk.get('difference')}"
                        ),
                        document_references=[chk.get("source_document") or completed_audits[0].document_filename],
                        evidence_references=[f"p.{chk.get('source_page') or '?'}"],
                        verification_status="Partially supported",
                        confidence=0.82 if chk.get("status") == "verified" else 0.65,
                        uncertainty="Derived from extracted numeric table/line items.",
                        recommended_action="Confirm totals against source ledger.",
                    )
                )
        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=f"Financial Agent analyzed {len(completed_audits)} document(s) and produced {len(findings)} finding(s).",
            findings=findings,
            document_references=[a.document_filename for a in completed_audits],
            confidence=0.75 if findings else 0.60,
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
        completed_audits = [a for a in audits if a.processing_status == "completed"]
        if not completed_audits:
            raise RuntimeError("Legal Agent precondition failed: no completed extracted documents are available.")

        out = await legal_compliance_engine.analyze(db, organization_id, investigation_id, completed_audits)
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
            for i, f in enumerate(out.findings[:8])
        ]
        # Surface missing compliance clauses as actionable Legal & Compliance findings
        missing_rules = [
            chk for chk in (out.summary.get("compliance_checks") or [])
            if chk.get("status") != "Evidence Located"
        ]
        for idx, mr in enumerate(missing_rules[:6]):
            findings.append(
                AgentFindingContract(
                    finding_code=f"LEG-CMP-{idx+1:02d}",
                    category="Legal & Compliance",
                    description=sanitize_untrusted_text(
                        f"[{mr.get('rule_id')}] Missing governance control in {mr.get('document')}: {mr.get('description')} (Severity: {mr.get('severity')})"
                    ),
                    document_references=[mr.get("document") or completed_audits[0].document_filename],
                    evidence_references=[mr.get("rule_id") or "Compliance Rule"],
                    verification_status="Insufficient evidence",
                    confidence=0.72,
                    uncertainty="Keyword absence in extracted text does not guarantee external addendum absence.",
                    recommended_action=f"Verify {mr.get('rule_id')} coverage with legal counsel.",
                )
            )
        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=f"Legal Agent extracted {len(out.findings)} obligation(s) and flagged {len(missing_rules)} compliance rule gap(s).",
            findings=findings,
            document_references=[a.document_filename for a in completed_audits],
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
        completed_audits = [a for a in audits if a.processing_status == "completed"]
        if not completed_audits:
            raise RuntimeError("Research Agent precondition failed: no completed extracted documents are available.")

        out = await research_verification_engine.analyze(db, organization_id, investigation_id, completed_audits)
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
            document_references=[a.document_filename for a in completed_audits],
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
        completed_audits = [a for a in audits if a.processing_status == "completed"]
        if not completed_audits:
            raise RuntimeError("Evidence Agent precondition failed: no completed extracted documents are available.")

        audit_ids = [a.id for a in completed_audits]
        fname_by_audit = {a.id: a.document_filename for a in completed_audits}
        claims = db.query(Claim).filter(Claim.audit_id.in_(audit_ids)).all()
        ev_items = db.query(Evidence).filter(Evidence.audit_id.in_(audit_ids)).all()
        unverified = [c for c in claims if c.status in ("Unverified", "Needs review", "Insufficient evidence")]
        supported_ev = [e for e in ev_items if e.relationship_type == "Supporting" or e.nli_label == "Entailment"]

        findings: list[AgentFindingContract] = []
        for i, c in enumerate(unverified[:6]):
            findings.append(
                AgentFindingContract(
                    finding_code=f"EVD-GAP-{i+1:02d}",
                    category="Evidence Coverage",
                    description=sanitize_untrusted_text(f"Claim {c.claim_code} ({c.status}): {c.text[:180]}"),
                    document_references=[fname_by_audit.get(c.audit_id, c.audit_id)],
                    evidence_references=[f"p.{c.page_number or '?'}"],
                    verification_status="Insufficient evidence" if c.status in ("Unverified", "Insufficient evidence") else "Partially supported",
                    confidence=0.65,
                    recommended_action="Supply primary supporting documentation.",
                )
            )
        for i, ev in enumerate(supported_ev[:4]):
            doc_name = fname_by_audit.get(ev.audit_id, ev.source_document or ev.audit_id)
            findings.append(
                AgentFindingContract(
                    finding_code=f"EVD-SUP-{i+1:02d}",
                    category="Evidence Coverage",
                    description=sanitize_untrusted_text(f"Supporting excerpt ({ev.nli_label}, hybrid={ev.hybrid_score or 0:.2f}): {ev.evidence_text[:170]}"),
                    document_references=[doc_name],
                    evidence_references=[f"p.{ev.page_number or '?'}"],
                    verification_status="Partially supported",
                    confidence=0.74,
                    recommended_action="Confirm provenance match against primary source.",
                )
            )
        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=f"Evidence Agent inspected {len(claims)} claims and {len(ev_items)} evidence matches; {len(supported_ev)} supporting and {len(unverified)} need additional evidence.",
            findings=findings,
            supporting_claim_ids=[c.id for c in claims[:15]],
            evidence_ids=[e.id for e in ev_items[:15]],
            document_references=[a.document_filename for a in completed_audits],
            confidence=0.68,
        )


class ContradictionAgent(BaseAgent):
    agent_id = "contradiction_agent"
    name = "Contradiction Detection Agent"
    description = "Identifies cross-document discrepancies and inter-agent conflicts."
    supported_domains = ["financial", "legal_compliance", "scientific_research", "business_operations", "technical_engineering"]
    capabilities = ["cross_doc_comparison", "nli_verification", "evidence_retrieval"]

    async def execute(self, db: Session, organization_id: str, investigation_id: str, task_id: str, audits: list[Audit], prior_context: dict[str, Any]) -> AgentOutputContract:
        self.assert_tool_permission("cross_doc_comparison")
        completed_audits = [a for a in audits if a.processing_status == "completed"]
        if not completed_audits:
            raise RuntimeError("Contradiction Agent precondition failed: no completed extracted documents are available.")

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
                confidence=0.80,
                uncertainty="Does not auto-select which conflicting claim is true.",
                recommended_action="Reconcile conflicting figures with document owners.",
            )
            for i, f in enumerate(inv_findings[:8])
        ]

        # Also include intra-document contradictions flagged by individual audit pipelines
        fname_by_audit = {a.id: a.document_filename for a in completed_audits}
        doc_issues = db.query(AuditIssue).filter(AuditIssue.audit_id.in_(list(fname_by_audit.keys()))).all()
        for idx, iss in enumerate(doc_issues[:4]):
            doc_name = fname_by_audit.get(iss.audit_id, iss.audit_id)
            findings.append(
                AgentFindingContract(
                    finding_code=f"CON-DOC-{idx+1:02d}",
                    category="Contradiction",
                    description=sanitize_untrusted_text(f"[{doc_name}] {iss.title}: {iss.description}"),
                    document_references=[doc_name],
                    evidence_references=iss.related_claims or [],
                    verification_status="Contradicted by evidence",
                    confidence=0.76,
                    uncertainty="Internal document discrepancy.",
                    recommended_action=iss.what_to_review or "Review internal contradiction across pages.",
                )
            )

        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=f"Contradiction Agent surfaced {len(findings)} cross-document and internal conflict(s).",
            findings=findings,
            document_references=[a.document_filename for a in completed_audits],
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
        prioritized = risk_summary.get("prioritized_findings", [])
        high_items = [
            f for f in prioritized
            if f["risk_category"] in ("Critical", "High")
        ] or prioritized[:5]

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

        # Escalate unresolved agent disagreements into risk queue as well
        unresolved_disagreements = (
            db.query(AgentDisagreement)
            .filter(
                AgentDisagreement.investigation_id == investigation_id,
                AgentDisagreement.status == "Unresolved",
            )
            .all()
        )
        for idx, d in enumerate(unresolved_disagreements[:3]):
            findings.append(
                AgentFindingContract(
                    finding_code=f"RSK-DIS-{idx+1:02d}",
                    category="Risk (High)",
                    description=sanitize_untrusted_text(f"Unresolved agent/evidence disagreement: {d.description}"),
                    document_references=[a.document_filename for a in audits],
                    verification_status="Partially supported",
                    confidence=0.75,
                    uncertainty=d.disagreement_type,
                    recommended_action="Resolve disagreement in orchestrator control panel.",
                )
            )

        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=f"Risk Agent prioritized {len(findings)} risk item(s) across cross-doc findings and agent disagreements.",
            findings=findings,
            document_references=[a.document_filename for a in audits],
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
        all_f = (
            db.query(AgentFinding)
            .filter(
                AgentFinding.investigation_id == investigation_id,
                AgentFinding.organization_id == organization_id,
            )
            .all()
        )
        disagreements = (
            db.query(AgentDisagreement)
            .filter(
                AgentDisagreement.investigation_id == investigation_id,
                AgentDisagreement.organization_id == organization_id,
            )
            .all()
        )
        verified_cnt = sum(1 for f in all_f if f.verification_status == "Verified by evidence")
        contradicted_cnt = sum(1 for f in all_f if f.verification_status == "Contradicted by evidence")
        insufficient_cnt = sum(1 for f in all_f if f.verification_status == "Insufficient evidence")
        unresolved_dis = sum(1 for d in disagreements if d.status == "Unresolved")

        synthesis_text = (
            f"Consolidated orchestration assessment across {len(audits)} document(s): "
            f"{len(all_f)} specialist finding(s) ({verified_cnt} verified by evidence, "
            f"{contradicted_cnt} contradicted, {insufficient_cnt} insufficient evidence), "
            f"{unresolved_dis} unresolved disagreement(s). Human sign-off required before final approval."
        )
        synthesis_finding = AgentFindingContract(
            finding_code="RPT-AG-01",
            category="Consolidated Synthesis",
            description=synthesis_text,
            document_references=[a.document_filename for a in audits],
            evidence_references=[f"Verified={verified_cnt}", f"Contradicted={contradicted_cnt}", f"Disagreements={unresolved_dis}"],
            verification_status="Partially supported",
            confidence=0.78 if all_f else 0.55,
            uncertainty="Synthesis reflects upstream agent & adversarial verifier states.",
            recommended_action="Complete human review of contradicted and unresolved findings before approval.",
        )
        return AgentOutputContract(
            agent_id=self.agent_id,
            task_id=task_id,
            execution_status="completed",
            summary=synthesis_text,
            findings=[synthesis_finding],
            document_references=[a.document_filename for a in audits],
            confidence=0.78,
            limitations="Draft synthesis only; unverified assertions and disagreements require explicit human action.",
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
