import re
import uuid
from datetime import datetime, timezone
from typing import Any
from sqlalchemy.orm import Session
from app.models.audit import Audit, Claim, DocumentChunk, Evidence, Provenance, Source
from app.schemas.audit import PageContentOut, ProvenanceBundleOut, ProvenanceRecordOut, SourceOut


class ProvenanceService:
    """
    Manages source records and claim/evidence provenance traceability.
    Never marks a source as 'Verified' merely because an LLM found it relevant;
    explicitly reports internal-only verification limitations.
    """

    URL_OR_REF_PATTERN = re.compile(
        r"(?:https?://[^\s\)]+|(?:Appendix|Annex|Exhibit|Schedule|Table|ISO|GDPR|SOC\s*2)\s+[A-Za-z0-9\-\.]+)",
        re.IGNORECASE,
    )

    def populate_for_audit(
        self,
        db: Session,
        audit: Audit,
        claims: list[Claim] | None = None,
        evidence_items: list[Evidence] | None = None,
        chunks: list[Any] | None = None,
    ) -> None:
        claims = claims if claims is not None else db.query(Claim).filter(Claim.audit_id == audit.id).all()
        evidence_items = (
            evidence_items
            if evidence_items is not None
            else db.query(Evidence).filter(Evidence.audit_id == audit.id).all()
        )
        chunks = (
            chunks
            if chunks is not None
            else db.query(DocumentChunk).filter(DocumentChunk.audit_id == audit.id).all()
        )

        db.query(Source).filter(Source.audit_id == audit.id).delete()
        db.query(Provenance).filter(Provenance.audit_id == audit.id).delete()

        # 1. Primary internal document source
        primary_source_id = str(uuid.uuid4())
        all_pages = sorted({c.page_number for c in claims if c.page_number is not None} | {e.page_number for e in evidence_items if e.page_number is not None})
        primary_source = Source(
            id=primary_source_id,
            audit_id=audit.id,
            source_code="SRC-001",
            name=audit.document_filename,
            category="Internal document",
            verification_status="Not independently verified",
            verification_note="Uploaded report text was extracted locally; external primary-record verification was not performed.",
            verification_timestamp=None,
            page_references=all_pages,
            related_claims=[c.claim_code for c in claims],
            evidence_references=[e.evidence_code for e in evidence_items],
            source_metadata={"file_type": audit.file_type, "document_hash": audit.document_hash},
        )
        db.add(primary_source)

        # 2. Detect referenced external/attached sources mentioned in chunks
        ref_pages: dict[str, set[int]] = {}
        for ch in chunks:
            for m in self.URL_OR_REF_PATTERN.finditer(ch.text):
                ref = m.group(0).strip().rstrip(".,;:")
                if len(ref) >= 4:
                    ref_pages.setdefault(ref, set())
                    if ch.page_number is not None:
                        ref_pages[ref].add(ch.page_number)

        src_counter = 2
        for ref_name, pages in list(ref_pages.items())[:10]:
            is_url = ref_name.lower().startswith("http")
            cat = "External source" if is_url else "Unverified reference"
            db.add(
                Source(
                    id=str(uuid.uuid4()),
                    audit_id=audit.id,
                    source_code=f"SRC-{src_counter:03d}",
                    name=ref_name,
                    category=cat,
                    verification_status="Not checked",
                    verification_note="Referenced within the report text; automated external source fetching is disabled in this environment.",
                    page_references=sorted(pages),
                    related_claims=[c.claim_code for c in claims if c.page_number in pages],
                    evidence_references=[],
                    source_metadata={"detected_in_text": True},
                )
            )
            src_counter += 1

        # 3. Provenance records for every Claim and Evidence
        for c in claims:
            method = (c.extraction_metadata or {}).get("method", audit.analysis_mode or "heuristic_fallback")
            db.add(
                Provenance(
                    id=str(uuid.uuid4()),
                    audit_id=audit.id,
                    entity_type="claim",
                    entity_id=c.id,
                    entity_code=c.claim_code,
                    document_id=audit.id,
                    source_id=primary_source_id,
                    page_number=c.page_number,
                    original_context=c.original_context or c.text,
                    extraction_method=str(method),
                    verification_status="Not independently verified",
                    created_at=audit.completed_at or audit.upload_timestamp or datetime.now(timezone.utc),
                )
            )

        for ev in evidence_items:
            db.add(
                Provenance(
                    id=str(uuid.uuid4()),
                    audit_id=audit.id,
                    entity_type="evidence",
                    entity_id=ev.id,
                    entity_code=ev.evidence_code,
                    document_id=audit.id,
                    source_id=primary_source_id,
                    page_number=ev.page_number,
                    original_context=ev.evidence_text[:500],
                    extraction_method=(ev.source_metadata or {}).get("retrieval_method", "tfidf_cosine"),
                    verification_status="Not independently verified",
                    created_at=audit.completed_at or audit.upload_timestamp or datetime.now(timezone.utc),
                )
            )

        db.commit()

    def get_provenance_bundle(self, db: Session, audit: Audit) -> ProvenanceBundleOut:
        sources = db.query(Source).filter(Source.audit_id == audit.id).order_by(Source.source_code).all()
        prov = db.query(Provenance).filter(Provenance.audit_id == audit.id).all()

        # Backward-compatibility backfill for Phase 1 audits created before Phase 2
        if not sources or not prov:
            self.populate_for_audit(db, audit)
            sources = db.query(Source).filter(Source.audit_id == audit.id).order_by(Source.source_code).all()
            prov = db.query(Provenance).filter(Provenance.audit_id == audit.id).all()

        claim_prov = [ProvenanceRecordOut.model_validate(p) for p in prov if p.entity_type == "claim"]
        ev_prov = [ProvenanceRecordOut.model_validate(p) for p in prov if p.entity_type == "evidence"]

        return ProvenanceBundleOut(
            audit_id=audit.id,
            document_filename=audit.document_filename,
            sources=[SourceOut.model_validate(s) for s in sources],
            claim_provenance=sorted(claim_prov, key=lambda x: x.entity_code),
            evidence_provenance=sorted(ev_prov, key=lambda x: x.entity_code),
            verification_limitation_note=(
                "TrustChain AI traces claims and evidence to exact pages inside the uploaded report. "
                "External references are marked 'Not checked' or 'Not independently verified' unless an independent verification workflow is executed."
            ),
        )

    def get_page_content(self, db: Session, audit_id: str, page_number: int) -> PageContentOut:
        chunks = (
            db.query(DocumentChunk)
            .filter(DocumentChunk.audit_id == audit_id, DocumentChunk.page_number == page_number)
            .order_by(DocumentChunk.chunk_index)
            .all()
        )
        return PageContentOut(
            audit_id=audit_id,
            page_number=page_number,
            chunks=[
                {
                    "chunk_index": ch.chunk_index,
                    "section_title": ch.section_title,
                    "text": ch.text,
                }
                for ch in chunks
            ],
        )


provenance_service = ProvenanceService()
