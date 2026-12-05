import asyncio
import hashlib
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from app.core.config import settings
from app.core.llm_provider import llm_provider
from app.database.session import SessionLocal
from app.models.audit import (
    Audit,
    AuditIssue,
    AuditStage,
    Claim,
    DocumentChunk,
    Evidence,
    MissingInformation,
)
from app.services.audit_assessment_service import audit_assessment_service
from app.services.claim_extraction_service import claim_extraction_service
from app.services.contradiction_service import contradiction_service
from app.services.decision_trace_service import decision_trace_service
from app.services.document_service import document_service
from app.services.evidence_service import evidence_service
from app.services.missing_information_service import missing_information_service
from app.services.nli_verification_service import nli_verification_service
from app.services.provenance_service import provenance_service
from app.services.semantic_retrieval_service import semantic_retrieval_service
from app.services.storage_service import storage_service
from app.services.streaming_service import streaming_service


STAGE_DEFINITIONS = [
    (1, "document_received", "Document received"),
    (2, "extracting_content", "Extracting document content"),
    (3, "identifying_claims", "Identifying important claims"),
    (4, "categorizing_claims", "Categorizing claims"),
    (5, "matching_evidence", "Matching claims with evidence"),
    (6, "checking_inconsistencies", "Checking inconsistencies"),
    (7, "evaluating_missing_info", "Evaluating missing information"),
    (8, "generating_assessment", "Generating audit assessment"),
]


def initialize_audit_stages(db, audit_id: str, commit: bool = True) -> None:
    for order, key, name in STAGE_DEFINITIONS:
        db.add(
            AuditStage(
                id=str(uuid.uuid4()),
                audit_id=audit_id,
                stage_order=order,
                stage_key=key,
                stage_name=name,
                status="pending",
            )
        )
    if commit:
        db.commit()
    else:
        db.flush()


class AuditPipelineService:
    """
    Executes the full 8-stage TrustChain AI audit pipeline asynchronously,
    persisting all findings to SQLite and emitting real-time SSE events.
    """

    async def run_pipeline(self, audit_id: str) -> None:
        streaming_service.reset_audit_stream(audit_id)
        db = SessionLocal()
        try:
            audit = db.query(Audit).filter(Audit.id == audit_id).first()
            if not audit:
                return

            audit.processing_status = "processing"
            audit.started_at = datetime.now(timezone.utc)
            audit.error_message = None
            active_provider, active_model = llm_provider.resolve_active_provider()
            audit.model_provider = active_provider
            audit.model_name = active_model
            if not audit.document_hash and not str(audit.file_path).startswith("s3://") and Path(audit.file_path).exists():
                audit.document_hash = hashlib.sha256(Path(audit.file_path).read_bytes()).hexdigest()
            stage_map = {
                s.stage_key: s
                for s in db.query(AuditStage).filter(AuditStage.audit_id == audit_id).all()
            }
            decision_trace_service.record_event(
                db, audit_id, "audit_started", f"Started audit pipeline for {audit.document_filename}", commit=False
            )

            # Stage 1: Document received
            await self._start_stage(db, audit_id, "document_received", f"Received {audit.document_filename}", stage_map=stage_map, commit=False)
            await self._complete_stage(
                db,
                audit_id,
                "document_received",
                f"Validated {audit.file_type.upper()} file ({audit.file_size:,} bytes)",
                {"file_size": audit.file_size, "file_type": audit.file_type},
                stage_map=stage_map,
                commit=True,
            )

            # Stage 2: Extracting document content
            await self._start_stage(db, audit_id, "extracting_content", "Parsing pages, text blocks, and structure...", stage_map=stage_map)
            if str(audit.file_path).startswith("s3://"):
                file_bytes = await asyncio.to_thread(
                    storage_service.read_document,
                    audit.file_path,
                    audit.organization_id,
                )
                if not audit.document_hash:
                    audit.document_hash = hashlib.sha256(file_bytes).hexdigest()
                    db.commit()
                with tempfile.TemporaryDirectory() as tmp_dir:
                    safe_tmp_name = Path(audit.document_filename or f"{audit.id}.{audit.file_type}").name
                    tmp_path = Path(tmp_dir) / safe_tmp_name
                    tmp_path.write_bytes(file_bytes)
                    structured_doc = await asyncio.to_thread(
                        document_service.process_file,
                        audit.id,
                        tmp_path,
                        audit.document_filename,
                        audit.file_type,
                    )
            else:
                structured_doc = await asyncio.to_thread(
                    document_service.process_file,
                    audit.id,
                    Path(audit.file_path),
                    audit.document_filename,
                    audit.file_type,
                )

            audit.page_count = structured_doc.page_count
            audit.document_metadata = structured_doc.metadata
            audit.extraction_quality = structured_doc.metadata.get("extraction_quality", {})
            audit.embedding_model = semantic_retrieval_service.backend_name
            audit.nli_model = nli_verification_service.backend_name
            audit.retrieval_config = {
                "top_k": settings.RETRIEVAL_TOP_K,
                "tfidf_weight": settings.TFIDF_WEIGHT,
                "semantic_weight": settings.SEMANTIC_WEIGHT,
            }
            db.query(DocumentChunk).filter(DocumentChunk.audit_id == audit_id).delete()
            chunk_objs = [
                DocumentChunk(
                    id=str(uuid.uuid4()),
                    audit_id=audit_id,
                    chunk_index=ch.chunk_index,
                    page_number=ch.page_number,
                    section_title=ch.section_title,
                    text=ch.text,
                    char_count=ch.char_count,
                )
                for ch in structured_doc.chunks
            ]
            db.add_all(chunk_objs)

            eq = audit.extraction_quality or {}
            ocr_note = (
                f" (OCR applied on {len(eq.get('ocr_pages', []))} page(s))"
                if eq.get("ocr_used")
                else ""
            )
            await self._complete_stage(
                db,
                audit_id,
                "extracting_content",
                f"Extracted {structured_doc.page_count} page(s) into {len(structured_doc.chunks)} evidence chunks{ocr_note}",
                {
                    "pages": structured_doc.page_count,
                    "chunks": len(structured_doc.chunks),
                    "ocr_used": bool(eq.get("ocr_used")),
                    "tables": eq.get("tables_extracted", 0),
                },
                stage_map=stage_map,
                commit=True,
            )

            # Stage 3: Identifying important claims
            await self._start_stage(db, audit_id, "identifying_claims", "Scanning report for auditable claims and figures...", stage_map=stage_map)
            extracted_claims, analysis_mode = await claim_extraction_service.extract_claims(structured_doc)
            audit.analysis_mode = analysis_mode

            await self._complete_stage(
                db,
                audit_id,
                "identifying_claims",
                f"Identified {len(extracted_claims)} auditable claim(s)",
                {"claims_count": len(extracted_claims), "analysis_mode": analysis_mode},
                stage_map=stage_map,
                commit=True,
            )

            # Stage 4: Categorizing claims
            await self._start_stage(db, audit_id, "categorizing_claims", "Classifying claims by domain, entities, and priority...", stage_map=stage_map, commit=False)
            db.query(Claim).filter(Claim.audit_id == audit_id).delete()
            claim_id_by_code: dict[str, str] = {}
            category_counts: dict[str, int] = {}
            claim_objs: list[Claim] = []

            for c in extracted_claims:
                cid = str(uuid.uuid4())
                claim_id_by_code[c.claim_code] = cid
                category_counts[c.category] = category_counts.get(c.category, 0) + 1
                claim_objs.append(
                    Claim(
                        id=cid,
                        audit_id=audit_id,
                        claim_code=c.claim_code,
                        text=c.text,
                        category=c.category,
                        page_number=c.page_number,
                        original_context=c.original_context,
                        numerical_values=c.numerical_values,
                        entities=c.entities,
                        dates=c.dates,
                        priority=c.priority,
                        status="Unverified",
                        extraction_metadata=c.extraction_metadata,
                    )
                )
            db.add_all(claim_objs)

            await self._complete_stage(
                db,
                audit_id,
                "categorizing_claims",
                f"Categorized {len(extracted_claims)} claims across {len(category_counts)} categories",
                {"categories": category_counts},
                stage_map=stage_map,
                commit=True,
            )

            # Stream progressive claim discoveries without artificial blocking sleeps
            for c in extracted_claims[:12]:
                await streaming_service.emit(
                    audit_id,
                    "finding_discovered",
                    {
                        "kind": "claim",
                        "code": c.claim_code,
                        "title": f"{c.category} Claim (Page {c.page_number or '?'})",
                        "summary": c.text,
                        "priority": c.priority,
                        "page_number": c.page_number,
                    },
                )
            await streaming_service.emit(
                audit_id,
                "claims_extracted",
                {"total_claims": len(extracted_claims), "categories": category_counts},
            )

            # Stages 5, 6, 7 are independent once extracted_claims exist: execute concurrently
            await self._start_stage(db, audit_id, "checking_inconsistencies", "Cross-checking figures, dates, and statements...", stage_map=stage_map, commit=False)
            await self._start_stage(db, audit_id, "evaluating_missing_info", "Evaluating methodology, calculations, and supporting gaps...", stage_map=stage_map, commit=False)
            await self._start_stage(
                db,
                audit_id,
                "matching_evidence",
                f"Running hybrid retrieval ({semantic_retrieval_service.backend_name}) & NLI ({nli_verification_service.backend_name})...",
                stage_map=stage_map,
                commit=True,
            )
            evidence_matches, issues, missing_items = await asyncio.gather(
                evidence_service.match_evidence(extracted_claims, structured_doc.chunks, audit.document_filename),
                contradiction_service.detect_contradictions(extracted_claims),
                missing_information_service.detect_missing_information(structured_doc, extracted_claims),
            )

            # Compute final assessment in-memory before persisting results & stage completions
            eval_result = audit_assessment_service.evaluate(
                claims=extracted_claims,
                evidence_matches=evidence_matches,
                issues=issues,
                missing_items=missing_items,
                analysis_mode=analysis_mode,
            )
            outcomes = eval_result["claim_outcomes"]
            for db_c in claim_objs:
                if db_c.claim_code in outcomes:
                    db_c.status, db_c.explanation = outcomes[db_c.claim_code]

            # Persist Stage 5, 6, 7 entities and Stage 8 assessment together cleanly
            db.query(Evidence).filter(Evidence.audit_id == audit_id).delete()
            evidence_objs = [
                Evidence(
                    id=str(uuid.uuid4()),
                    audit_id=audit_id,
                    claim_id=claim_id_by_code[ev.claim_code],
                    evidence_code=ev.evidence_code,
                    evidence_text=ev.evidence_text,
                    source_document=ev.source_document,
                    page_number=ev.page_number,
                    relationship_type=ev.relationship_type,
                    similarity_score=ev.similarity_score,
                    tfidf_score=ev.tfidf_score,
                    semantic_score=ev.semantic_score,
                    hybrid_score=ev.hybrid_score,
                    retrieval_method=ev.retrieval_method,
                    nli_label=ev.nli_label,
                    nli_entailment_score=ev.nli_entailment_score,
                    nli_contradiction_score=ev.nli_contradiction_score,
                    nli_neutral_score=ev.nli_neutral_score,
                    nli_model_name=ev.nli_model_name,
                    verification_status=ev.verification_status,
                    rationale=ev.rationale,
                    source_metadata=ev.source_metadata,
                )
                for ev in evidence_matches
                if ev.claim_code in claim_id_by_code
            ]
            db.add_all(evidence_objs)

            db.query(AuditIssue).filter(AuditIssue.audit_id == audit_id).delete()
            db.add_all([
                AuditIssue(
                    id=str(uuid.uuid4()),
                    audit_id=audit_id,
                    issue_code=iss.issue_code,
                    issue_type=iss.issue_type,
                    title=iss.title,
                    description=iss.description,
                    explanation=iss.explanation,
                    related_claims=iss.related_claims,
                    page_references=iss.page_references,
                    conflicting_values=iss.conflicting_values,
                    priority=iss.priority,
                    review_status=iss.review_status,
                    what_to_review=iss.what_to_review,
                )
                for iss in issues
            ])

            db.query(MissingInformation).filter(MissingInformation.audit_id == audit_id).delete()
            db.add_all([
                MissingInformation(
                    id=str(uuid.uuid4()),
                    audit_id=audit_id,
                    gap_code=gap.gap_code,
                    title=gap.title,
                    description=gap.description,
                    why_it_matters=gap.why_it_matters,
                    category=gap.category,
                    priority=gap.priority,
                    related_claims=gap.related_claims,
                    page_context=gap.page_context,
                    availability_note=gap.availability_note,
                )
                for gap in missing_items
            ])

            await self._complete_stage(
                db,
                audit_id,
                "matching_evidence",
                f"Matched {len(evidence_matches)} evidence excerpt(s) across claims",
                {"evidence_count": len(evidence_matches)},
                stage_map=stage_map,
                commit=False,
            )
            await self._complete_stage(
                db,
                audit_id,
                "checking_inconsistencies",
                f"Flagged {len(issues)} potential contradiction(s) for review",
                {"issues_count": len(issues)},
                stage_map=stage_map,
                commit=False,
            )
            await self._complete_stage(
                db,
                audit_id,
                "evaluating_missing_info",
                f"Identified {len(missing_items)} potential information gap(s)",
                {"missing_count": len(missing_items)},
                stage_map=stage_map,
                commit=False,
            )

            audit.assessment = eval_result["overall_assessment"]
            audit.summary_data = eval_result["summary"]
            audit.recommendations = eval_result["recommendations"]
            audit.processing_status = "completed"
            audit.completed_at = datetime.now(timezone.utc)

            await self._start_stage(db, audit_id, "generating_assessment", "Synthesizing explainable audit assessment...", stage_map=stage_map, commit=False)
            provenance_service.populate_for_audit(
                db,
                audit,
                claims=claim_objs,
                evidence_items=evidence_objs,
                chunks=chunk_objs,
            )
            decision_trace_service.record_event(
                db,
                audit_id,
                "audit_completed",
                f"Audit completed with assessment: {audit.assessment}",
                details={"claims": len(extracted_claims), "issues": len(issues), "missing": len(missing_items)},
                commit=False,
            )
            await self._complete_stage(
                db,
                audit_id,
                "generating_assessment",
                f"Assessment complete: {audit.assessment}",
                {"assessment": audit.assessment},
                stage_map=stage_map,
                commit=True,
            )

            for ev in evidence_matches[:10]:
                await streaming_service.emit(
                    audit_id,
                    "finding_discovered",
                    {
                        "kind": "evidence",
                        "code": ev.evidence_code,
                        "title": f"{ev.relationship_type} evidence for {ev.claim_code} (p.{ev.page_number or '?'})",
                        "summary": ev.evidence_text[:180],
                        "relationship": ev.relationship_type,
                        "page_number": ev.page_number,
                    },
                )
            await streaming_service.emit(audit_id, "evidence_found", {"total_evidence": len(evidence_matches)})
            for iss in issues:
                await streaming_service.emit(
                    audit_id,
                    "contradiction_detected",
                    {
                        "kind": "contradiction",
                        "code": iss.issue_code,
                        "title": iss.title,
                        "summary": iss.description,
                        "priority": iss.priority,
                        "page_references": iss.page_references,
                    },
                )
            for gap in missing_items:
                await streaming_service.emit(
                    audit_id,
                    "missing_information_detected",
                    {
                        "kind": "missing_info",
                        "code": gap.gap_code,
                        "title": gap.title,
                        "summary": gap.description,
                        "priority": gap.priority,
                    },
                )
            await streaming_service.emit(
                audit_id,
                "audit_completed",
                {
                    "assessment": audit.assessment,
                    "summary": audit.summary_data,
                },
            )

        except Exception as exc:
            db.rollback()
            audit = db.query(Audit).filter(Audit.id == audit_id).first()
            if audit:
                audit.processing_status = "failed"
                audit.error_message = str(exc)
                audit.completed_at = datetime.now(timezone.utc)
                current_stage = (
                    db.query(AuditStage)
                    .filter(AuditStage.audit_id == audit_id, AuditStage.status == "in_progress")
                    .first()
                )
                if current_stage:
                    current_stage.status = "failed"
                    current_stage.message = str(exc)
                    current_stage.completed_at = datetime.now(timezone.utc)
                db.commit()
            await streaming_service.emit(audit_id, "audit_failed", {"error": str(exc)})
        finally:
            db.close()

    async def _start_stage(
        self,
        db,
        audit_id: str,
        stage_key: str,
        message: str,
        stage_map: dict[str, AuditStage] | None = None,
        commit: bool = True,
    ) -> None:
        stage = (
            stage_map.get(stage_key)
            if stage_map is not None
            else db.query(AuditStage).filter(AuditStage.audit_id == audit_id, AuditStage.stage_key == stage_key).first()
        )
        if stage:
            stage.status = "in_progress"
            stage.started_at = datetime.now(timezone.utc)
            stage.message = message
            if commit:
                db.commit()
            await streaming_service.emit(
                audit_id,
                "stage_started",
                {
                    "stage_order": stage.stage_order,
                    "stage_key": stage.stage_key,
                    "stage_name": stage.stage_name,
                    "message": message,
                },
            )

    async def _complete_stage(
        self,
        db,
        audit_id: str,
        stage_key: str,
        message: str,
        metrics: dict | None = None,
        stage_map: dict[str, AuditStage] | None = None,
        commit: bool = True,
    ) -> None:
        stage = (
            stage_map.get(stage_key)
            if stage_map is not None
            else db.query(AuditStage).filter(AuditStage.audit_id == audit_id, AuditStage.stage_key == stage_key).first()
        )
        if stage:
            stage.status = "completed"
            stage.completed_at = datetime.now(timezone.utc)
            stage.message = message
            stage.metrics = metrics or {}
            if commit:
                db.commit()
            await streaming_service.emit(
                audit_id,
                "stage_completed",
                {
                    "stage_order": stage.stage_order,
                    "stage_key": stage.stage_key,
                    "stage_name": stage.stage_name,
                    "message": message,
                    "metrics": metrics or {},
                },
            )


audit_pipeline_service = AuditPipelineService()
