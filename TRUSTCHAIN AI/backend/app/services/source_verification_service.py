import re
from datetime import datetime, timezone
from html import unescape
from typing import Optional
import httpx
from sqlalchemy.orm import Session
from app.core.config import settings
from app.models.audit import Audit, Claim, Source
from app.services.decision_trace_service import decision_trace_service


class SourceVerificationService:
    """
    External Source Discovery & Verification Engine.
    Attempts live HTTP retrieval for URLs and Crossref metadata lookup for DOIs.
    Never invents URLs or marks sources verified without actual retrieval.
    """

    DOI_PATTERN = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+\b", re.IGNORECASE)

    async def verify_audit_sources(self, db: Session, audit: Audit) -> list[Source]:
        sources = db.query(Source).filter(Source.audit_id == audit.id).order_by(Source.source_code).all()
        claims = db.query(Claim).filter(Claim.audit_id == audit.id).all()
        claim_text_by_code = {c.claim_code: c.text for c in claims}

        async with httpx.AsyncClient(
            timeout=settings.EXTERNAL_VERIFICATION_TIMEOUT,
            follow_redirects=True,
            headers={"User-Agent": "TrustChainAI-Verifier/3.0"},
        ) as client:
            for src in sources:
                now = datetime.now(timezone.utc)
                if src.category == "Internal document":
                    src.verification_status = "Not independently verified"
                    src.verification_note = (
                        "Primary uploaded document; internal consistency checked, external primary records not verified."
                    )
                    src.verification_timestamp = now
                    continue

                # Check for DOI first
                doi_match = self.DOI_PATTERN.search(src.name)
                if doi_match:
                    await self._verify_doi(client, src, doi_match.group(0), claim_text_by_code, now)
                    continue

                # Check for URL
                if src.name.lower().startswith(("http://", "https://")):
                    await self._verify_url(client, src, claim_text_by_code, now)
                    continue

                # Non-URL named reference (e.g., ISO 27001, Appendix A)
                src.verification_status = "Not checked"
                src.verification_note = (
                    "Named standard or document reference without a direct URL/DOI; automated external lookup requires a verifiable URL or DOI."
                )
                src.verification_timestamp = now

        db.commit()
        decision_trace_service.record_event(
            db,
            audit_id=audit.id,
            event_type="external_sources_checked",
            actor="system",
            message=f"Executed external source verification across {len(sources)} source record(s).",
        )
        return sources

    async def _verify_url(
        self,
        client: httpx.AsyncClient,
        src: Source,
        claim_text_by_code: dict[str, str],
        now: datetime,
    ) -> None:
        try:
            resp = await client.get(src.name)
            if resp.status_code == 404:
                src.verification_status = "Not found"
                src.verification_note = f"HTTP 404 returned when retrieving {src.name}."
                src.verification_timestamp = now
                return
            if resp.status_code >= 400:
                src.verification_status = "Access unavailable"
                src.verification_note = f"HTTP {resp.status_code} returned; source content inaccessible."
                src.verification_timestamp = now
                return

            body = resp.text[:25000]
            title = self._extract_html_title(body)
            clean_text = re.sub(r"<[^>]+>", " ", body).lower()

            # Compare with related claims
            related_texts = [claim_text_by_code.get(c, "") for c in (src.related_claims or [])]
            overlap = self._keyword_overlap(" ".join(related_texts), clean_text)

            src.source_metadata = {
                **(src.source_metadata or {}),
                "retrieved_title": title,
                "http_status": resp.status_code,
                "keyword_overlap": round(overlap, 3),
            }
            if overlap >= 0.35:
                src.verification_status = "Verified match"
                src.verification_note = f"Retrieved URL (HTTP {resp.status_code}); content overlaps with cited claim keywords ({overlap:.0%})."
            elif overlap >= 0.12:
                src.verification_status = "Partially matched"
                src.verification_note = f"Retrieved URL (HTTP {resp.status_code}), but topical overlap with cited claims is partial ({overlap:.0%})."
            else:
                src.verification_status = "Mismatch detected"
                src.verification_note = f"Retrieved URL (HTTP {resp.status_code}), but retrieved text shares minimal overlap ({overlap:.0%}) with cited claims."
            src.verification_timestamp = now
        except Exception as exc:
            src.verification_status = "Access unavailable"
            src.verification_note = f"Network/retrieval error: {type(exc).__name__}"
            src.verification_timestamp = now

    async def _verify_doi(
        self,
        client: httpx.AsyncClient,
        src: Source,
        doi: str,
        claim_text_by_code: dict[str, str],
        now: datetime,
    ) -> None:
        try:
            resp = await client.get(f"https://api.crossref.org/works/{doi}")
            if resp.status_code == 404:
                src.verification_status = "Not found"
                src.verification_note = f"DOI {doi} was not found in Crossref."
                src.verification_timestamp = now
                return
            resp.raise_for_status()
            msg = resp.json().get("message", {})
            titles = msg.get("title") or []
            title = titles[0] if titles else doi
            src.source_metadata = {
                **(src.source_metadata or {}),
                "doi": doi,
                "retrieved_title": title,
                "publisher": msg.get("publisher"),
            }
            src.verification_status = "Verified match"
            src.verification_note = f"Crossref DOI metadata retrieved: '{title}'."
            src.verification_timestamp = now
        except Exception as exc:
            src.verification_status = "Access unavailable"
            src.verification_note = f"Crossref lookup unavailable: {type(exc).__name__}"
            src.verification_timestamp = now

    @staticmethod
    def _extract_html_title(html: str) -> Optional[str]:
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
        if not m:
            return None
        return unescape(re.sub(r"\s+", " ", m.group(1))).strip()[:200]

    @staticmethod
    def _keyword_overlap(claim_text: str, source_text: str) -> float:
        tokens = {w for w in re.findall(r"[a-z]{4,}", claim_text.lower())}
        if not tokens:
            return 0.0
        hits = sum(1 for t in tokens if t in source_text)
        return hits / len(tokens)


source_verification_service = SourceVerificationService()
