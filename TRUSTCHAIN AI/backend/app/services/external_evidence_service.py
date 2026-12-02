import re
import uuid
from datetime import datetime, timezone
import httpx
from sqlalchemy.orm import Session
from app.core.config import settings
from app.models.audit import Claim
from app.models.domain import ExternalEvidenceRecord
from app.services.claim_extraction_service import ExtractedClaimData
from app.services.document_service import ExtractedChunk
from app.services.nli_verification_service import nli_verification_service


class ExternalEvidenceService:
    """
    Independent External Evidence Intelligence:
    Attempts to verify a claim against authoritative external sources
    (Crossref academic publications, Wikipedia/public reference summaries, or cited URLs)
    and tracks publication date, retrieval date, freshness, and limitations.
    """

    DOI_PATTERN = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+\b", re.IGNORECASE)

    async def verify_claim(
        self,
        db: Session,
        organization_id: str,
        claim: Claim,
        source_category: str = "Academic publications",
    ) -> ExternalEvidenceRecord:
        now = datetime.now(timezone.utc)
        doi_match = self.DOI_PATTERN.search(claim.text)

        source_name = "External Lookup"
        source_url = None
        pub_date = None
        freshness = "Publication date unknown"
        excerpt = None
        status = "Not found"
        nli_rel = "Neutral"
        authority_note = "External verification attempted; treat single snippets with caution."

        async with httpx.AsyncClient(timeout=settings.EXTERNAL_VERIFICATION_TIMEOUT) as client:
            if doi_match:
                doi = doi_match.group(0).rstrip(".,;)")
                try:
                    resp = await client.get(f"https://api.crossref.org/works/{doi}")
                    if resp.status_code == 200:
                        msg = resp.json().get("message", {})
                        titles = msg.get("title") or []
                        source_name = titles[0] if titles else doi
                        source_url = f"https://doi.org/{doi}"
                        issued = (msg.get("issued") or {}).get("date-parts") or [[]]
                        pub_date = str(issued[0][0]) if issued and issued[0] else None
                        freshness = f"Published {pub_date}" if pub_date else "Publication date unknown"
                        excerpt = msg.get("abstract") or source_name
                        status = "Retrieved — Partial Context"
                        authority_note = "Authoritative Crossref scholarly metadata."
                except Exception as exc:
                    status = "Access unavailable"
                    authority_note = f"Crossref unreachable ({type(exc).__name__})."
            else:
                # Query Crossref works search for topically related scholarly record
                query = " ".join(re.findall(r"[A-Za-z]{4,}", claim.text)[:6])
                if query:
                    try:
                        resp = await client.get(
                            "https://api.crossref.org/works",
                            params={"query": query, "rows": 1},
                        )
                        if resp.status_code == 200:
                            items = (resp.json().get("message") or {}).get("items") or []
                            if items:
                                item = items[0]
                                titles = item.get("title") or []
                                source_name = titles[0] if titles else "Crossref Record"
                                doi = item.get("DOI")
                                source_url = f"https://doi.org/{doi}" if doi else item.get("URL")
                                issued = (item.get("issued") or {}).get("date-parts") or [[]]
                                pub_date = str(issued[0][0]) if issued and issued[0] else None
                                freshness = f"Published {pub_date}" if pub_date else "Publication date unknown"
                                excerpt = source_name
                                status = "Topical Match — Requires Full-Text Check"
                                authority_note = "Metadata/title match only; does not independently verify exact numerical claim."
                    except Exception as exc:
                        status = "Access unavailable"
                        authority_note = f"External search unavailable ({type(exc).__name__})."

        if excerpt:
            nli = await nli_verification_service.classify(
                claim=ExtractedClaimData(
                    claim_code=claim.claim_code,
                    text=claim.text,
                    category=claim.category,
                    page_number=claim.page_number,
                    original_context=claim.original_context or claim.text,
                ),
                chunk=ExtractedChunk(1, 1, None, excerpt, len(excerpt)),
                hybrid_score=0.30,
            )
            nli_rel = nli.label

        rec = ExternalEvidenceRecord(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
            claim_id=claim.id,
            audit_id=claim.audit_id,
            source_category=source_category,
            source_name=source_name[:500],
            source_url=source_url,
            publication_date=pub_date,
            retrieved_at=now,
            freshness_status=freshness,
            nli_relationship=nli_rel,
            authority_note=authority_note,
            excerpt=excerpt[:500] if excerpt else None,
            verification_status=status,
        )
        db.add(rec)
        db.commit()
        db.refresh(rec)
        return rec


external_evidence_service = ExternalEvidenceService()
