import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Literal, Optional
from sqlalchemy.orm import Session
from app.core.config import settings
from app.models.audit import Audit, AuditEvent
from app.models.investigation import Investigation, InvestigationEvent
from app.models.security import IntegrityCheckpoint


GENESIS_HASH = "0" * 64
ScopeType = Literal["audit", "investigation"]


class IntegrityService:
    """
    Cryptographic SHA-256 hash-chaining and verification for AuditEvent and
    InvestigationEvent records, plus scope-separated HMAC-SHA256 checkpoints.
    """

    @staticmethod
    def _canonical_event_payload(
        scope_field: str,
        scope_id: str,
        sequence_number: int,
        event_type: str,
        actor: str,
        message: str,
        details: dict[str, Any],
        timestamp_iso: str,
    ) -> str:
        obj = {
            scope_field: scope_id,
            "sequence_number": sequence_number,
            "event_type": event_type,
            "actor": actor,
            "message": message,
            "details": details or {},
            "timestamp": timestamp_iso,
        }
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)

    @staticmethod
    def canonical_payload(
        audit_id: str,
        sequence_number: int,
        event_type: str,
        actor: str,
        message: str,
        details: dict[str, Any],
        timestamp_iso: str,
    ) -> str:
        """Canonical JSON payload for document audit events (preserved format)."""
        return IntegrityService._canonical_event_payload(
            "audit_id",
            audit_id,
            sequence_number,
            event_type,
            actor,
            message,
            details,
            timestamp_iso,
        )

    @staticmethod
    def canonical_investigation_payload(
        investigation_id: str,
        sequence_number: int,
        event_type: str,
        actor: str,
        message: str,
        details: dict[str, Any],
        timestamp_iso: str,
    ) -> str:
        """Canonical JSON payload for multi-document investigation events."""
        return IntegrityService._canonical_event_payload(
            "investigation_id",
            investigation_id,
            sequence_number,
            event_type,
            actor,
            message,
            details,
            timestamp_iso,
        )

    @staticmethod
    def sha256_hex(data: str) -> str:
        return hashlib.sha256(data.encode("utf-8")).hexdigest()

    @staticmethod
    def _normalize_ts_iso(timestamp: datetime) -> str:
        ts_utc = (
            timestamp.replace(tzinfo=timezone.utc)
            if timestamp.tzinfo is None
            else timestamp.astimezone(timezone.utc)
        )
        return ts_utc.isoformat()

    @staticmethod
    def _checkpoint_signature(
        scope_id: str,
        scope_type: ScopeType,
        event_count: int,
        head_hash: str,
    ) -> str:
        # Keep existing audit checkpoint signature format intact for backward compatibility
        payload = (
            f"investigation:{scope_id}:{event_count}:{head_hash}"
            if scope_type == "investigation"
            else f"{scope_id}:{event_count}:{head_hash}"
        )
        return hmac.new(
            settings.JWT_SECRET_KEY.encode("utf-8"),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def _compute_hashes_from_last(
        self,
        last_event: Optional[Any],
        scope_id: str,
        event_type: str,
        actor: str,
        message: str,
        details: dict[str, Any],
        timestamp: datetime,
        canonical_fn: Callable[[str, int, str, str, str, dict[str, Any], str], str],
    ) -> tuple[int, str, str, str]:
        seq = (last_event.sequence_number or 0) + 1 if last_event else 1
        prev_hash = (last_event.current_hash or GENESIS_HASH) if last_event else GENESIS_HASH
        ts_iso = self._normalize_ts_iso(timestamp)
        canon = canonical_fn(scope_id, seq, event_type, actor, message, details, ts_iso)
        payload_hash = self.sha256_hex(canon)
        current_hash = self.sha256_hex(f"{prev_hash}:{payload_hash}")
        return seq, payload_hash, prev_hash, current_hash

    def compute_event_hashes(
        self,
        db: Session,
        audit_id: str,
        event_type: str,
        actor: str,
        message: str,
        details: dict[str, Any],
        timestamp: datetime,
    ) -> tuple[int, str, str, str]:
        last = (
            db.query(AuditEvent)
            .filter(AuditEvent.audit_id == audit_id)
            .order_by(AuditEvent.sequence_number.desc(), AuditEvent.timestamp.desc())
            .first()
        )
        return self._compute_hashes_from_last(
            last, audit_id, event_type, actor, message, details, timestamp, self.canonical_payload
        )

    def compute_investigation_event_hashes(
        self,
        db: Session,
        investigation_id: str,
        event_type: str,
        actor: str,
        message: str,
        details: dict[str, Any],
        timestamp: datetime,
    ) -> tuple[int, str, str, str]:
        last = (
            db.query(InvestigationEvent)
            .filter(InvestigationEvent.investigation_id == investigation_id)
            .order_by(InvestigationEvent.sequence_number.desc(), InvestigationEvent.timestamp.desc())
            .first()
        )
        return self._compute_hashes_from_last(
            last,
            investigation_id,
            event_type,
            actor,
            message,
            details,
            timestamp,
            self.canonical_investigation_payload,
        )

    def _resolve_scope_type(
        self, db: Session, scope_id: str, scope_type: Optional[str] = None
    ) -> ScopeType:
        if scope_type is not None:
            if scope_type not in ("audit", "investigation"):
                raise ValueError(f"Unsupported integrity scope_type: {scope_type}")
            return scope_type  # type: ignore[return-value]
        has_audit = db.query(Audit.id).filter(Audit.id == scope_id).first() is not None
        if has_audit:
            return "audit"
        has_inv = db.query(Investigation.id).filter(Investigation.id == scope_id).first() is not None
        if has_inv:
            return "investigation"
        if scope_id.startswith("INV-"):
            return "investigation"
        return "audit"

    def _verify_events(
        self,
        db: Session,
        scope_id: str,
        scope_type: ScopeType,
        events: list[Any],
        scope_attr: str,
        canonical_fn: Callable[[str, int, str, str, str, dict[str, Any], str], str],
    ) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        if not events:
            return {
                "scope_id": scope_id,
                "scope_type": scope_type,
                "status": "no_events",
                "verified": True,
                "events_checked": 0,
                "first_invalid_event": None,
                "expected_hash": None,
                "actual_hash": None,
                "verification_timestamp": now_iso,
                "note": f"No {scope_type} events recorded for this identifier yet.",
            }

        expected_prev = GENESIS_HASH
        expected_seq = 1
        seen_seqs: set[int] = set()

        for ev in events:
            if ev.sequence_number is None or ev.current_hash is None:
                return {
                    "scope_id": scope_id,
                    "scope_type": scope_type,
                    "status": "legacy_unhashed",
                    "verified": False,
                    "events_checked": len(events),
                    "first_invalid_event": ev.id,
                    "expected_hash": "SHA-256 hash",
                    "actual_hash": None,
                    "verification_timestamp": now_iso,
                    "note": "Contains legacy pre-Phase-5 events without hash chain metadata.",
                }

            if ev.sequence_number in seen_seqs or ev.sequence_number != expected_seq:
                return {
                    "scope_id": scope_id,
                    "scope_type": scope_type,
                    "status": "sequence_mismatch",
                    "verified": False,
                    "events_checked": expected_seq,
                    "first_invalid_event": ev.id,
                    "expected_hash": f"seq={expected_seq}",
                    "actual_hash": f"seq={ev.sequence_number}",
                    "verification_timestamp": now_iso,
                    "note": f"Sequence gap or duplicate detected at event {ev.id}.",
                }
            seen_seqs.add(ev.sequence_number)

            if ev.previous_hash != expected_prev:
                return {
                    "scope_id": scope_id,
                    "scope_type": scope_type,
                    "status": "broken_link",
                    "verified": False,
                    "events_checked": expected_seq,
                    "first_invalid_event": ev.id,
                    "expected_hash": expected_prev,
                    "actual_hash": ev.previous_hash,
                    "verification_timestamp": now_iso,
                    "note": f"Previous hash mismatch at sequence {ev.sequence_number}.",
                }

            ts_iso = self._normalize_ts_iso(ev.timestamp)
            canon = canonical_fn(
                getattr(ev, scope_attr),
                ev.sequence_number,
                ev.event_type,
                ev.actor,
                ev.message,
                ev.details or {},
                ts_iso,
            )
            recomputed_payload = self.sha256_hex(canon)
            recomputed_curr = self.sha256_hex(f"{expected_prev}:{recomputed_payload}")

            if ev.current_hash != recomputed_curr:
                return {
                    "scope_id": scope_id,
                    "scope_type": scope_type,
                    "status": "tampered",
                    "verified": False,
                    "events_checked": expected_seq,
                    "first_invalid_event": ev.id,
                    "expected_hash": recomputed_curr,
                    "actual_hash": ev.current_hash,
                    "verification_timestamp": now_iso,
                    "note": f"Payload or hash tampering detected at sequence {ev.sequence_number} ({ev.event_type}).",
                }

            expected_prev = ev.current_hash
            expected_seq += 1

        checkpoint = (
            db.query(IntegrityCheckpoint)
            .filter(
                IntegrityCheckpoint.scope_type == scope_type,
                IntegrityCheckpoint.scope_id == scope_id,
            )
            .order_by(IntegrityCheckpoint.created_at.desc())
            .first()
        )
        checkpoint_valid = False
        if checkpoint and checkpoint.head_hash == expected_prev:
            expected_sig = self._checkpoint_signature(
                scope_id, scope_type, checkpoint.event_count, checkpoint.head_hash
            )
            checkpoint_valid = hmac.compare_digest(checkpoint.signature, expected_sig)

        return {
            "scope_id": scope_id,
            "scope_type": scope_type,
            "status": "verified",
            "verified": True,
            "events_checked": len(events),
            "head_hash": expected_prev,
            "checkpoint_anchored": checkpoint_valid,
            "first_invalid_event": None,
            "expected_hash": expected_prev,
            "actual_hash": expected_prev,
            "verification_timestamp": now_iso,
            "note": (
                "All event hashes and sequence links verified. Signed checkpoint matches."
                if checkpoint_valid
                else "All event hashes and sequence links verified (local hash chain; not externally anchored)."
            ),
            "events": [
                {
                    "id": e.id,
                    "sequence_number": e.sequence_number,
                    "event_type": e.event_type,
                    "actor": e.actor,
                    "message": e.message,
                    "previous_hash": e.previous_hash,
                    "current_hash": e.current_hash,
                    "timestamp": e.timestamp.isoformat(),
                }
                for e in events
            ],
        }

    def verify_audit_chain(self, db: Session, audit_id: str) -> dict[str, Any]:
        events = (
            db.query(AuditEvent)
            .filter(AuditEvent.audit_id == audit_id)
            .order_by(AuditEvent.sequence_number.asc(), AuditEvent.timestamp.asc())
            .all()
        )
        return self._verify_events(
            db, audit_id, "audit", events, "audit_id", self.canonical_payload
        )

    def verify_investigation_chain(self, db: Session, investigation_id: str) -> dict[str, Any]:
        events = (
            db.query(InvestigationEvent)
            .filter(InvestigationEvent.investigation_id == investigation_id)
            .order_by(InvestigationEvent.sequence_number.asc(), InvestigationEvent.timestamp.asc())
            .all()
        )
        return self._verify_events(
            db,
            investigation_id,
            "investigation",
            events,
            "investigation_id",
            self.canonical_investigation_payload,
        )

    def verify_chain(
        self, db: Session, scope_id: str, scope_type: Optional[str] = None
    ) -> dict[str, Any]:
        resolved_type = self._resolve_scope_type(db, scope_id, scope_type)
        if resolved_type == "investigation":
            return self.verify_investigation_chain(db, scope_id)
        return self.verify_audit_chain(db, scope_id)

    def create_checkpoint(
        self, db: Session, scope_id: str, scope_type: Optional[str] = None
    ) -> Optional[IntegrityCheckpoint]:
        resolved_type = self._resolve_scope_type(db, scope_id, scope_type)
        res = self.verify_chain(db, scope_id, scope_type=resolved_type)
        if not res["verified"] or not res.get("head_hash"):
            return None
        head = res["head_hash"]
        cnt = res["events_checked"]
        sig = self._checkpoint_signature(scope_id, resolved_type, cnt, head)
        cp = IntegrityCheckpoint(
            id=str(uuid.uuid4()),
            scope_type=resolved_type,
            scope_id=scope_id,
            event_count=cnt,
            head_hash=head,
            signature=sig,
        )
        db.add(cp)
        db.commit()
        db.refresh(cp)
        return cp


integrity_service = IntegrityService()
