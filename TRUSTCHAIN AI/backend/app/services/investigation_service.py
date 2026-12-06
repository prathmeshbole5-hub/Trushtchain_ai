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
from app.services.domains.domain_classifier import domain_classifier
from app.services.domains.domain_registry import run_selected_engines
from app.services.integrity_service import integrity_service
from app.services.investigation_event_service import investigation_event_service
from app.services.knowledge_graph_service import knowledge_graph_service
from app.services.storage_service import storage_service
from app.services.streaming_service import streaming_service


class InvestigationService:
    """
    Manages multi-document Investigation Workspaces and orchestrates the
    collective multi-document analysis pipeline with live SSE streaming.
    """

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, investigation_id: str) -> asyncio.Lock:
        lock = self._locks.get(investigation_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[investigation_id] = lock
        return lock

    def create_investigation(
        self,
        db: Session,
        name: str,
        description: str | None,
        organization_id: str = "ORG-DEFAULT",
        execution_mode: str | None = None,
        selected_domains: list[str] | None = None,
    ) -> Investigation:
        inv_id = f"INV-{uuid.uuid4().hex[:8].upper()}"
        inferred_mode = execution_mode
        if not inferred_mode and description and "Mode: autonomous" in description:
            inferred_mode = "autonomous"
        initial_summary = {
            "execution_mode": inferred_mode or "assisted",
            "selected_domains": list(selected_domains or []),
        }
        inv = Investigation(
            id=inv_id,
            organization_id=organization_id,
            name=name.strip(),
            description=description,
            processing_status="draft",
            approval_status="Pending review",
            summary_data=initial_summary,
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

    async def run_investigation_pipeline(
        self,
        investigation_id: str,
        mode: str | None = None,
        selected_domains: list[str] | None = None,
        run_domain_engines: bool = True,
        create_assisted_plan: bool = False,
        reset_stream: bool = True,
        emit_terminal: bool = True,
        only_if_incomplete: bool = False,
        actor_email: str = "system",
    ) -> None:
        async with self._lock_for(investigation_id):
            if reset_stream:
                streaming_service.reset_audit_stream(investigation_id)
            db = SessionLocal()
            try:
                inv = db.query(Investigation).filter(Investigation.id == investigation_id).first()
                if not inv:
                    return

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

                if only_if_incomplete and inv.processing_status == "completed" and audits_by_id and all(
                    a.processing_status == "completed" for a in audits_by_id.values()
                ):
                    return

                prev_summary = dict(inv.summary_data or {})
                effective_mode = mode or prev_summary.get("execution_mode") or "assisted"
                effective_requested_domains = (
                    list(selected_domains)
                    if selected_domains is not None
                    else list(prev_summary.get("selected_domains") or [])
                )

                inv.processing_status = "processing"
                inv.started_at = datetime.now(timezone.utc)
                inv.error_message = None
                inv.summary_data = {
                    **prev_summary,
                    "execution_mode": effective_mode,
                    "selected_domains": effective_requested_domains,
                }
                db.commit()

                await streaming_service.emit(
                    investigation_id,
                    "stage_started",
                    {
                        "stage_key": "processing_documents",
                        "stage_name": "Processing uploaded documents",
                        "message": f"Independently extracting text and claims across {len(links)} document(s)...",
                    },
                )

                pending_audits = [
                    audits_by_id[lnk.audit_id]
                    for lnk in links
                    if lnk.audit_id in audits_by_id and audits_by_id[lnk.audit_id].processing_status != "completed"
                ]
                if pending_audits:
                    # Serialize child audit DB writes under SQLite to avoid lock contention; parallelize under Postgres
                    is_sqlite = settings.DATABASE_URL.startswith("sqlite")
                    sem = asyncio.Semaphore(1 if is_sqlite else 3)

                    async def _run_child(audit_obj: Audit) -> None:
                        async with sem:
                            await streaming_service.emit(
                                investigation_id,
                                "document_processing_started",
                                {"audit_id": audit_obj.id, "filename": audit_obj.document_filename},
                            )
                            await audit_pipeline_service.run_pipeline(audit_obj.id)

                    await asyncio.gather(*(_run_child(a) for a in pending_audits))
                    db.expire_all()
                    audits_by_id = {
                        a.id: a for a in db.query(Audit).filter(Audit.id.in_(audit_ids)).all()
                    }

                doc_records: list[tuple[InvestigationDocument, Audit]] = []
                completed_doc_records: list[tuple[InvestigationDocument, Audit]] = []
                failed_documents: list[dict[str, str]] = []
                for lnk in links:
                    audit = audits_by_id.get(lnk.audit_id)
                    if not audit:
                        continue
                    doc_records.append((lnk, audit))
                    if audit.processing_status == "completed":
                        completed_doc_records.append((lnk, audit))
                        await streaming_service.emit(
                            investigation_id,
                            "document_processed",
                            {
                                "audit_id": audit.id,
                                "filename": audit.document_filename,
                                "status": audit.processing_status,
                                "assessment": audit.assessment,
                            },
                        )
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
                    else:
                        err_msg = audit.error_message or f"Document processing ended with status '{audit.processing_status}'"
                        failed_documents.append(
                            {"audit_id": audit.id, "filename": audit.document_filename, "error": err_msg}
                        )
                        await streaming_service.emit(
                            investigation_id,
                            "document_failed",
                            {
                                "audit_id": audit.id,
                                "filename": audit.document_filename,
                                "error": err_msg,
                            },
                        )

                if doc_records and not completed_doc_records:
                    err_summary = "; ".join(f"{d['filename']}: {d['error']}" for d in failed_documents)
                    raise RuntimeError(f"All uploaded documents failed extraction/analysis ({err_summary}).")

                await streaming_service.emit(
                    investigation_id,
                    "stage_completed",
                    {
                        "stage_key": "processing_documents",
                        "stage_name": "Processing uploaded documents",
                        "message": f"Processed {len(completed_doc_records)}/{len(doc_records)} document(s).",
                    },
                )

                # Stage 2: Domain Classification, Domain Engines & Knowledge Graph (now that chunks exist)
                completed_audits = [a for _, a in completed_doc_records]
                detected_domains_set: set[str] = set()
                if effective_requested_domains:
                    effective_domains = list(dict.fromkeys(effective_requested_domains))
                    for a in completed_audits:
                        domain_classifier.classify_audit(
                            db,
                            inv.organization_id,
                            a,
                            selected_domains=effective_domains,
                            confirmed_by_user=True,
                        )
                else:
                    for a in completed_audits:
                        dc = domain_classifier.classify_audit(db, inv.organization_id, a)
                        detected_domains_set.update(dc.selected_domains or dc.detected_domains or [])
                    effective_domains = sorted(detected_domains_set) or ["business_operations"]

                domain_engine_results: list[dict] = []
                kg_summary: dict = {"entities_count": 0, "relationships_count": 0}
                if run_domain_engines and completed_audits:
                    await streaming_service.emit(
                        investigation_id,
                        "stage_started",
                        {
                            "stage_key": "domain_intelligence",
                            "stage_name": "Running domain intelligence & knowledge graph",
                            "message": f"Executing domain engines for {', '.join(effective_domains)}...",
                        },
                    )
                    domain_engine_results = await run_selected_engines(
                        db, inv.organization_id, investigation_id, completed_audits, effective_domains
                    )
                    kg_summary = knowledge_graph_service.build_for_investigation(
                        db, inv.organization_id, investigation_id, completed_audits
                    )
                    await streaming_service.emit(
                        investigation_id,
                        "stage_completed",
                        {
                            "stage_key": "domain_intelligence",
                            "stage_name": "Running domain intelligence & knowledge graph",
                            "message": f"Ran {len(domain_engine_results)} domain engine(s); mapped {kg_summary.get('entities_count', 0)} KG entities.",
                        },
                    )

                # Stage 3: Cross-document comparison, evidence matching, missing info & unsupported claims
                await streaming_service.emit(
                    investigation_id,
                    "stage_started",
                    {
                        "stage_key": "cross_document_analysis",
                        "stage_name": "Comparing claims & evidence across documents",
                        "message": "Detecting supporting evidence, contradictions, neutral links, gaps & unsupported claims...",
                    },
                )

                raw_findings = await cross_document_service.analyze_cross_document(
                    db, investigation_id, completed_doc_records
                )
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
                    await asyncio.sleep(0.01)
                db.commit()

                await streaming_service.emit(
                    investigation_id,
                    "stage_completed",
                    {
                        "stage_key": "cross_document_analysis",
                        "stage_name": "Comparing claims & evidence across documents",
                        "message": f"Generated {len(raw_findings)} prioritized cross-document finding(s).",
                    },
                )

                # Stage 4: Consolidated investigation assessment
                await streaming_service.emit(
                    investigation_id,
                    "stage_started",
                    {
                        "stage_key": "consolidated_assessment",
                        "stage_name": "Synthesizing consolidated assessment",
                        "message": "Consolidating cross-document evidence balances and recommendations...",
                    },
                )

                supporting_cnt = sum(1 for f in raw_findings if f["finding_type"] == "cross_doc_evidence")
                contradictions = sum(1 for f in raw_findings if f["finding_type"] == "cross_doc_contradiction")
                neutral_cnt = sum(1 for f in raw_findings if f["finding_type"] == "cross_doc_neutral")
                missing_cnt = sum(1 for f in raw_findings if f["finding_type"] == "cross_doc_missing_info")
                unsupported_cnt = sum(1 for f in raw_findings if f["finding_type"] == "unsupported_claim")
                critical_or_high = sum(1 for f in raw_findings if f["risk_category"] in ("Critical", "High"))
                domain_findings_total = sum(int(r.get("findings_count", 0)) for r in domain_engine_results)

                if contradictions >= 2 or critical_or_high >= 2:
                    overall = "Significant concerns"
                elif (
                    contradictions >= 1
                    or unsupported_cnt >= 1
                    or missing_cnt >= 1
                    or failed_documents
                    or len(raw_findings) >= 1
                ):
                    overall = "Review required"
                else:
                    overall = "Evidence-supported"

                total_claims = (
                    int(
                        db.query(func.count(Claim.id))
                        .filter(Claim.audit_id.in_([a.id for a in completed_audits]))
                        .scalar()
                        or 0
                    )
                    if completed_audits
                    else 0
                )

                narrative = (
                    f"Analyzed {len(completed_doc_records)}/{len(doc_records)} document(s) covering {total_claims} extracted claim(s): "
                    f"{contradictions} contradiction(s), {supporting_cnt} supporting cross-document link(s), "
                    f"{neutral_cnt} neutral reference(s), {missing_cnt} information gap(s), "
                    f"{unsupported_cnt} unsupported claim(s), and {domain_findings_total} domain engine finding(s)."
                )
                if failed_documents:
                    narrative += f" Warning: {len(failed_documents)} document(s) failed individual extraction."

                inv.assessment = overall
                inv.processing_status = "completed"
                inv.completed_at = datetime.now(timezone.utc)
                inv.summary_data = {
                    "execution_mode": effective_mode,
                    "selected_domains": effective_domains,
                    "documents_count": len(doc_records),
                    "completed_documents_count": len(completed_doc_records),
                    "failed_documents": failed_documents,
                    "total_claims": total_claims,
                    "cross_doc_findings": len(raw_findings),
                    "supporting_evidence_count": supporting_cnt,
                    "contradictions": contradictions,
                    "neutral_evidence_count": neutral_cnt,
                    "missing_information_count": missing_cnt,
                    "unsupported_claims_count": unsupported_cnt,
                    "domain_findings_count": domain_findings_total,
                    "domain_engines": [
                        {
                            "domain_key": r.get("domain_key"),
                            "engine_name": r.get("engine_name"),
                            "status": r.get("status"),
                            "findings_count": r.get("findings_count", 0),
                        }
                        for r in domain_engine_results
                    ],
                    "knowledge_graph": {
                        "entities_count": kg_summary.get("entities_count", 0),
                        "relationships_count": kg_summary.get("relationships_count", 0),
                    },
                    "consolidated_narrative": narrative,
                }
                recs = []
                if contradictions > 0:
                    recs.append(
                        {
                            "priority": "high",
                            "title": f"Reconcile {contradictions} cross-document contradiction(s)",
                            "action": "Inspect conflicting figures and page citations across source documents before approval.",
                        }
                    )
                if unsupported_cnt > 0 or missing_cnt > 0:
                    recs.append(
                        {
                            "priority": "medium",
                            "title": f"Address {unsupported_cnt} unsupported claim(s) and {missing_cnt} documentation gap(s)",
                            "action": "Request primary corroborating records and sign-off documentation.",
                        }
                    )
                if failed_documents:
                    recs.append(
                        {
                            "priority": "high",
                            "title": f"Re-check {len(failed_documents)} failed document upload(s)",
                            "action": "Verify file readability or OCR requirements for failed files.",
                        }
                    )
                if not recs:
                    recs.append(
                        {
                            "priority": "low",
                            "title": f"Review {len(raw_findings)} cross-document finding(s) before human sign-off",
                            "action": "Confirm findings and record final human approval decision.",
                        }
                    )
                inv.recommendations = recs

                with integrity_service.lock_scope_for_events(db, "investigation", investigation_id):
                    investigation_event_service.record_event(
                        db,
                        investigation_id,
                        "investigation_completed",
                        f"Multi-document investigation completed: {overall} ({len(raw_findings)} findings)",
                        actor=actor_email,
                        details={"assessment": overall, "summary": inv.summary_data},
                        commit=False,
                    )
                    db.commit()

                if create_assisted_plan and effective_mode == "assisted" and completed_audits:
                    from app.services.orchestrator.orchestrator_service import orchestrator_service

                    await orchestrator_service.create_plan(
                        db=db,
                        organization_id=inv.organization_id,
                        investigation=inv,
                        mode="assisted",
                        requested_domains=effective_domains,
                        actor_email=actor_email,
                    )

                await streaming_service.emit(
                    investigation_id,
                    "stage_completed",
                    {
                        "stage_key": "consolidated_assessment",
                        "stage_name": "Synthesizing consolidated assessment",
                        "message": f"Assessment: {overall}.",
                    },
                )
                if emit_terminal:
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
                if emit_terminal:
                    await streaming_service.emit(investigation_id, "audit_failed", {"error": str(exc)})
                else:
                    raise
            finally:
                db.close()


investigation_service = InvestigationService()
