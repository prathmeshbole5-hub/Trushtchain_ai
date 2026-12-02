import difflib
import uuid
from typing import Any, Optional
from sqlalchemy.orm import Session
from app.models.audit import Audit, Claim, DocumentChunk, Evidence
from app.models.investigation import DocumentComparison, DocumentVersion
from app.services.decision_trace_service import decision_trace_service


class VersionComparisonService:
    """
    Manages document version links and performs structured comparison between
    two audited document versions (text diff, numerical changes, claim changes,
    evidence changes, and version impact analysis).
    """

    def link_version(
        self,
        db: Session,
        audit: Audit,
        version_label: str,
        document_group_id: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> DocumentVersion:
        group_id = document_group_id or f"GRP-{uuid.uuid4().hex[:8].upper()}"
        ver = DocumentVersion(
            id=str(uuid.uuid4()),
            document_group_id=group_id,
            audit_id=audit.id,
            version_label=version_label.strip(),
            document_filename=audit.document_filename,
            notes=notes,
        )
        db.add(ver)
        db.commit()
        db.refresh(ver)
        return ver

    def list_versions(self, db: Session, audit_id: str) -> list[DocumentVersion]:
        existing = db.query(DocumentVersion).filter(DocumentVersion.audit_id == audit_id).first()
        if not existing:
            return []
        return (
            db.query(DocumentVersion)
            .filter(DocumentVersion.document_group_id == existing.document_group_id)
            .order_by(DocumentVersion.created_at.asc())
            .all()
        )

    def compare_audits(
        self,
        db: Session,
        source_audit: Audit,
        target_audit: Audit,
        document_group_id: Optional[str] = None,
    ) -> DocumentComparison:
        src_chunks = (
            db.query(DocumentChunk)
            .filter(DocumentChunk.audit_id == source_audit.id)
            .order_by(DocumentChunk.chunk_index)
            .all()
        )
        tgt_chunks = (
            db.query(DocumentChunk)
            .filter(DocumentChunk.audit_id == target_audit.id)
            .order_by(DocumentChunk.chunk_index)
            .all()
        )

        src_lines = [ch.text for ch in src_chunks]
        tgt_lines = [ch.text for ch in tgt_chunks]

        matcher = difflib.SequenceMatcher(None, src_lines, tgt_lines)
        added_blocks: list[str] = []
        removed_blocks: list[str] = []
        modified_blocks: list[dict[str, str]] = []
        unchanged_count = 0

        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                unchanged_count += i2 - i1
            elif tag == "insert":
                added_blocks.extend(tgt_lines[j1:j2])
            elif tag == "delete":
                removed_blocks.extend(src_lines[i1:i2])
            elif tag == "replace":
                for s_blk, t_blk in zip(src_lines[i1:i2], tgt_lines[j1:j2]):
                    modified_blocks.append({"before": s_blk, "after": t_blk})
                if (i2 - i1) > (j2 - j1):
                    removed_blocks.extend(src_lines[i1 + (j2 - j1) : i2])
                elif (j2 - j1) > (i2 - i1):
                    added_blocks.extend(tgt_lines[j1 + (i2 - i1) : j2])

        src_claims = db.query(Claim).filter(Claim.audit_id == source_audit.id).all()
        tgt_claims = db.query(Claim).filter(Claim.audit_id == target_audit.id).all()

        src_claim_texts = {c.text.strip(): c for c in src_claims}
        tgt_claim_texts = {c.text.strip(): c for c in tgt_claims}

        claim_changes: list[dict[str, Any]] = []
        numerical_changes: list[dict[str, Any]] = []

        for txt, c in tgt_claim_texts.items():
            if txt not in src_claim_texts:
                # Check if similar claim exists in source (modified claim)
                best_match = difflib.get_close_matches(txt, list(src_claim_texts.keys()), n=1, cutoff=0.62)
                if best_match:
                    prev_c = src_claim_texts[best_match[0]]
                    claim_changes.append(
                        {
                            "change_type": "Modified",
                            "previous_claim": prev_c.text,
                            "new_claim": c.text,
                            "category": c.category,
                            "page_before": prev_c.page_number,
                            "page_after": c.page_number,
                            "impact_note": "Previous evidence and status require re-verification; not auto-resolved.",
                        }
                    )
                    if prev_c.numerical_values != c.numerical_values:
                        numerical_changes.append(
                            {
                                "category": c.category,
                                "before": [n.get("raw") for n in (prev_c.numerical_values or [])],
                                "after": [n.get("raw") for n in (c.numerical_values or [])],
                                "context": c.text[:160],
                            }
                        )
                else:
                    claim_changes.append(
                        {
                            "change_type": "Added",
                            "previous_claim": None,
                            "new_claim": c.text,
                            "category": c.category,
                            "page_before": None,
                            "page_after": c.page_number,
                            "impact_note": "New claim introduced in target version; requires evidence review.",
                        }
                    )

        for txt, c in src_claim_texts.items():
            if txt not in tgt_claim_texts:
                best_match = difflib.get_close_matches(txt, list(tgt_claim_texts.keys()), n=1, cutoff=0.62)
                if not best_match:
                    claim_changes.append(
                        {
                            "change_type": "Removed",
                            "previous_claim": c.text,
                            "new_claim": None,
                            "category": c.category,
                            "page_before": c.page_number,
                            "page_after": None,
                            "impact_note": "Claim removed from target version; confirm whether intentional.",
                        }
                    )

        src_ev_count = db.query(Evidence).filter(Evidence.audit_id == source_audit.id).count()
        tgt_ev_count = db.query(Evidence).filter(Evidence.audit_id == target_audit.id).count()

        comp = DocumentComparison(
            id=f"CMP-{uuid.uuid4().hex[:8].upper()}",
            document_group_id=document_group_id,
            source_audit_id=source_audit.id,
            target_audit_id=target_audit.id,
            source_filename=source_audit.document_filename,
            target_filename=target_audit.document_filename,
            text_diff_summary={
                "added_count": len(added_blocks),
                "removed_count": len(removed_blocks),
                "modified_count": len(modified_blocks),
                "unchanged_count": unchanged_count,
                "added_blocks": added_blocks[:12],
                "removed_blocks": removed_blocks[:12],
                "modified_blocks": modified_blocks[:12],
            },
            numerical_changes=numerical_changes,
            claim_changes=claim_changes,
            evidence_changes={
                "source_evidence_count": src_ev_count,
                "target_evidence_count": tgt_ev_count,
                "delta": tgt_ev_count - src_ev_count,
            },
            impact_summary={
                "source_assessment": source_audit.assessment,
                "target_assessment": target_audit.assessment,
                "requires_reviewer_confirmation": len(claim_changes) > 0 or len(numerical_changes) > 0,
                "note": "Changed claims and figures are never automatically marked resolved; reviewer confirmation is required.",
            },
        )
        db.add(comp)
        db.commit()
        db.refresh(comp)

        decision_trace_service.record_event(
            db,
            audit_id=target_audit.id,
            event_type="version_comparison_completed",
            actor="user",
            message=f"Compared {source_audit.document_filename} -> {target_audit.document_filename} ({len(claim_changes)} claim changes)",
            details={"comparison_id": comp.id},
        )
        return comp


version_comparison_service = VersionComparisonService()
