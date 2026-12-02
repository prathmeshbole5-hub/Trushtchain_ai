import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from sqlalchemy.orm import Session
from app.models.investigation import InvestigationEvent
from app.schemas.audit import AuditEventOut
from app.services.integrity_service import integrity_service


class InvestigationEventService:
    """
    Maintains an immutable, SHA-256 hash-chained InvestigationEvent log scoped
    exclusively to multi-document investigations.
    """

    def _build_and_add_event(
        self,
        db: Session,
        investigation_id: str,
        event_type: str,
        message: str,
        actor: str,
        details: dict[str, Any],
        ts: datetime,
    ) -> InvestigationEvent:
        seq, payload_hash, prev_hash, curr_hash = integrity_service.compute_investigation_event_hashes(
            db=db,
            investigation_id=investigation_id,
            event_type=event_type,
            actor=actor,
            message=message,
            details=details,
            timestamp=ts,
        )
        ev = InvestigationEvent(
            id=str(uuid.uuid4()),
            investigation_id=investigation_id,
            event_type=event_type,
            actor=actor,
            message=message,
            details=details,
            timestamp=ts,
            sequence_number=seq,
            payload_hash=payload_hash,
            previous_hash=prev_hash,
            current_hash=curr_hash,
        )
        db.add(ev)
        return ev

    def record_event(
        self,
        db: Session,
        investigation_id: str,
        event_type: str,
        message: str,
        actor: str = "system",
        details: Optional[dict[str, Any]] = None,
        timestamp: Optional[datetime] = None,
        commit: bool = True,
    ) -> InvestigationEvent:
        ts = timestamp or datetime.now(timezone.utc)
        clean_details = details or {}
        if commit:
            with integrity_service.lock_scope_for_events(db, "investigation", investigation_id):
                ev = self._build_and_add_event(
                    db, investigation_id, event_type, message, actor, clean_details, ts
                )
                db.commit()
                db.refresh(ev)
                return ev

        ev = self._build_and_add_event(
            db, investigation_id, event_type, message, actor, clean_details, ts
        )
        db.flush()
        return ev

    def list_events(self, db: Session, investigation_id: str) -> list[InvestigationEvent]:
        return (
            db.query(InvestigationEvent)
            .filter(InvestigationEvent.investigation_id == investigation_id)
            .order_by(InvestigationEvent.sequence_number.asc(), InvestigationEvent.timestamp.asc())
            .all()
        )

    @staticmethod
    def to_event_out(ev: InvestigationEvent) -> AuditEventOut:
        return AuditEventOut(
            id=ev.id,
            audit_id=ev.investigation_id,
            event_type=ev.event_type,
            actor=ev.actor,
            message=ev.message,
            details=ev.details or {},
            timestamp=ev.timestamp,
        )


investigation_event_service = InvestigationEventService()
