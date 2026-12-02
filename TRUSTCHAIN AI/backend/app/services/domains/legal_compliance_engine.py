import re
import uuid
from typing import Any
from sqlalchemy.orm import Session
from app.models.audit import Audit, DocumentChunk
from app.models.domain import ContractClause, ContractObligation
from app.services.domains.domain_base import DomainAnalysisOutput, DomainEngineBase


COMPLIANCE_RULES = [
    {
        "rule_id": "COMP-PRIV-001",
        "description": "Data protection & confidentiality obligations specified",
        "applicable_types": ["Service agreements", "Vendor contracts", "Privacy policies"],
        "required_keywords": ("confidential", "data protection", "privacy", "encryption", "personal data"),
        "severity": "High",
        "version": "1.0",
        "jurisdiction_scope": "General / Cross-Border (Verify local GDPR/DPDP applicability)",
    },
    {
        "rule_id": "COMP-TERM-002",
        "description": "Termination notice and exit terms documented",
        "applicable_types": ["Service agreements", "Vendor contracts", "Procurement contracts"],
        "required_keywords": ("termination", "terminate", "notice period"),
        "severity": "Medium",
        "version": "1.0",
        "jurisdiction_scope": "Commercial Contract Standard",
    },
    {
        "rule_id": "COMP-LIAB-003",
        "description": "Limitation of liability or indemnification clause present",
        "applicable_types": ["Service agreements", "Vendor contracts"],
        "required_keywords": ("liability", "indemnify", "indemnification"),
        "severity": "High",
        "version": "1.0",
        "jurisdiction_scope": "Commercial Contract Standard",
    },
    {
        "rule_id": "COMP-LAW-004",
        "description": "Governing law and dispute resolution jurisdiction specified",
        "applicable_types": ["Service agreements", "Vendor contracts", "Employment agreements"],
        "required_keywords": ("governing law", "jurisdiction", "arbitration", "dispute"),
        "severity": "Medium",
        "version": "1.0",
        "jurisdiction_scope": "Jurisdiction-Specific (Must be verified against local counsel)",
    },
]


class LegalComplianceEngine(DomainEngineBase):
    """
    Contract & Compliance Intelligence Engine:
    - Extracts clauses (parties, dates, payment, SLA, confidentiality, termination, liability, governing law)
    - Extracts structured obligations (never inventing deadlines when unspecified)
    - Evaluates configurable, jurisdiction-scoped compliance rules
    - Provides document analysis, not authoritative legal advice
    """

    domain_key = "legal_compliance"
    engine_name = "LegalComplianceEngine"
    description = "Contract clause & obligation extraction and jurisdiction-scoped compliance rule checks."
    supported_document_types = [
        "Service agreements", "Vendor contracts", "Employment agreements",
        "Procurement contracts", "Privacy policies", "Compliance reports",
    ]

    CLAUSE_TYPES = {
        "Termination": ("termination", "terminate"),
        "Confidentiality & Data Protection": ("confidential", "data protection", "gdpr", "privacy"),
        "Liability & Indemnity": ("liability", "indemnif"),
        "Payment & Fees": ("payment", "invoice", "fee", "compensation"),
        "Service Levels (SLA)": ("service level", "sla", "uptime"),
        "Governing Law & Dispute": ("governing law", "arbitration", "jurisdiction", "dispute"),
    }

    OBLIGATION_PATTERN = re.compile(
        r"(?P<party>(?:The\s+)?(?:Vendor|Provider|Supplier|Client|Company|Contractor|Consultant|Recipient|Party\s+[A-Z]))\s+"
        r"(?:shall|must|agrees\s+to|is\s+obligated\s+to)\s+(?P<action>[^.;]{10,220})",
        re.IGNORECASE,
    )
    DEADLINE_PATTERN = re.compile(
        r"\b(?:within\s+\d+\s+(?:days|business\s+days|months|hours)|by\s+[A-Z][a-z]+\s+\d{1,2},?\s+\d{4}|prior\s+to\s+[^.;,]+)\b",
        re.IGNORECASE,
    )

    async def analyze(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        audits: list[Audit],
    ) -> DomainAnalysisOutput:
        db.query(ContractClause).filter(
            ContractClause.investigation_id == investigation_id,
            ContractClause.organization_id == organization_id,
        ).delete()
        db.query(ContractObligation).filter(
            ContractObligation.investigation_id == investigation_id,
            ContractObligation.organization_id == organization_id,
        ).delete()

        clauses_out: list[dict[str, Any]] = []
        obligations_out: list[dict[str, Any]] = []
        compliance_results: list[dict[str, Any]] = []

        for audit in audits:
            chunks = db.query(DocumentChunk).filter(DocumentChunk.audit_id == audit.id).all()
            full_text = "\n".join(c.text for c in chunks)
            full_lower = full_text.lower()

            parties = list(dict.fromkeys(re.findall(
                r"\b(?:[A-Z][A-Za-z0-9& ]+(?:Inc\.|LLC|Ltd\.|Pvt\.?\s*Ltd\.|Corp\.|Corporation))\b",
                full_text,
            )))[:6]
            eff_match = re.search(r"effective\s+date\s*(?:is|of|:)?\s*([A-Za-z0-9, /\-]+?\d{4})", full_text, re.IGNORECASE)
            exp_match = re.search(r"(?:expiration|expiry|end)\s+date\s*(?:is|of|:)?\s*([A-Za-z0-9, /\-]+?\d{4})", full_text, re.IGNORECASE)
            gov_match = re.search(r"governed\s+by\s+the\s+laws\s+of\s+([A-Za-z ,]+)", full_text, re.IGNORECASE)

            for ch in chunks:
                ch_low = ch.text.lower()
                for ctype, kws in self.CLAUSE_TYPES.items():
                    if any(k in ch_low for k in kws):
                        c_obj = ContractClause(
                            id=str(uuid.uuid4()),
                            organization_id=organization_id,
                            investigation_id=investigation_id,
                            audit_id=audit.id,
                            clause_type=ctype,
                            title=f"{ctype} Clause (p.{ch.page_number or '?'})",
                            excerpt=ch.text[:500],
                            page_number=ch.page_number,
                            document_filename=audit.document_filename,
                            parties=parties,
                            effective_date=eff_match.group(1).strip() if eff_match else None,
                            expiration_date=exp_match.group(1).strip() if exp_match else None,
                            governing_law=gov_match.group(1).strip()[:100] if gov_match else None,
                        )
                        db.add(c_obj)
                        clauses_out.append(
                            {
                                "id": c_obj.id,
                                "clause_type": ctype,
                                "title": c_obj.title,
                                "page_number": ch.page_number,
                                "document_filename": audit.document_filename,
                                "parties": parties,
                                "effective_date": c_obj.effective_date,
                                "expiration_date": c_obj.expiration_date,
                                "governing_law": c_obj.governing_law,
                            }
                        )
                        break

                for m in self.OBLIGATION_PATTERN.finditer(ch.text):
                    action_txt = m.group("action").strip()
                    dl = self.DEADLINE_PATTERN.search(action_txt)
                    deadline_str = dl.group(0).strip() if dl else "Not specified in document"
                    ob_obj = ContractObligation(
                        id=str(uuid.uuid4()),
                        organization_id=organization_id,
                        investigation_id=investigation_id,
                        audit_id=audit.id,
                        description=f"{m.group('party').strip()} shall {action_txt}",
                        responsible_party=m.group("party").strip(),
                        deadline_or_trigger=deadline_str,
                        source_clause=f"Page {ch.page_number or '?'}",
                        page_number=ch.page_number,
                        document_filename=audit.document_filename,
                        status="Extracted — Needs Review",
                    )
                    db.add(ob_obj)
                    obligations_out.append(
                        {
                            "id": ob_obj.id,
                            "description": ob_obj.description,
                            "responsible_party": ob_obj.responsible_party,
                            "deadline_or_trigger": deadline_str,
                            "page_number": ch.page_number,
                            "document_filename": audit.document_filename,
                        }
                    )

            for rule in COMPLIANCE_RULES:
                matched = any(kw in full_lower for kw in rule["required_keywords"])
                compliance_results.append(
                    {
                        "document": audit.document_filename,
                        "rule_id": rule["rule_id"],
                        "description": rule["description"],
                        "severity": rule["severity"],
                        "jurisdiction_scope": rule["jurisdiction_scope"],
                        "status": "Evidence Located" if matched else "Not Located in Document",
                    }
                )

        db.commit()
        return DomainAnalysisOutput(
            engine_name=self.engine_name,
            domain_key=self.domain_key,
            findings_count=len(clauses_out) + len(obligations_out),
            summary={
                "disclaimer": "Automated document analysis only; not authoritative legal advice.",
                "clauses_count": len(clauses_out),
                "obligations_count": len(obligations_out),
                "compliance_checks": compliance_results,
            },
            findings=obligations_out,
        )


legal_compliance_engine = LegalComplianceEngine()
