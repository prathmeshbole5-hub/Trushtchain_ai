import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.models.audit import (
    Audit,
    AuditEvent,
    AuditIssue,
    AuditStage,
    Claim,
    Evidence,
    MissingInformation,
)
from app.schemas.audit import AuditEventOut, AuditStageOut, DecisionTraceOut
from app.services.integrity_service import integrity_service


class DecisionTraceService:
    """
    Maintains an immutable, SHA-256 hash-chained audit event log and generates
    a reproducible, structured Decision Trace for every audit.
    """

    def record_event(
        self,
        db: Session,
        audit_id: str,
        event_type: str,
        message: str,
        actor: str = "system",
        details: Optional[dict[str, Any]] = None,
        timestamp: Optional[datetime] = None,
        commit: bool = True,
    ) -> AuditEvent:
        ts = timestamp or datetime.now(timezone.utc)
        clean_details = details or {}
        if commit:
            with integrity_service.lock_scope_for_events(db, "audit", audit_id):
                seq, payload_hash, prev_hash, curr_hash = integrity_service.compute_event_hashes(
                    db=db,
                    audit_id=audit_id,
                    event_type=event_type,
                    actor=actor,
                    message=message,
                    details=clean_details,
                    timestamp=ts,
                )
                ev = AuditEvent(
                    id=str(uuid.uuid4()),
                    audit_id=audit_id,
                    event_type=event_type,
                    actor=actor,
                    message=message,
                    details=clean_details,
                    timestamp=ts,
                    sequence_number=seq,
                    payload_hash=payload_hash,
                    previous_hash=prev_hash,
                    current_hash=curr_hash,
                )
                db.add(ev)
                db.commit()
                db.refresh(ev)
                return ev

        seq, payload_hash, prev_hash, curr_hash = integrity_service.compute_event_hashes(
            db=db,
            audit_id=audit_id,
            event_type=event_type,
            actor=actor,
            message=message,
            details=clean_details,
            timestamp=ts,
        )
        ev = AuditEvent(
            id=str(uuid.uuid4()),
            audit_id=audit_id,
            event_type=event_type,
            actor=actor,
            message=message,
            details=clean_details,
            timestamp=ts,
            sequence_number=seq,
            payload_hash=payload_hash,
            previous_hash=prev_hash,
            current_hash=curr_hash,
        )
        db.add(ev)
        db.flush()
        return ev

    def build_trace(self, db: Session, audit: Audit) -> DecisionTraceOut:
        row = db.execute(
            select(
                select(func.count(Claim.id)).where(Claim.audit_id == audit.id).scalar_subquery(),
                select(func.count(Evidence.id)).where(Evidence.audit_id == audit.id).scalar_subquery(),
                select(func.count(AuditIssue.id)).where(AuditIssue.audit_id == audit.id).scalar_subquery(),
                select(func.count(MissingInformation.id)).where(MissingInformation.audit_id == audit.id).scalar_subquery(),
            )
        ).first()
        claims_count, evidence_count, issues_count, missing_count = (
            int(row[0] or 0),
            int(row[1] or 0),
            int(row[2] or 0),
            int(row[3] or 0),
        ) if row else (0, 0, 0, 0)
        stages = (
            db.query(AuditStage)
            .filter(AuditStage.audit_id == audit.id)
            .order_by(AuditStage.stage_order)
            .all()
        )
        events = (
            db.query(AuditEvent)
            .filter(AuditEvent.audit_id == audit.id)
            .order_by(AuditEvent.timestamp)
            .all()
        )

        # Backfill readable timeline events from stored timestamps if this is a Phase 1 audit
        if not events:
            synthesized = [
                AuditEvent(
                    id=str(uuid.uuid4()),
                    audit_id=audit.id,
                    event_type="document_uploaded",
                    actor="user",
                    message=f"Uploaded {audit.document_filename} ({audit.file_type.upper()})",
                    details={"file_size": audit.file_size},
                    timestamp=audit.upload_timestamp,
                )
            ]
            for st in stages:
                if st.completed_at:
                    synthesized.append(
                        AuditEvent(
                            id=str(uuid.uuid4()),
                            audit_id=audit.id,
                            event_type=st.stage_key,
                            actor="system",
                            message=st.message or st.stage_name,
                            details=st.metrics or {},
                            timestamp=st.completed_at,
                        )
                    )
            events = sorted(synthesized, key=lambda e: e.timestamp)

        duration: Optional[float] = None
        if audit.started_at and audit.completed_at:
            duration = round((audit.completed_at - audit.started_at).total_seconds(), 2)

        structured_record = {
            "audit_id": audit.id,
            "document_id": audit.id,
            "document": audit.document_filename,
            "document_hash": audit.document_hash,
            "assessment": audit.assessment,
            "claims_analyzed": claims_count,
            "evidence_matched": evidence_count,
            "contradictions_detected": issues_count,
            "missing_information": missing_count,
            "analysis_mode": audit.analysis_mode,
            "model_provider": audit.model_provider or ("heuristic" if audit.analysis_mode == "heuristic_fallback" else "configured_llm"),
            "model_name": audit.model_name,
            "model_version": audit.model_version or "1.0",
            "prompt_version": audit.prompt_version or "v1.0-phase2",
            "audit_status": audit.processing_status,
            "audit_timestamp": audit.upload_timestamp.isoformat(),
            "processing_duration_seconds": duration,
        }

        return DecisionTraceOut(
            audit_id=audit.id,
            document_id=audit.id,
            document=audit.document_filename,
            document_hash=audit.document_hash,
            document_metadata=audit.document_metadata or {},
            assessment=audit.assessment,
            claims_analyzed=claims_count,
            evidence_matched=evidence_count,
            contradictions_detected=issues_count,
            missing_information=missing_count,
            analysis_mode=audit.analysis_mode,
            model_provider=structured_record["model_provider"],
            model_name=audit.model_name,
            model_version=audit.model_version or "1.0",
            prompt_version=audit.prompt_version or "v1.0-phase2",
            audit_timestamp=audit.upload_timestamp,
            completed_at=audit.completed_at,
            processing_duration_seconds=duration,
            audit_status=audit.processing_status,
            stages=[AuditStageOut.model_validate(s) for s in stages],
            events=[AuditEventOut.model_validate(e) for e in events],
            structured_record=structured_record,
        )


decision_trace_service = DecisionTraceService()
