import hashlib
import json
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator, Literal, Optional
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session
from app.core.config import settings
from app.models.audit import Audit, AuditEvent
from app.models.investigation import Investigation, InvestigationEvent
from app.models.security import IntegrityCheckpoint, Organization, OrganizationEvent
from app.services.anchoring.manifest import (
    build_canonical_manifest,
    compute_legacy_checkpoint_signature,
    compute_v1_checkpoint_signature,
    resolve_active_signing_key,
    verify_checkpoint_hmac,
    verify_manifest_integrity,
)


GENESIS_HASH = "0" * 64
ScopeType = Literal["audit", "investigation", "organization"]


class IntegrityService:
    """
    Cryptographic SHA-256 hash-chaining and verification for AuditEvent,
    InvestigationEvent, and OrganizationEvent records, plus scope-separated
    HMAC-SHA256 checkpoints and per-scope concurrency locking.
    """

    def __init__(self) -> None:
        self._locks_guard = threading.Lock()
        self._scope_locks: dict[tuple[str, str], threading.RLock] = {}

    def _get_scope_lock(self, scope_type: ScopeType, scope_id: str) -> threading.RLock:
        key = (scope_type, scope_id)
        with self._locks_guard:
            lock = self._scope_locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self._scope_locks[key] = lock
            return lock

    @staticmethod
    def _lock_parent_row_for_update(db: Session, scope_type: ScopeType, scope_id: str) -> None:
        if scope_type == "audit":
            db.query(Audit.id).filter(Audit.id == scope_id).with_for_update().first()
        elif scope_type == "investigation":
            db.query(Investigation.id).filter(Investigation.id == scope_id).with_for_update().first()
        elif scope_type == "organization":
            db.query(Organization.id).filter(Organization.id == scope_id).with_for_update().first()

    @contextmanager
    def lock_scope_for_events(
        self, db: Session, scope_type: ScopeType, scope_id: str
    ) -> Iterator[None]:
        """
        Serializes event chain appends strictly per (scope_type, scope_id) without
        creating a global lock across unrelated audits, investigations, or orgs.
        - PostgreSQL/server DBs: uses parent-row SELECT ... FOR UPDATE.
        - SQLite: uses an in-process reentrant mutex keyed by (scope_type, scope_id).
        """
        dialect_name = db.bind.dialect.name if db.bind is not None else "sqlite"
        if dialect_name == "sqlite":
            lock = self._get_scope_lock(scope_type, scope_id)
            lock.acquire()
            try:
                yield
            finally:
                lock.release()
        else:
            self._lock_parent_row_for_update(db, scope_type, scope_id)
            yield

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
    def canonical_organization_payload(
        organization_id: str,
        sequence_number: int,
        event_type: str,
        actor: str,
        message: str,
        details: dict[str, Any],
        timestamp_iso: str,
    ) -> str:
        """Canonical JSON payload for organization-level security/admin events."""
        return IntegrityService._canonical_event_payload(
            "organization_id",
            organization_id,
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
        # Preserved legacy audit/scope HMAC helper for backward compatibility
        return compute_legacy_checkpoint_signature(
            scope_id, scope_type, event_count, head_hash, settings.JWT_SECRET_KEY
        )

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
        if db.bind is not None and db.bind.dialect.name != "sqlite":
            self._lock_parent_row_for_update(db, "audit", audit_id)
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
        if db.bind is not None and db.bind.dialect.name != "sqlite":
            self._lock_parent_row_for_update(db, "investigation", investigation_id)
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

    def compute_organization_event_hashes(
        self,
        db: Session,
        organization_id: str,
        event_type: str,
        actor: str,
        message: str,
        details: dict[str, Any],
        timestamp: datetime,
    ) -> tuple[int, str, str, str]:
        if db.bind is not None and db.bind.dialect.name != "sqlite":
            self._lock_parent_row_for_update(db, "organization", organization_id)
        last = (
            db.query(OrganizationEvent)
            .filter(OrganizationEvent.organization_id == organization_id)
            .order_by(OrganizationEvent.sequence_number.desc(), OrganizationEvent.timestamp.desc())
            .first()
        )
        return self._compute_hashes_from_last(
            last,
            organization_id,
            event_type,
            actor,
            message,
            details,
            timestamp,
            self.canonical_organization_payload,
        )

    def _resolve_scope_type(
        self, db: Session, scope_id: str, scope_type: Optional[str] = None
    ) -> ScopeType:
        if scope_type is not None:
            if scope_type not in ("audit", "investigation", "organization"):
                raise ValueError(f"Unsupported integrity scope_type: {scope_type}")
            return scope_type  # type: ignore[return-value]
        has_audit = db.query(Audit.id).filter(Audit.id == scope_id).first() is not None
        if has_audit:
            return "audit"
        has_inv = db.query(Investigation.id).filter(Investigation.id == scope_id).first() is not None
        if has_inv:
            return "investigation"
        has_org = db.query(Organization.id).filter(Organization.id == scope_id).first() is not None
        if has_org:
            return "organization"
        if scope_id.startswith("INV-"):
            return "investigation"
        if scope_id.startswith("ORG-"):
            return "organization"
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
                "local_checkpoint_valid": False,
                "externally_anchored": False,
                "checkpoint_anchored": False,
                "local_prefix_valid": False,
                "local_prefix_event_count": None,
                "anchored_prefix_valid": False,
                "anchored_prefix_event_count": None,
                "trusted_timestamp_verified": False,
                "immutable_storage_verified": False,
                "anchor_details": None,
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

        checkpoints = (
            db.query(IntegrityCheckpoint)
            .filter(
                IntegrityCheckpoint.scope_type == scope_type,
                IntegrityCheckpoint.scope_id == scope_id,
            )
            .order_by(
                IntegrityCheckpoint.checkpoint_seq.desc().nullslast(),
                IntegrityCheckpoint.created_at.desc(),
            )
            .all()
        )

        head_cp: Optional[IntegrityCheckpoint] = None
        prefix_cp: Optional[IntegrityCheckpoint] = None
        for cp in checkpoints:
            if not self._checkpoint_matches_event_prefix(cp, events):
                continue
            if cp.event_count == len(events) and head_cp is None:
                head_cp = cp
            elif cp.event_count < len(events) and prefix_cp is None:
                prefix_cp = cp
            if head_cp is not None and prefix_cp is not None:
                break

        local_checkpoint_valid = verify_checkpoint_hmac(head_cp) if head_cp is not None else False
        local_prefix_valid = local_checkpoint_valid or (
            verify_checkpoint_hmac(prefix_cp) if prefix_cp is not None else False
        )
        local_prefix_event_count: Optional[int] = (
            len(events)
            if local_checkpoint_valid
            else (prefix_cp.event_count if (prefix_cp is not None and local_prefix_valid) else None)
        )

        # Phase 1: independent external providers (RFC 3161 / WORM) are not yet integrated,
        # so externally_anchored and checkpoint_anchored strictly remain False.
        (
            externally_anchored,
            trusted_timestamp_verified,
            immutable_storage_verified,
        ) = self._verify_external_anchor(head_cp)
        anchored_prefix_valid = False
        anchored_prefix_event_count: Optional[int] = None
        if externally_anchored and head_cp is not None:
            anchored_prefix_valid = True
            anchored_prefix_event_count = head_cp.event_count
        elif prefix_cp is not None:
            pref_ext, _, _ = self._verify_external_anchor(prefix_cp)
            if pref_ext:
                anchored_prefix_valid = True
                anchored_prefix_event_count = prefix_cp.event_count

        display_cp = head_cp or prefix_cp or (checkpoints[0] if checkpoints else None)
        anchor_details = self._checkpoint_summary(display_cp) if display_cp is not None else None

        if externally_anchored:
            note = "All event hashes, sequence links, and external anchor verified up to head."
        elif anchored_prefix_valid and anchored_prefix_event_count is not None:
            remaining = len(events) - anchored_prefix_event_count
            note = (
                f"Events 1..{anchored_prefix_event_count} verified under historical external anchor; "
                f"{remaining} newer local event(s) awaiting checkpoint."
            )
        elif local_checkpoint_valid:
            note = (
                "All event hashes and sequence links verified; locally signed HMAC checkpoint valid "
                "(not externally anchored)."
            )
        elif local_prefix_valid and local_prefix_event_count is not None:
            remaining = len(events) - local_prefix_event_count
            note = (
                f"Events 1..{local_prefix_event_count} match historical local HMAC checkpoint; "
                f"{remaining} newer local event(s) awaiting checkpoint (not externally anchored)."
            )
        else:
            note = "All event hashes and sequence links verified (local hash chain; not externally anchored)."

        return {
            "scope_id": scope_id,
            "scope_type": scope_type,
            "status": "verified",
            "verified": True,
            "events_checked": len(events),
            "head_hash": expected_prev,
            "local_checkpoint_valid": local_checkpoint_valid,
            "externally_anchored": externally_anchored,
            "checkpoint_anchored": externally_anchored,
            "local_prefix_valid": local_prefix_valid,
            "local_prefix_event_count": local_prefix_event_count,
            "anchored_prefix_valid": anchored_prefix_valid,
            "anchored_prefix_event_count": anchored_prefix_event_count,
            "trusted_timestamp_verified": trusted_timestamp_verified,
            "immutable_storage_verified": immutable_storage_verified,
            "anchor_details": anchor_details,
            "first_invalid_event": None,
            "expected_hash": expected_prev,
            "actual_hash": expected_prev,
            "verification_timestamp": now_iso,
            "note": note,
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

    @staticmethod
    def _checkpoint_matches_event_prefix(cp: IntegrityCheckpoint, events: list[Any]) -> bool:
        if cp.event_count is None or cp.event_count < 1 or cp.event_count > len(events):
            return False
        target_ev = events[cp.event_count - 1]
        if target_ev.sequence_number != cp.event_count or target_ev.current_hash != cp.head_hash:
            return False
        return verify_manifest_integrity(cp)

    @staticmethod
    def _verify_external_anchor(cp: Optional[IntegrityCheckpoint]) -> tuple[bool, bool, bool]:
        """
        Independently verifies persisted external anchor proofs when present, returning
        (externally_anchored, trusted_timestamp_verified, immutable_storage_verified).
        Strictly preserves (False, False, False) for legacy and local-only checkpoints.
        """
        if cp is None or cp.manifest_hash is None:
            return False, False, False
        if cp.anchor_provider == "local" or cp.anchor_status == "local_only":
            return False, False, False
        from app.services.anchoring.coordinator import AnchorCoordinator

        return AnchorCoordinator().verify_checkpoint_proof(cp)

    @staticmethod
    def _checkpoint_summary(cp: IntegrityCheckpoint) -> dict[str, Any]:
        return {
            "checkpoint_id": cp.id,
            "checkpoint_seq": cp.checkpoint_seq,
            "event_count": cp.event_count,
            "head_hash": cp.head_hash,
            "manifest_hash": cp.manifest_hash,
            "signing_key_id": cp.signing_key_id,
            "anchor_provider": cp.anchor_provider,
            "anchor_mode": settings.ANCHOR_MODE,
            "anchor_status": cp.anchor_status,
            "anchor_uri": cp.anchor_uri,
            "created_at": cp.created_at.isoformat() if cp.created_at else None,
            "anchored_at": cp.anchored_at.isoformat() if cp.anchored_at else None,
            "attempt_count": cp.attempt_count,
            "last_error": cp.last_error,
        }

    def verify_audit_chain(
        self, db: Session, audit_id: str, events: Optional[list[AuditEvent]] = None
    ) -> dict[str, Any]:
        if events is None:
            events = (
                db.query(AuditEvent)
                .filter(AuditEvent.audit_id == audit_id)
                .order_by(AuditEvent.sequence_number.asc(), AuditEvent.timestamp.asc())
                .all()
            )
        return self._verify_events(
            db, audit_id, "audit", events, "audit_id", self.canonical_payload
        )

    def verify_investigation_chain(
        self, db: Session, investigation_id: str, events: Optional[list[InvestigationEvent]] = None
    ) -> dict[str, Any]:
        if events is None:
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

    def verify_organization_chain(self, db: Session, organization_id: str) -> dict[str, Any]:
        events = (
            db.query(OrganizationEvent)
            .filter(OrganizationEvent.organization_id == organization_id)
            .order_by(OrganizationEvent.sequence_number.asc(), OrganizationEvent.timestamp.asc())
            .all()
        )
        return self._verify_events(
            db,
            organization_id,
            "organization",
            events,
            "organization_id",
            self.canonical_organization_payload,
        )

    def verify_chain(
        self, db: Session, scope_id: str, scope_type: Optional[str] = None
    ) -> dict[str, Any]:
        resolved_type = self._resolve_scope_type(db, scope_id, scope_type)
        if resolved_type == "investigation":
            return self.verify_investigation_chain(db, scope_id)
        if resolved_type == "organization":
            return self.verify_organization_chain(db, scope_id)
        return self.verify_audit_chain(db, scope_id)

    def create_checkpoint(
        self, db: Session, scope_id: str, scope_type: Optional[str] = None
    ) -> Optional[IntegrityCheckpoint]:
        resolved_type = self._resolve_scope_type(db, scope_id, scope_type)
        with self.lock_scope_for_events(db, resolved_type, scope_id):
            res = self.verify_chain(db, scope_id, scope_type=resolved_type)
            if not res["verified"] or not res.get("head_hash"):
                return None

            cnt = int(res["events_checked"])
            head = str(res["head_hash"])

            existing = (
                db.query(IntegrityCheckpoint)
                .filter(
                    IntegrityCheckpoint.scope_type == resolved_type,
                    IntegrityCheckpoint.scope_id == scope_id,
                    IntegrityCheckpoint.event_count == cnt,
                    IntegrityCheckpoint.head_hash == head,
                    IntegrityCheckpoint.manifest_hash.isnot(None),
                )
                .order_by(
                    IntegrityCheckpoint.checkpoint_seq.desc().nullslast(),
                    IntegrityCheckpoint.created_at.desc(),
                )
                .first()
            )
            if existing is not None:
                return existing

            max_seq = (
                db.query(func.max(IntegrityCheckpoint.checkpoint_seq))
                .filter(
                    IntegrityCheckpoint.scope_type == resolved_type,
                    IntegrityCheckpoint.scope_id == scope_id,
                )
                .scalar()
            )
            next_seq = int(max_seq or 0) + 1

            prev_v1 = (
                db.query(IntegrityCheckpoint)
                .filter(
                    IntegrityCheckpoint.scope_type == resolved_type,
                    IntegrityCheckpoint.scope_id == scope_id,
                    IntegrityCheckpoint.manifest_hash.isnot(None),
                )
                .order_by(IntegrityCheckpoint.checkpoint_seq.desc())
                .first()
            )
            prev_cp_hash = prev_v1.manifest_hash if prev_v1 and prev_v1.manifest_hash else GENESIS_HASH

            now = datetime.now(timezone.utc)
            manifest, _, manifest_hash = build_canonical_manifest(
                scope_type=resolved_type,
                scope_id=scope_id,
                checkpoint_seq=next_seq,
                prev_checkpoint_hash=prev_cp_hash,
                event_count=cnt,
                head_hash=head,
                created_at=now,
            )
            signing_key_id, secret = resolve_active_signing_key()
            sig = compute_v1_checkpoint_signature(signing_key_id, manifest_hash, secret)

            is_external_mode = settings.ANCHOR_MODE != "disabled"
            initial_provider = settings.ANCHOR_MODE if is_external_mode else "local"
            initial_status = "pending" if is_external_mode else "local_only"

            cp = IntegrityCheckpoint(
                id=str(uuid.uuid4()),
                scope_type=resolved_type,
                scope_id=scope_id,
                event_count=cnt,
                head_hash=head,
                signature=sig,
                created_at=now,
                checkpoint_seq=next_seq,
                prev_checkpoint_hash=prev_cp_hash,
                manifest_hash=manifest_hash,
                signing_key_id=signing_key_id,
                anchor_provider=initial_provider,
                anchor_status=initial_status,
                anchor_proof={"manifest": manifest},
            )
            db.add(cp)
            db.commit()
            db.refresh(cp)
            return cp

    def claim_checkpoint_for_anchoring(
        self,
        db: Session,
        checkpoint_id: str,
        lease_seconds: Optional[int] = None,
        max_attempts: Optional[int] = None,
        respect_backoff: bool = True,
    ) -> Optional[str]:
        """
        Atomically claims a pending, failed, or lease-expired checkpoint for external
        anchoring after the parent scope lock has been released. Uses database time
        on PostgreSQL for lease comparisons and retry backoff checks.
        """
        ttl = int(lease_seconds or settings.CHECKPOINT_CLAIM_LEASE_SECONDS)
        claim_token = str(uuid.uuid4())
        is_postgres = db.bind is not None and db.bind.dialect.name == "postgresql"
        if is_postgres:
            now_expr = func.now()
            expires_expr = func.now() + timedelta(seconds=ttl)
        else:
            now_dt = datetime.now(timezone.utc)
            now_expr = now_dt
            expires_expr = now_dt + timedelta(seconds=ttl)

        pending_failed_clause = IntegrityCheckpoint.anchor_status.in_(("pending", "failed"))
        if respect_backoff:
            pending_failed_clause = and_(
                pending_failed_clause,
                or_(
                    IntegrityCheckpoint.next_retry_at.is_(None),
                    IntegrityCheckpoint.next_retry_at <= now_expr,
                ),
            )

        filters = [
            IntegrityCheckpoint.id == checkpoint_id,
            or_(
                pending_failed_clause,
                and_(
                    IntegrityCheckpoint.anchor_status == "anchoring",
                    IntegrityCheckpoint.claim_expires_at < now_expr,
                ),
            ),
        ]
        if max_attempts is not None:
            filters.append(IntegrityCheckpoint.attempt_count < int(max_attempts))

        updated = (
            db.query(IntegrityCheckpoint)
            .filter(*filters)
            .update(
                {
                    IntegrityCheckpoint.anchor_status: "anchoring",
                    IntegrityCheckpoint.claim_token: claim_token,
                    IntegrityCheckpoint.claim_expires_at: expires_expr,
                    IntegrityCheckpoint.next_retry_at: None,
                    IntegrityCheckpoint.attempt_count: IntegrityCheckpoint.attempt_count + 1,
                },
                synchronize_session=False,
            )
        )
        db.commit()
        return claim_token if updated == 1 else None

    def finalize_checkpoint_anchoring(
        self,
        db: Session,
        checkpoint_id: str,
        claim_token: str,
        *,
        anchor_status: str,
        anchor_provider: str,
        anchor_uri: Optional[str] = None,
        anchor_proof: Optional[dict[str, Any]] = None,
        anchored_at: Optional[datetime] = None,
        last_error: Optional[str] = None,
        next_retry_at: Optional[datetime] = None,
    ) -> bool:
        """
        Conditionally finalizes an external anchoring attempt only if the caller
        still holds the matching claim_token lease.
        """
        if anchor_status not in ("anchored", "failed", "retry_exhausted", "local_only"):
            raise ValueError(f"Invalid final anchor_status: {anchor_status}")
        values: dict[Any, Any] = {
            IntegrityCheckpoint.anchor_status: anchor_status,
            IntegrityCheckpoint.anchor_provider: anchor_provider,
            IntegrityCheckpoint.anchor_uri: anchor_uri,
            IntegrityCheckpoint.anchored_at: anchored_at,
            IntegrityCheckpoint.last_error: last_error,
            IntegrityCheckpoint.claim_token: None,
            IntegrityCheckpoint.claim_expires_at: None,
            IntegrityCheckpoint.next_retry_at: next_retry_at if anchor_status == "failed" else None,
        }
        if anchor_proof is not None:
            values[IntegrityCheckpoint.anchor_proof] = anchor_proof

        updated = (
            db.query(IntegrityCheckpoint)
            .filter(
                IntegrityCheckpoint.id == checkpoint_id,
                IntegrityCheckpoint.claim_token == claim_token,
            )
            .update(values, synchronize_session=False)
        )
        db.commit()
        return updated == 1


integrity_service = IntegrityService()
