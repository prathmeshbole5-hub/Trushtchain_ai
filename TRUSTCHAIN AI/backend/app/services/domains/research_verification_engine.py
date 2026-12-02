import re
import uuid
from typing import Any
import httpx
from sqlalchemy.orm import Session
from app.core.config import settings
from app.models.audit import Audit, DocumentChunk
from app.models.domain import CitationVerification, ResearchClaim
from app.services.domains.domain_base import DomainAnalysisOutput, DomainEngineBase


class ResearchVerificationEngine(DomainEngineBase):
    """
    Scientific & Academic Research Verification Engine:
    - Extracts hypotheses, methodology, sample sizes, statistical results, conclusions, limitations
    - Extracts DOIs & citations and checks Crossref metadata where available
    - Validates basic statistical percentages/ratios only when required inputs exist
    """

    domain_key = "scientific_research"
    engine_name = "ResearchVerificationEngine"
    description = "Research hypothesis, methodology, sample size, statistical validation, and DOI citation checks."
    supported_document_types = [
        "Research papers", "Literature reviews", "Technical research reports", "Scientific reports",
    ]

    DOI_PATTERN = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+\b", re.IGNORECASE)
    SAMPLE_PATTERN = re.compile(r"\b(?:n\s*=\s*(\d+)|sample\s+size\s+(?:of|was|is)?\s*(\d+))\b", re.IGNORECASE)
    RATIO_PCT_PATTERN = re.compile(r"\b(\d+)\s+out\s+of\s+(\d+)\s*\((\d+(?:\.\d+)?)\s*%\)", re.IGNORECASE)

    async def analyze(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        audits: list[Audit],
    ) -> DomainAnalysisOutput:
        db.query(ResearchClaim).filter(
            ResearchClaim.investigation_id == investigation_id,
            ResearchClaim.organization_id == organization_id,
        ).delete()
        db.query(CitationVerification).filter(
            CitationVerification.investigation_id == investigation_id,
            CitationVerification.organization_id == organization_id,
        ).delete()

        r_claims_out: list[dict[str, Any]] = []
        citations_out: list[dict[str, Any]] = []

        async with httpx.AsyncClient(timeout=settings.EXTERNAL_VERIFICATION_TIMEOUT) as client:
            for audit in audits:
                chunks = db.query(DocumentChunk).filter(DocumentChunk.audit_id == audit.id).all()
                seen_dois: set[str] = set()

                for ch in chunks:
                    low = ch.text.lower()
                    ctype = None
                    if any(k in low for k in ("hypothesis", "we hypothesize", "research question")):
                        ctype = "hypothesis"
                    elif any(k in low for k in ("methodology", "experimental setup", "participants", "cohort")):
                        ctype = "methodology"
                    elif any(k in low for k in ("limitation", "caveat", "future work")):
                        ctype = "limitation"
                    elif any(k in low for k in ("conclude", "conclusion", "demonstrate that")):
                        ctype = "conclusion"
                    elif any(k in low for k in ("p <", "p =", "significant", "mean", "accuracy", "f1")):
                        ctype = "statistical_result"

                    n_match = self.SAMPLE_PATTERN.search(ch.text)
                    sample_val = int(n_match.group(1) or n_match.group(2)) if n_match else None
                    if sample_val and not ctype:
                        ctype = "sample_size"

                    stat_status = None
                    rp = self.RATIO_PCT_PATTERN.search(ch.text)
                    if rp:
                        num, den, reported_pct = int(rp.group(1)), int(rp.group(2)), float(rp.group(3))
                        if den > 0:
                            calc_pct = round((num / den) * 100, 1)
                            stat_status = (
                                f"Verified ({num}/{den} = {calc_pct}%)"
                                if abs(calc_pct - reported_pct) <= 0.5
                                else f"Discrepancy ({num}/{den} = {calc_pct}%, reported {reported_pct}%)"
                            )
                    elif ctype == "statistical_result":
                        stat_status = "Inputs insufficient for independent recalculation"

                    if ctype:
                        rc = ResearchClaim(
                            id=str(uuid.uuid4()),
                            organization_id=organization_id,
                            investigation_id=investigation_id,
                            audit_id=audit.id,
                            claim_type=ctype,
                            text=ch.text[:500],
                            sample_size_value=sample_val,
                            statistical_check_status=stat_status,
                            page_number=ch.page_number,
                            document_filename=audit.document_filename,
                        )
                        db.add(rc)
                        r_claims_out.append(
                            {
                                "id": rc.id,
                                "claim_type": ctype,
                                "text": rc.text,
                                "sample_size_value": sample_val,
                                "statistical_check_status": stat_status,
                                "page_number": ch.page_number,
                                "document_filename": audit.document_filename,
                            }
                        )

                    for m in self.DOI_PATTERN.finditer(ch.text):
                        doi = m.group(0).rstrip(".,;)")
                        if doi in seen_dois:
                            continue
                        seen_dois.add(doi)
                        cit = await self._verify_doi(
                            client, organization_id, investigation_id, audit, doi, ch.text[:250], ch.page_number
                        )
                        db.add(cit)
                        citations_out.append(
                            {
                                "id": cit.id,
                                "doi": cit.doi,
                                "title": cit.title,
                                "publication_year": cit.publication_year,
                                "status": cit.status,
                                "note": cit.note,
                                "page_number": cit.page_number,
                            }
                        )

        db.commit()
        return DomainAnalysisOutput(
            engine_name=self.engine_name,
            domain_key=self.domain_key,
            findings_count=len(r_claims_out) + len(citations_out),
            summary={
                "research_claims_count": len(r_claims_out),
                "citations_checked": len(citations_out),
                "note": "Metadata matching does not prove that a cited source supports the surrounding claim.",
            },
            findings=r_claims_out,
        )

    @staticmethod
    async def _verify_doi(
        client: httpx.AsyncClient,
        org_id: str,
        inv_id: str,
        audit: Audit,
        doi: str,
        context: str,
        page_number: int | None,
    ) -> CitationVerification:
        title = None
        authors: list[str] = []
        year = None
        venue = None
        status = "External service unavailable"
        note = "Crossref metadata lookup could not be completed."

        try:
            resp = await client.get(f"https://api.crossref.org/works/{doi}")
            if resp.status_code == 404:
                status = "Reference not found"
                note = f"DOI {doi} was not found in Crossref."
            elif resp.status_code == 200:
                msg = resp.json().get("message", {})
                titles = msg.get("title") or []
                title = titles[0] if titles else None
                authors = [
                    f"{a.get('given', '')} {a.get('family', '')}".strip()
                    for a in (msg.get("author") or [])[:5]
                ]
                issued = (msg.get("issued") or {}).get("date-parts") or [[]]
                year = str(issued[0][0]) if issued and issued[0] else None
                containers = msg.get("container-title") or []
                venue = containers[0] if containers else None
                status = "Metadata match" if title else "Partial metadata match"
                note = "Crossref metadata retrieved. Note: metadata match does not verify claim support."
        except Exception as exc:
            status = "External service unavailable"
            note = f"Crossref unreachable ({type(exc).__name__})."

        return CitationVerification(
            id=str(uuid.uuid4()),
            organization_id=org_id,
            investigation_id=inv_id,
            audit_id=audit.id,
            citation_text=context,
            doi=doi,
            title=title,
            authors=authors,
            publication_year=year,
            venue=venue,
            status=status,
            note=note,
            page_number=page_number,
        )


research_verification_engine = ResearchVerificationEngine()
