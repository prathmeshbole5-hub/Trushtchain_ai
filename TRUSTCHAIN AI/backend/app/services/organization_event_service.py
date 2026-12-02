import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from sqlalchemy.orm import Session
from app.models.security import OrganizationEvent
from app.services.integrity_service import integrity_service


class OrganizationEventService:
    """
    Maintains an immutable, SHA-256 hash-chained OrganizationEvent log scoped
    exclusively to organization-level administrative and security operations.
    """

    def _build_and_add_event(
        self,
        db: Session,
        organization_id: str,
        event_type: str,
        message: str,
        actor: str,
        details: dict[str, Any],
        ts: datetime,
    ) -> OrganizationEvent:
        seq, payload_hash, prev_hash, curr_hash = integrity_service.compute_organization_event_hashes(
            db=db,
            organization_id=organization_id,
            event_type=event_type,
            actor=actor,
            message=message,
            details=details,
            timestamp=ts,
        )
        ev = OrganizationEvent(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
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
        organization_id: str,
        event_type: str,
        message: str,
        actor: str = "system",
        details: Optional[dict[str, Any]] = None,
        timestamp: Optional[datetime] = None,
        commit: bool = True,
    ) -> OrganizationEvent:
        ts = timestamp or datetime.now(timezone.utc)
        clean_details = details or {}
        if commit:
            with integrity_service.lock_scope_for_events(db, "organization", organization_id):
                ev = self._build_and_add_event(
                    db, organization_id, event_type, message, actor, clean_details, ts
                )
                db.commit()
                db.refresh(ev)
                return ev

        ev = self._build_and_add_event(
            db, organization_id, event_type, message, actor, clean_details, ts
        )
        db.flush()
        return ev

    def list_events(self, db: Session, organization_id: str) -> list[OrganizationEvent]:
        return (
            db.query(OrganizationEvent)
            .filter(OrganizationEvent.organization_id == organization_id)
            .order_by(OrganizationEvent.sequence_number.asc(), OrganizationEvent.timestamp.asc())
            .all()
        )


organization_event_service = OrganizationEventService()
