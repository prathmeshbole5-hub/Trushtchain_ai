import re
from dataclasses import dataclass, field
from typing import Optional
from app.core.llm_provider import llm_provider
from app.services.claim_extraction_service import ExtractedClaimData
from app.services.document_service import StructuredDocument


@dataclass
class MissingInfoData:
    gap_code: str
    title: str
    description: str
    why_it_matters: str
    category: str
    priority: str
    related_claims: list[str] = field(default_factory=list)
    page_context: Optional[str] = None
    availability_note: str = "Not located in the analyzed document."


class MissingInformationService:
    """
    Modular checklist + AI-assisted missing information detector.
    Explicitly states 'Not located in the analyzed document.' rather than claiming absolute absence.
    """

    CHECKLIST = [
        {
            "key": "methodology",
            "title": "Methodology & Data Collection Basis",
            "category": "Methodology",
            "priority": "high",
            "keywords": ("methodology", "method", "approach", "sample size", "dataset", "measurement", "collected from"),
            "description": "Details explaining how metrics, savings, or findings were measured or calculated were not located in the analyzed document.",
            "why_it_matters": "Without an explicit methodology, reviewers cannot independently reproduce or validate reported outcomes.",
        },
        {
            "key": "calculations",
            "title": "Supporting Calculations & Formulas",
            "category": "Calculations",
            "priority": "high",
            "keywords": ("formula", "calculated as", "breakdown", "line item", "computation", "derived from", "amortized"),
            "description": "Step-by-step calculations or line-item breakdowns backing quantitative/financial figures were not located in the analyzed document.",
            "why_it_matters": "Headline financial or performance figures require underlying arithmetic to verify accuracy and prevent double-counting.",
        },
        {
            "key": "assumptions",
            "title": "Explicit Baseline & Modeling Assumptions",
            "category": "Assumptions",
            "priority": "medium",
            "keywords": ("assumption", "assumes", "baseline", "benchmark", "discount rate", "inflation", "scenario"),
            "description": "Explicit baseline parameters and key modeling assumptions were not located in the analyzed document.",
            "why_it_matters": "Projected savings, ROI, and performance gains are sensitive to baseline definitions and growth assumptions.",
        },
        {
            "key": "references",
            "title": "External Citations & Supporting Documents",
            "category": "References",
            "priority": "medium",
            "keywords": ("appendix", "annex", "reference", "citation", "source:", "according to", "invoice", "ledger", "audit log"),
            "description": "References to primary source documents, appendices, or external citations were not located in the analyzed document.",
            "why_it_matters": "Traceability to primary records is essential for auditability and third-party verification.",
        },
        {
            "key": "validation",
            "title": "Independent Validation or Testing Evidence",
            "category": "Validation",
            "priority": "high",
            "keywords": ("validated", "tested", "verified by", "test results", "qa", "control group", "peer review", "sign-off"),
            "description": "Evidence of independent testing, QA sign-off, or third-party validation was not located in the analyzed document.",
            "why_it_matters": "Unvalidated self-reported claims carry higher review risk when used for executive or compliance decisions.",
        },
        {
            "key": "limitations",
            "title": "Scope, Constraints & Risk Limitations",
            "category": "Governance",
            "priority": "low",
            "keywords": ("limitation", "caveat", "scope", "out of scope", "risk", "uncertainty", "constraint"),
            "description": "A section documenting scope boundaries, caveats, or known limitations was not located in the analyzed document.",
            "why_it_matters": "Clear scope and limitation disclosures prevent stakeholders from over-generalizing report conclusions.",
        },
    ]

    async def detect_missing_information(
        self,
        document: StructuredDocument,
        claims: list[ExtractedClaimData],
    ) -> list[MissingInfoData]:
        full_lower = document.extracted_text.lower()
        gaps: list[MissingInfoData] = []
        gap_counter = 1

        financial_or_quant_claims = [
            c.claim_code for c in claims if c.category in ("Financial", "Quantitative", "Performance")
        ][:5]
        all_claim_codes = [c.claim_code for c in claims[:5]]

        for item in self.CHECKLIST:
            hits = sum(1 for kw in item["keywords"] if re.search(r"\b" + re.escape(kw), full_lower))
            if hits == 0:
                related = financial_or_quant_claims if item["key"] in ("calculations", "assumptions") else all_claim_codes
                gaps.append(
                    MissingInfoData(
                        gap_code=f"GAP-{gap_counter:03d}",
                        title=item["title"],
                        description=item["description"],
                        why_it_matters=item["why_it_matters"],
                        category=item["category"],
                        priority=item["priority"],
                        related_claims=related,
                        page_context=f"Checked across {document.page_count} page(s)",
                        availability_note="Not located in the analyzed document.",
                    )
                )
                gap_counter += 1

        if llm_provider.is_ai_available:
            ai_gaps = await self._llm_gap_pass(document, claims, gap_counter)
            gaps.extend(ai_gaps)

        return gaps

    async def _llm_gap_pass(
        self,
        document: StructuredDocument,
        claims: list[ExtractedClaimData],
        start_idx: int,
    ) -> list[MissingInfoData]:
        summary_excerpt = document.extracted_text[:4500]
        claims_summary = "\n".join(f"- [{c.claim_code}] {c.text}" for c in claims[:15])
        system_prompt = (
            "You are TrustChain AI's Missing Information Auditor. "
            "Identify up to 3 specific, material information gaps in this report (e.g., missing timeframe, "
            "unexplained variance, missing approval or baseline). "
            "Always phrase availability neutrally ('Not located in the analyzed document.'). "
            "Return JSON: {gaps: [{title, description, why_it_matters, category, priority, related_claims}]}."
        )
        user_prompt = f"Document: {document.file_name}\n\nClaims:\n{claims_summary}\n\nExcerpt:\n{summary_excerpt}"
        res = await llm_provider.generate_json(system_prompt, user_prompt)
        if not res or not isinstance(res.get("gaps"), list):
            return []

        results: list[MissingInfoData] = []
        counter = start_idx
        for item in res["gaps"][:3]:
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            results.append(
                MissingInfoData(
                    gap_code=f"GAP-{counter:03d}",
                    title=title,
                    description=str(item.get("description") or "Supporting details were not located in the analyzed document."),
                    why_it_matters=str(item.get("why_it_matters") or "Additional context is needed to complete review."),
                    category=str(item.get("category") or "General"),
                    priority=str(item.get("priority") or "medium").lower(),
                    related_claims=item.get("related_claims") or [],
                    page_context=f"Document-wide ({document.page_count} page(s))",
                    availability_note="Not located in the analyzed document.",
                )
            )
            counter += 1
        return results


missing_information_service = MissingInformationService()
