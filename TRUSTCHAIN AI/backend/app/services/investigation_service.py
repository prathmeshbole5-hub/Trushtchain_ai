import asyncio
import hashlib
import uuid
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.llm_provider import llm_provider
from app.database.session import SessionLocal
from app.models.audit import Audit, Claim
from app.models.investigation import Investigation, InvestigationDocument, InvestigationFinding
from app.schemas.investigation import (
    ApprovalRecordOut,
    InvestigationDocumentOut,
    InvestigationFindingOut,
    InvestigationOut,
)
from app.services.audit_pipeline_service import audit_pipeline_service, initialize_audit_stages
from app.services.cross_document_service import cross_document_service
from app.services.integrity_service import integrity_service
from app.services.investigation_event_service import investigation_event_service
from app.services.storage_service import storage_service
from app.services.streaming_service import streaming_service


class InvestigationService:
    """
    Manages multi-document Investigation Workspaces and orchestrates the
    collective multi-document analysis pipeline with live SSE streaming.
    """

    def create_investigation(
        self,
        db: Session,
        name: str,
        description: str | None,
        organization_id: str = "ORG-DEFAULT",
    ) -> Investigation:
        inv_id = f"INV-{uuid.uuid4().hex[:8].upper()}"
        inv = Investigation(
            id=inv_id,
            organization_id=organization_id,
            name=name.strip(),
            description=description,
            processing_status="draft",
            approval_status="Pending review",
        )
        try:
            with integrity_service.lock_scope_for_events(db, "investigation", inv_id):
                db.add(inv)
                db.flush()
                investigation_event_service.record_event(
                    db,
                    inv_id,
                    "investigation_created",
                    f"Created investigation workspace '{inv.name}'",
                    actor="user",
                    commit=False,
                )
                db.commit()
                db.refresh(inv)
                return inv
        except Exception:
            db.rollback()
            raise

    def add_document(
        self,
        db: Session,
        investigation: Investigation,
        filename: str,
        file_bytes: bytes,
        document_role: str = "Supporting Document",
    ) -> InvestigationDocument:
        ext = Path(filename).suffix.lower().lstrip(".") or "txt"
        audit_id = f"AUD-{uuid.uuid4().hex[:8].upper()}"
        safe_name = Path(filename).name
        storage_ref = storage_service.save_document(investigation.organization_id, ext, file_bytes)
        doc_hash = hashlib.sha256(file_bytes).hexdigest()
        provider, model = llm_provider.resolve_active_provider()

        audit = Audit(
            id=audit_id,
            organization_id=investigation.organization_id,
            document_filename=safe_name,
            file_type=ext,
            file_size=len(file_bytes),
            file_path=storage_ref,
            document_hash=doc_hash,
            processing_status="queued",
            analysis_mode="ai" if llm_provider.is_ai_available else "heuristic_fallback",
            model_provider=provider,
            model_name=model,
        )
        link = InvestigationDocument(
            id=str(uuid.uuid4()),
            investigation_id=investigation.id,
            audit_id=audit_id,
            document_role=document_role,
        )
        try:
            with integrity_service.lock_scope_for_events(db, "investigation", investigation.id):
                db.add(audit)
                db.flush()
                initialize_audit_stages(db, audit_id, commit=False)
                db.add(link)
                db.flush()
                investigation_event_service.record_event(
                    db,
                    investigation.id,
                    "investigation_document_added",
                    f"Added {safe_name} ({document_role}) as {audit_id}",
                    actor="user",
                    details={"audit_id": audit_id, "document_role": document_role, "filename": safe_name},
                    commit=False,
                )
                db.commit()
                db.refresh(link)
                return link
        except Exception:
            db.rollback()
            storage_service.delete_document(storage_ref, investigation.organization_id)
            raise

    def to_out_many(self, db: Session, invs: list[Investigation]) -> list[InvestigationOut]:
        if not invs:
            return []
        inv_ids = [inv.id for inv in invs]
        all_links = (
            db.query(InvestigationDocument)
            .filter(InvestigationDocument.investigation_id.in_(inv_ids))
            .order_by(InvestigationDocument.added_at.asc())
            .all()
        )
        audit_ids = list({lnk.audit_id for lnk in all_links})
        audit_map: dict[str, Audit] = (
            {a.id: a for a in db.query(Audit).filter(Audit.id.in_(audit_ids)).all()}
            if audit_ids
            else {}
        )
        claim_counts: dict[str, int] = (
            {
                aid: int(cnt)
                for aid, cnt in db.query(Claim.audit_id, func.count(Claim.id))
                .filter(Claim.audit_id.in_(audit_ids))
                .group_by(Claim.audit_id)
                .all()
            }
            if audit_ids
            else {}
        )
        finding_counts: dict[str, int] = {
            iid: int(cnt)
            for iid, cnt in db.query(
                InvestigationFinding.investigation_id, func.count(InvestigationFinding.id)
            )
            .filter(InvestigationFinding.investigation_id.in_(inv_ids))
            .group_by(InvestigationFinding.investigation_id)
            .all()
        }
        links_by_inv: dict[str, list[InvestigationDocument]] = {}
        for lnk in all_links:
            links_by_inv.setdefault(lnk.investigation_id, []).append(lnk)

        out: list[InvestigationOut] = []
        for inv in invs:
            docs_out: list[InvestigationDocumentOut] = []
            for lnk in links_by_inv.get(inv.id, []):
                a = audit_map.get(lnk.audit_id)
                if not a:
                    continue
                docs_out.append(
                    InvestigationDocumentOut(
                        id=lnk.id,
                        investigation_id=inv.id,
                        audit_id=a.id,
                        document_role=lnk.document_role,
                        added_at=lnk.added_at,
                        document_filename=a.document_filename,
                        file_type=a.file_type,
                        page_count=a.page_count,
                        processing_status=a.processing_status,
                        assessment=a.assessment,
                        claims_count=claim_counts.get(a.id, 0),
                    )
                )
            out.append(
                InvestigationOut(
                    id=inv.id,
                    name=inv.name,
                    description=inv.description,
                    created_at=inv.created_at,
                    started_at=inv.started_at,
                    completed_at=inv.completed_at,
                    processing_status=inv.processing_status,
                    assessment=inv.assessment,
                    approval_status=inv.approval_status,
                    summary_data=inv.summary_data or {},
                    recommendations=inv.recommendations or [],
                    error_message=inv.error_message,
                    documents=docs_out,
                    findings_count=finding_counts.get(inv.id, 0),
                )
            )
        return out

    def to_out(self, db: Session, inv: Investigation) -> InvestigationOut:
        return self.to_out_many(db, [inv])[0]

    async def run_investigation_pipeline(self, investigation_id: str) -> None:
        streaming_service.reset_audit_stream(investigation_id)
        db = SessionLocal()
        try:
            inv = db.query(Investigation).filter(Investigation.id == investigation_id).first()
            if not inv:
                return
            inv.processing_status = "processing"
            inv.started_at = datetime.now(timezone.utc)
            inv.error_message = None
            db.commit()

            await streaming_service.emit(
                investigation_id,
                "stage_started",
                {"stage_key": "processing_documents", "stage_name": "Processing uploaded documents", "message": "Analyzing each document in the collection..."},
            )

            links = (
                db.query(InvestigationDocument)
                .filter(InvestigationDocument.investigation_id == investigation_id)
                .order_by(InvestigationDocument.added_at.asc(), InvestigationDocument.id.asc())
                .all()
            )
            audit_ids = [lnk.audit_id for lnk in links]
            audits_by_id: dict[str, Audit] = (
                {a.id: a for a in db.query(Audit).filter(Audit.id.in_(audit_ids)).all()}
                if audit_ids
                else {}
            )
            pending_audits = [
                audits_by_id[lnk.audit_id]
                for lnk in links
                if lnk.audit_id in audits_by_id and audits_by_id[lnk.audit_id].processing_status != "completed"
            ]
            if pending_audits:
                sem = asyncio.Semaphore(3)

                async def _run_child(aid: str) -> None:
                    async with sem:
                        await audit_pipeline_service.run_pipeline(aid)

                await asyncio.gather(*(_run_child(a.id) for a in pending_audits))
                db.expire_all()
                audits_by_id = {
                    a.id: a for a in db.query(Audit).filter(Audit.id.in_(audit_ids)).all()
                }

            doc_records: list[tuple[InvestigationDocument, Audit]] = []
            for lnk in links:
                audit = audits_by_id.get(lnk.audit_id)
                if audit:
                    doc_records.append((lnk, audit))
                    await streaming_service.emit(
                        investigation_id,
                        "finding_discovered",
                        {
                            "kind": "document",
                            "code": audit.id,
                            "title": f"Processed {audit.document_filename}",
                            "summary": f"Status: {audit.processing_status} • Assessment: {audit.assessment or 'N/A'}",
                        },
                    )

            await streaming_service.emit(
                investigation_id,
                "stage_completed",
                {"stage_key": "processing_documents", "stage_name": "Processing uploaded documents", "message": f"Processed {len(doc_records)} document(s)."},
            )

            # Cross-document comparison & risk prioritization
            await streaming_service.emit(
                investigation_id,
                "stage_started",
                {"stage_key": "cross_document_analysis", "stage_name": "Comparing claims & evidence across documents", "message": "Detecting cross-document discrepancies and evidence links..."},
            )

            raw_findings = await cross_document_service.analyze_cross_document(db, investigation_id, doc_records)
            db.query(InvestigationFinding).filter(InvestigationFinding.investigation_id == investigation_id).delete()

            for rf in raw_findings:
                f_obj = InvestigationFinding(
                    id=str(uuid.uuid4()),
                    investigation_id=investigation_id,
                    **rf,
                )
                db.add(f_obj)
                await streaming_service.emit(
                    investigation_id,
                    "finding_discovered",
                    {
                        "kind": rf["finding_type"],
                        "code": rf["finding_code"],
                        "title": rf["title"],
                        "summary": rf["description"],
                        "priority": rf["risk_category"].lower(),
                    },
                )
                await asyncio.sleep(0.03)
            db.commit()

            await streaming_service.emit(
                investigation_id,
                "stage_completed",
                {"stage_key": "cross_document_analysis", "stage_name": "Comparing claims & evidence across documents", "message": f"Generated {len(raw_findings)} prioritized cross-document finding(s)."},
            )

            # Overall assessment
            contradictions = sum(1 for f in raw_findings if f["finding_type"] == "cross_doc_contradiction")
            critical_or_high = sum(1 for f in raw_findings if f["risk_category"] in ("Critical", "High"))
            if contradictions >= 2 or critical_or_high >= 2:
                overall = "Significant concerns"
            elif contradictions >= 1 or len(raw_findings) >= 1:
                overall = "Review required"
            else:
                overall = "Evidence-supported"

            total_claims = (
                int(db.query(func.count(Claim.id)).filter(Claim.audit_id.in_([a.id for _, a in doc_records])).scalar() or 0)
                if doc_records
                else 0
            )
            inv.assessment = overall
            inv.processing_status = "completed"
            inv.completed_at = datetime.now(timezone.utc)
            inv.summary_data = {
                "documents_count": len(doc_records),
                "total_claims": total_claims,
                "cross_doc_findings": len(raw_findings),
                "contradictions": contradictions,
            }
            inv.recommendations = [
                {
                    "priority": "high" if contradictions > 0 else "medium",
                    "title": f"Review {len(raw_findings)} cross-document finding(s) before human approval",
                    "action": "Resolve conflicting figures and verify missing documentation across the collection.",
                }
            ]
            with integrity_service.lock_scope_for_events(db, "investigation", investigation_id):
                investigation_event_service.record_event(
                    db,
                    investigation_id,
                    "investigation_completed",
                    f"Multi-document investigation completed: {overall} ({len(raw_findings)} findings)",
                    details={"assessment": overall, "summary": inv.summary_data},
                    commit=False,
                )
                db.commit()
            await streaming_service.emit(
                investigation_id,
                "audit_completed",
                {"assessment": overall, "summary": inv.summary_data},
            )
        except Exception as exc:
            db.rollback()
            inv = db.query(Investigation).filter(Investigation.id == investigation_id).first()
            if inv:
                inv.processing_status = "failed"
                inv.error_message = str(exc)
                inv.completed_at = datetime.now(timezone.utc)
                db.commit()
            await streaming_service.emit(investigation_id, "audit_failed", {"error": str(exc)})
        finally:
            db.close()


investigation_service = InvestigationService()
