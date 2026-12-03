from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Callable, Optional
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.audit import Audit, AuditEvent
from app.models.investigation import Investigation, InvestigationEvent
from app.models.security import IntegrityCheckpoint, Organization, OrganizationEvent
from app.services.anchoring.base import (
    AnchoringError,
    ExternalAnchorProvider,
    ProviderConfigurationError,
    ProviderSecurityError,
    ProviderTransientError,
    ProviderVerificationError,
)
from app.services.anchoring.manifest import (
    build_canonical_manifest,
    verify_checkpoint_hmac,
    verify_manifest_integrity,
)
from app.services.anchoring.tsa_provider import RFC3161TSAProvider
from app.services.anchoring.worm_storage import create_worm_provider_from_settings

logger = logging.getLogger("trustchain.anchoring.coordinator")

VALID_ANCHOR_MODES = ("disabled", "rfc3161_only", "worm_only", "hybrid")


def _classify_safe_error(exc: Exception) -> str:
    """Returns a bounded, non-secret operational error classification string."""
    raw_msg = str(exc or "").strip().replace("\n", " ")
    # Never echo query strings or bearer/credential patterns
    safe_msg = raw_msg.split("?", 1)[0][:180]
    if isinstance(exc, ProviderConfigurationError):
        return f"configuration_error:{safe_msg}"
    if isinstance(exc, ProviderSecurityError):
        return f"security_error:{safe_msg}"
    if isinstance(exc, ProviderTransientError):
        return f"transient_error:{safe_msg}"
    if isinstance(exc, ProviderVerificationError):
        return f"verification_error:{safe_msg}"
    return f"unexpected_error:{type(exc).__name__}"


def _is_retryable_exception(exc: Exception) -> bool:
    if isinstance(exc, (ProviderConfigurationError, ProviderSecurityError)):
        return False
    return True


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _checkpoint_manifest_dict(cp: IntegrityCheckpoint) -> dict[str, Any]:
    proof = cp.anchor_proof if isinstance(cp.anchor_proof, dict) else {}
    stored = proof.get("manifest")
    if isinstance(stored, dict):
        return stored
    manifest, _, _ = build_canonical_manifest(
        scope_type=cp.scope_type,
        scope_id=cp.scope_id,
        checkpoint_seq=int(cp.checkpoint_seq or 0),
        prev_checkpoint_hash=cp.prev_checkpoint_hash or ("0" * 64),
        event_count=int(cp.event_count),
        head_hash=cp.head_hash,
        created_at=cp.created_at,
    )
    return manifest


def resolve_checkpoint_organization_id(db: Session, cp: IntegrityCheckpoint) -> Optional[str]:
    """Resolves the owning organization ID strictly from persisted database records."""
    if cp.scope_type == "organization":
        org = db.query(Organization.id).filter(Organization.id == cp.scope_id).first()
        return cp.scope_id if org is not None or cp.scope_id.startswith("ORG-") else None
    if cp.scope_type == "audit":
        row = db.query(Audit.organization_id).filter(Audit.id == cp.scope_id).first()
        return str(row[0]) if row is not None else None
    if cp.scope_type == "investigation":
        row = db.query(Investigation.organization_id).filter(Investigation.id == cp.scope_id).first()
        return str(row[0]) if row is not None else None
    return None


def _verify_checkpoint_local_integrity_and_chain(db: Session, cp: IntegrityCheckpoint) -> None:
    """
    Independently verifies canonical manifest integrity, checkpoint HMAC signature,
    and prefix correspondence against the persisted event hash chain.
    """
    from app.services.integrity_service import integrity_service

    if cp.manifest_hash is None or cp.checkpoint_seq is None or not cp.prev_checkpoint_hash:
        raise ProviderVerificationError("Legacy pre-manifest checkpoint cannot be externally anchored.")
    if not verify_manifest_integrity(cp):
        raise ProviderVerificationError("Checkpoint manifest integrity verification failed.")
    if not verify_checkpoint_hmac(cp):
        raise ProviderVerificationError("Checkpoint local HMAC signature verification failed.")

    chain_res = integrity_service.verify_chain(db, cp.scope_id, scope_type=cp.scope_type)
    if not chain_res.get("verified") or chain_res.get("events_checked", 0) < int(cp.event_count or 0):
        raise ProviderVerificationError("Local event hash chain failed verification for checkpoint.")

    if cp.scope_type == "audit":
        ev = (
            db.query(AuditEvent)
            .filter(AuditEvent.audit_id == cp.scope_id, AuditEvent.sequence_number == cp.event_count)
            .first()
        )
    elif cp.scope_type == "investigation":
        ev = (
            db.query(InvestigationEvent)
            .filter(
                InvestigationEvent.investigation_id == cp.scope_id,
                InvestigationEvent.sequence_number == cp.event_count,
            )
            .first()
        )
    elif cp.scope_type == "organization":
        ev = (
            db.query(OrganizationEvent)
            .filter(
                OrganizationEvent.organization_id == cp.scope_id,
                OrganizationEvent.sequence_number == cp.event_count,
            )
            .first()
        )
    else:
        raise ProviderVerificationError(f"Unsupported checkpoint scope_type '{cp.scope_type}'.")

    if ev is None or ev.current_hash != cp.head_hash:
        raise ProviderVerificationError("Checkpoint head_hash does not match persisted event chain prefix.")


@dataclass(frozen=True)
class AnchorExecutionResult:
    checkpoint_id: str
    anchor_mode: str
    anchor_status: str
    anchor_provider: str
    externally_anchored: bool
    trusted_timestamp_verified: bool
    immutable_storage_verified: bool
    attempt_count: int
    last_error: Optional[str] = None
    anchor_uri: Optional[str] = None
    anchored_at: Optional[datetime] = None
    retryable: bool = False


class AnchorCoordinator:
    """
    Orchestrates RFC 3161 trusted timestamping and WORM immutable storage
    using atomic DB lease claims released before external network I/O.
    """

    def __init__(
        self,
        *,
        anchor_mode: Optional[str] = None,
        tsa_provider: Optional[ExternalAnchorProvider] = None,
        worm_provider: Optional[ExternalAnchorProvider] = None,
        max_attempts: Optional[int] = None,
        retry_backoff_seconds: Optional[int] = None,
        lease_seconds: Optional[int] = None,
        use_settings_fallback: bool = True,
    ) -> None:
        self.anchor_mode = (anchor_mode if anchor_mode is not None else settings.ANCHOR_MODE).strip()
        self._explicit_tsa = tsa_provider
        self._explicit_worm = worm_provider
        self._use_settings_fallback = use_settings_fallback
        self.max_attempts = int(max_attempts if max_attempts is not None else settings.ANCHOR_MAX_ATTEMPTS)
        self.retry_backoff_seconds = int(
            retry_backoff_seconds if retry_backoff_seconds is not None else settings.ANCHOR_RETRY_BACKOFF_SECONDS
        )
        self.lease_seconds = int(
            lease_seconds if lease_seconds is not None else settings.CHECKPOINT_CLAIM_LEASE_SECONDS
        )

    def _resolve_tsa_provider(self, *, strict: bool) -> Optional[ExternalAnchorProvider]:
        if self._explicit_tsa is not None:
            return self._explicit_tsa
        if not self._use_settings_fallback:
            if strict:
                raise ProviderConfigurationError("RFC 3161 TSA provider is not configured.")
            return None
        if strict and not settings.ANCHOR_TSA_ENABLED:
            raise ProviderConfigurationError("ANCHOR_TSA_ENABLED must be true for RFC 3161 anchoring.")
        if not settings.ANCHOR_TSA_ENABLED and not settings.ANCHOR_TSA_URL:
            return None
        return RFC3161TSAProvider()

    def _resolve_worm_provider(self, *, strict: bool) -> Optional[ExternalAnchorProvider]:
        if self._explicit_worm is not None:
            return self._explicit_worm
        if not self._use_settings_fallback:
            if strict:
                raise ProviderConfigurationError("WORM immutable storage provider is not configured.")
            return None
        if strict and not settings.ANCHOR_WORM_ENABLED:
            raise ProviderConfigurationError("ANCHOR_WORM_ENABLED must be true for WORM anchoring.")
        if not settings.ANCHOR_WORM_ENABLED and settings.ANCHOR_S3_PROVIDER_MODE == "disabled":
            return None
        try:
            return create_worm_provider_from_settings()
        except ProviderConfigurationError:
            if strict:
                raise
            return None

    def validate_mode_configuration(
        self,
    ) -> tuple[Optional[ExternalAnchorProvider], Optional[ExternalAnchorProvider]]:
        if self.anchor_mode not in VALID_ANCHOR_MODES:
            raise ProviderConfigurationError(f"Unsupported ANCHOR_MODE '{self.anchor_mode}'.")
        if self.anchor_mode == "disabled":
            return None, None

        tsa: Optional[ExternalAnchorProvider] = None
        worm: Optional[ExternalAnchorProvider] = None

        if self.anchor_mode in ("rfc3161_only", "hybrid"):
            tsa = self._resolve_tsa_provider(strict=True)
            if tsa is None or not tsa.is_configured():
                raise ProviderConfigurationError(
                    f"ANCHOR_MODE='{self.anchor_mode}' requires a configured RFC 3161 TSA provider."
                )
            caps = tsa.capability_check()
            if caps.provider_type != "trusted_timestamp" or not caps.supports_trusted_timestamp:
                raise ProviderConfigurationError("TSA provider failed trusted_timestamp capability check.")

        if self.anchor_mode in ("worm_only", "hybrid"):
            worm = self._resolve_worm_provider(strict=True)
            if worm is None or not worm.is_configured():
                raise ProviderConfigurationError(
                    f"ANCHOR_MODE='{self.anchor_mode}' requires a configured WORM immutable storage provider."
                )
            caps = worm.capability_check()
            if caps.provider_type != "immutable_storage" or not caps.supports_immutable_storage:
                raise ProviderConfigurationError("WORM provider failed immutable_storage capability check.")

        return tsa, worm

    def _execute_external_providers(
        self,
        *,
        cp_snapshot: dict[str, Any],
        tsa: Optional[ExternalAnchorProvider],
        worm: Optional[ExternalAnchorProvider],
        persist_partial_proof_cb: Optional[Callable[[dict[str, Any], str], bool]] = None,
    ) -> tuple[str, Optional[str], Optional[datetime], dict[str, Any], bool, bool]:
        """
        Executes provider anchoring & independent verification OUTSIDE any DB lock/transaction.
        Returns (anchor_provider, anchor_uri, anchored_at, proof_dict, ts_verified, worm_verified).
        """
        scope_type = cp_snapshot["scope_type"]
        scope_id = cp_snapshot["scope_id"]
        checkpoint_id = cp_snapshot["id"]
        checkpoint_seq = int(cp_snapshot["checkpoint_seq"])
        event_count = int(cp_snapshot["event_count"])
        head_hash = cp_snapshot["head_hash"]
        manifest_hash = cp_snapshot["manifest_hash"]
        signing_key_id = cp_snapshot["signing_key_id"]
        manifest = cp_snapshot["manifest"]
        existing_proof = dict(cp_snapshot["existing_proof"])

        if self.anchor_mode == "rfc3161_only":
            assert tsa is not None
            tsa_proof = self._obtain_and_verify_tsa(
                tsa=tsa,
                scope_type=scope_type,
                scope_id=scope_id,
                checkpoint_seq=checkpoint_seq,
                event_count=event_count,
                head_hash=head_hash,
                manifest_hash=manifest_hash,
                manifest=manifest,
                existing_proof=existing_proof,
            )
            gen_time_raw = tsa_proof.get("gen_time")
            anchored_at = (
                _to_utc(datetime.fromisoformat(gen_time_raw.replace("Z", "+00:00")))
                if isinstance(gen_time_raw, str)
                else _utc_now()
            )
            final_proof = {
                "manifest": manifest,
                "rfc3161": tsa_proof,
                "anchoring_meta": {
                    "mode": "rfc3161_only",
                    "trusted_timestamp_verified": True,
                    "immutable_storage_verified": False,
                    "retry_exhausted": False,
                },
            }
            return (
                tsa.provider_name,
                tsa_proof.get("tsa_url") or getattr(tsa, "tsa_url", None),
                anchored_at,
                final_proof,
                True,
                False,
            )

        if self.anchor_mode == "worm_only":
            assert worm is not None
            worm_ev = worm.anchor(
                scope_type=scope_type,
                scope_id=scope_id,
                checkpoint_seq=checkpoint_seq,
                event_count=event_count,
                head_hash=head_hash,
                manifest_hash=manifest_hash,
                manifest=manifest,
                prior_proof={
                    "manifest": manifest,
                    "checkpoint_id": checkpoint_id,
                    "signing_key_id": signing_key_id,
                    "worm": existing_proof.get("worm"),
                },
            )
            worm_vr = worm.verify(
                scope_type=scope_type,
                scope_id=scope_id,
                manifest_hash=manifest_hash,
                anchor_uri=worm_ev.anchor_uri,
                anchor_proof=worm_ev.proof_payload,
                checkpoint_id=checkpoint_id,
                signing_key_id=signing_key_id,
            )
            if not (worm_vr.verified and worm_vr.immutable_storage_verified):
                raise ProviderVerificationError(
                    worm_vr.reason or "Independent WORM immutable storage verification failed."
                )
            final_proof = {
                "manifest": manifest,
                "worm": worm_ev.proof_payload["worm"],
                "anchoring_meta": {
                    "mode": "worm_only",
                    "trusted_timestamp_verified": False,
                    "immutable_storage_verified": True,
                    "retry_exhausted": False,
                },
            }
            return (
                worm.provider_name,
                worm_ev.anchor_uri,
                worm_ev.anchored_at or _utc_now(),
                final_proof,
                False,
                True,
            )

        # Hybrid mode: strict ordering (1. TSA -> 2. combined WORM -> 3. independent verify BOTH)
        assert tsa is not None and worm is not None
        tsa_proof = self._obtain_and_verify_tsa(
            tsa=tsa,
            scope_type=scope_type,
            scope_id=scope_id,
            checkpoint_seq=checkpoint_seq,
            event_count=event_count,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
            existing_proof=existing_proof,
        )

        # Persist validated TSA sub-proof before WORM call so retries remain consistent even if DB fails later
        partial_proof = {
            "manifest": manifest,
            "rfc3161": tsa_proof,
            "anchoring_meta": {
                "mode": "hybrid",
                "trusted_timestamp_verified": True,
                "immutable_storage_verified": False,
                "retry_exhausted": False,
            },
        }
        if persist_partial_proof_cb is not None:
            still_held = persist_partial_proof_cb(partial_proof, "hybrid")
            if not still_held:
                raise ProviderVerificationError("Checkpoint lease expired or superseded before WORM upload.")

        try:
            worm_ev = worm.anchor(
                scope_type=scope_type,
                scope_id=scope_id,
                checkpoint_seq=checkpoint_seq,
                event_count=event_count,
                head_hash=head_hash,
                manifest_hash=manifest_hash,
                manifest=manifest,
                prior_proof={
                    "manifest": manifest,
                    "checkpoint_id": checkpoint_id,
                    "signing_key_id": signing_key_id,
                    "rfc3161": tsa_proof,
                    "worm": existing_proof.get("worm"),
                },
            )
            combined_proof_for_verify = {
                "rfc3161": tsa_proof,
                "worm": worm_ev.proof_payload["worm"],
            }
            worm_vr = worm.verify(
                scope_type=scope_type,
                scope_id=scope_id,
                manifest_hash=manifest_hash,
                anchor_uri=worm_ev.anchor_uri,
                anchor_proof=combined_proof_for_verify,
                checkpoint_id=checkpoint_id,
                signing_key_id=signing_key_id,
            )
            if not (worm_vr.verified and worm_vr.immutable_storage_verified):
                raise ProviderVerificationError(
                    worm_vr.reason or "Independent WORM verification failed in hybrid mode."
                )

            tsa_vr = tsa.verify(
                scope_type=scope_type,
                scope_id=scope_id,
                manifest_hash=manifest_hash,
                anchor_uri=None,
                anchor_proof={"rfc3161": tsa_proof},
            )
            if not (tsa_vr.verified and tsa_vr.trusted_timestamp_verified):
                raise ProviderVerificationError(
                    tsa_vr.reason or "Independent RFC 3161 verification failed in hybrid mode."
                )
        except Exception as worm_exc:
            # Attach partial valid TSA proof to exception so caller persists it instead of discarding
            setattr(worm_exc, "_partial_anchor_proof", partial_proof)
            raise

        final_proof = {
            "manifest": manifest,
            "rfc3161": tsa_proof,
            "worm": worm_ev.proof_payload["worm"],
            "anchoring_meta": {
                "mode": "hybrid",
                "trusted_timestamp_verified": True,
                "immutable_storage_verified": True,
                "retry_exhausted": False,
            },
        }
        return (
            "hybrid",
            worm_ev.anchor_uri,
            worm_ev.anchored_at or _utc_now(),
            final_proof,
            True,
            True,
        )

    @staticmethod
    def _obtain_and_verify_tsa(
        *,
        tsa: ExternalAnchorProvider,
        scope_type: str,
        scope_id: str,
        checkpoint_seq: int,
        event_count: int,
        head_hash: str,
        manifest_hash: str,
        manifest: dict[str, Any],
        existing_proof: dict[str, Any],
    ) -> dict[str, Any]:
        # Idempotency: reuse persisted valid RFC3161 evidence if present (never create contradictory tokens)
        prior_rfc = existing_proof.get("rfc3161")
        if isinstance(prior_rfc, dict) and prior_rfc.get("tsp_token_b64"):
            prior_vr = tsa.verify(
                scope_type=scope_type,
                scope_id=scope_id,
                manifest_hash=manifest_hash,
                anchor_uri=None,
                anchor_proof={"rfc3161": prior_rfc},
            )
            if prior_vr.verified and prior_vr.trusted_timestamp_verified:
                return prior_rfc

        tsa_ev = tsa.anchor(
            scope_type=scope_type,
            scope_id=scope_id,
            checkpoint_seq=checkpoint_seq,
            event_count=event_count,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
            prior_proof=existing_proof,
        )
        if not isinstance(tsa_ev.proof_payload, dict) or not isinstance(tsa_ev.proof_payload.get("rfc3161"), dict):
            raise ProviderVerificationError("TSA provider did not return canonical rfc3161 proof payload.")

        tsa_vr = tsa.verify(
            scope_type=scope_type,
            scope_id=scope_id,
            manifest_hash=manifest_hash,
            anchor_uri=tsa_ev.anchor_uri,
            anchor_proof=tsa_ev.proof_payload,
        )
        if not (tsa_vr.verified and tsa_vr.trusted_timestamp_verified):
            raise ProviderVerificationError(
                tsa_vr.reason or "Independent RFC 3161 timestamp token verification failed."
            )
        proof_copy = dict(tsa_ev.proof_payload["rfc3161"])
        if tsa_ev.anchor_uri and "tsa_url" not in proof_copy:
            proof_copy["tsa_url"] = tsa_ev.anchor_uri
        return proof_copy

    def anchor_checkpoint_with_factory(
        self,
        session_factory: Callable[[], Session],
        checkpoint_id: str,
        *,
        expected_organization_id: Optional[str] = None,
        expected_scope_type: Optional[str] = None,
        expected_scope_id: Optional[str] = None,
    ) -> AnchorExecutionResult:
        """
        Executes full external anchoring across two short-lived DB sessions so NO DB
        transaction or lock is held during external provider HTTP/S3 requests.
        """
        from app.services.integrity_service import integrity_service

        if self.anchor_mode not in VALID_ANCHOR_MODES:
            raise ProviderConfigurationError(f"Unsupported ANCHOR_MODE '{self.anchor_mode}'.")

        db1 = session_factory()
        try:
            prep = self._prepare_and_claim(
                db1,
                checkpoint_id,
                expected_organization_id=expected_organization_id,
                expected_scope_type=expected_scope_type,
                expected_scope_id=expected_scope_id,
            )
        finally:
            db1.close()

        if isinstance(prep, AnchorExecutionResult):
            return prep

        claim_token, cp_snapshot, tsa, worm, cfg_error = prep
        if cfg_error is not None:
            db_err = session_factory()
            try:
                return self._finalize_failure(
                    db_err,
                    checkpoint_id=checkpoint_id,
                    claim_token=claim_token,
                    cp_snapshot=cp_snapshot,
                    exc=cfg_error,
                    non_retryable=True,
                )
            finally:
                db_err.close()

        def _persist_partial(partial_proof: dict[str, Any], provider_label: str) -> bool:
            db_mid = session_factory()
            try:
                updated = (
                    db_mid.query(IntegrityCheckpoint)
                    .filter(
                        IntegrityCheckpoint.id == checkpoint_id,
                        IntegrityCheckpoint.claim_token == claim_token,
                    )
                    .update(
                        {
                            IntegrityCheckpoint.anchor_provider: provider_label,
                            IntegrityCheckpoint.anchor_proof: partial_proof,
                        },
                        synchronize_session=False,
                    )
                )
                db_mid.commit()
                return updated == 1
            finally:
                db_mid.close()

        try:
            provider_name, anchor_uri, anchored_at, final_proof, ts_ok, worm_ok = (
                self._execute_external_providers(
                    cp_snapshot=cp_snapshot,
                    tsa=tsa,
                    worm=worm,
                    persist_partial_proof_cb=_persist_partial,
                )
            )
        except Exception as exc:
            db_fail = session_factory()
            try:
                return self._finalize_failure(
                    db_fail,
                    checkpoint_id=checkpoint_id,
                    claim_token=claim_token,
                    cp_snapshot=cp_snapshot,
                    exc=exc,
                    non_retryable=not _is_retryable_exception(exc),
                )
            finally:
                db_fail.close()

        db2 = session_factory()
        try:
            ok = integrity_service.finalize_checkpoint_anchoring(
                db2,
                checkpoint_id,
                claim_token,
                anchor_status="anchored",
                anchor_provider=provider_name,
                anchor_uri=anchor_uri,
                anchor_proof=final_proof,
                anchored_at=anchored_at,
                last_error=None,
            )
            if not ok:
                return AnchorExecutionResult(
                    checkpoint_id=checkpoint_id,
                    anchor_mode=self.anchor_mode,
                    anchor_status="stale_claim_rejected",
                    anchor_provider=provider_name,
                    externally_anchored=False,
                    trusted_timestamp_verified=False,
                    immutable_storage_verified=False,
                    attempt_count=int(cp_snapshot["attempt_count"]),
                    last_error="stale_claim_token_rejected",
                    retryable=False,
                )
            return AnchorExecutionResult(
                checkpoint_id=checkpoint_id,
                anchor_mode=self.anchor_mode,
                anchor_status="anchored",
                anchor_provider=provider_name,
                externally_anchored=True,
                trusted_timestamp_verified=ts_ok,
                immutable_storage_verified=worm_ok,
                attempt_count=int(cp_snapshot["attempt_count"]),
                anchor_uri=anchor_uri,
                anchored_at=anchored_at,
                retryable=False,
            )
        finally:
            db2.close()

    def anchor_checkpoint(
        self,
        db: Session,
        checkpoint_id: str,
        *,
        expected_organization_id: Optional[str] = None,
        expected_scope_type: Optional[str] = None,
        expected_scope_id: Optional[str] = None,
    ) -> AnchorExecutionResult:
        """
        Single-session variant (for unit tests with an injected SQLAlchemy Session).
        Commits and ends the claim transaction before performing external network I/O.
        """
        from app.services.integrity_service import integrity_service

        if self.anchor_mode not in VALID_ANCHOR_MODES:
            raise ProviderConfigurationError(f"Unsupported ANCHOR_MODE '{self.anchor_mode}'.")

        prep = self._prepare_and_claim(
            db,
            checkpoint_id,
            expected_organization_id=expected_organization_id,
            expected_scope_type=expected_scope_type,
            expected_scope_id=expected_scope_id,
        )
        if isinstance(prep, AnchorExecutionResult):
            return prep

        claim_token, cp_snapshot, tsa, worm, cfg_error = prep
        if cfg_error is not None:
            return self._finalize_failure(
                db,
                checkpoint_id=checkpoint_id,
                claim_token=claim_token,
                cp_snapshot=cp_snapshot,
                exc=cfg_error,
                non_retryable=True,
            )

        def _persist_partial_single(partial_proof: dict[str, Any], provider_label: str) -> bool:
            updated = (
                db.query(IntegrityCheckpoint)
                .filter(
                    IntegrityCheckpoint.id == checkpoint_id,
                    IntegrityCheckpoint.claim_token == claim_token,
                )
                .update(
                    {
                        IntegrityCheckpoint.anchor_provider: provider_label,
                        IntegrityCheckpoint.anchor_proof: partial_proof,
                    },
                    synchronize_session=False,
                )
            )
            db.commit()
            return updated == 1

        try:
            provider_name, anchor_uri, anchored_at, final_proof, ts_ok, worm_ok = (
                self._execute_external_providers(
                    cp_snapshot=cp_snapshot,
                    tsa=tsa,
                    worm=worm,
                    persist_partial_proof_cb=_persist_partial_single,
                )
            )
        except Exception as exc:
            return self._finalize_failure(
                db,
                checkpoint_id=checkpoint_id,
                claim_token=claim_token,
                cp_snapshot=cp_snapshot,
                exc=exc,
                non_retryable=not _is_retryable_exception(exc),
            )

        ok = integrity_service.finalize_checkpoint_anchoring(
            db,
            checkpoint_id,
            claim_token,
            anchor_status="anchored",
            anchor_provider=provider_name,
            anchor_uri=anchor_uri,
            anchor_proof=final_proof,
            anchored_at=anchored_at,
            last_error=None,
        )
        if not ok:
            return AnchorExecutionResult(
                checkpoint_id=checkpoint_id,
                anchor_mode=self.anchor_mode,
                anchor_status="stale_claim_rejected",
                anchor_provider=provider_name,
                externally_anchored=False,
                trusted_timestamp_verified=False,
                immutable_storage_verified=False,
                attempt_count=int(cp_snapshot["attempt_count"]),
                last_error="stale_claim_token_rejected",
                retryable=False,
            )

        return AnchorExecutionResult(
            checkpoint_id=checkpoint_id,
            anchor_mode=self.anchor_mode,
            anchor_status="anchored",
            anchor_provider=provider_name,
            externally_anchored=True,
            trusted_timestamp_verified=ts_ok,
            immutable_storage_verified=worm_ok,
            attempt_count=int(cp_snapshot["attempt_count"]),
            anchor_uri=anchor_uri,
            anchored_at=anchored_at,
            retryable=False,
        )

    def _prepare_and_claim(
        self,
        db: Session,
        checkpoint_id: str,
        *,
        expected_organization_id: Optional[str],
        expected_scope_type: Optional[str],
        expected_scope_id: Optional[str],
    ) -> AnchorExecutionResult | tuple[
        str,
        dict[str, Any],
        Optional[ExternalAnchorProvider],
        Optional[ExternalAnchorProvider],
        Optional[Exception],
    ]:
        from app.services.integrity_service import integrity_service

        cp = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == checkpoint_id).first()
        if cp is None:
            raise ProviderVerificationError(f"Checkpoint '{checkpoint_id}' not found.")

        if expected_scope_type is not None and cp.scope_type != expected_scope_type:
            raise ProviderSecurityError("Checkpoint scope_type mismatch.")
        if expected_scope_id is not None and cp.scope_id != expected_scope_id:
            raise ProviderSecurityError("Checkpoint scope_id mismatch.")

        owning_org = resolve_checkpoint_organization_id(db, cp)
        if expected_organization_id is not None and owning_org != expected_organization_id:
            raise ProviderSecurityError("Cross-organization checkpoint anchoring denied.")

        _verify_checkpoint_local_integrity_and_chain(db, cp)

        if self.anchor_mode == "disabled":
            db.commit()
            return AnchorExecutionResult(
                checkpoint_id=cp.id,
                anchor_mode="disabled",
                anchor_status=cp.anchor_status,
                anchor_provider=cp.anchor_provider,
                externally_anchored=False,
                trusted_timestamp_verified=False,
                immutable_storage_verified=False,
                attempt_count=int(cp.attempt_count or 0),
                last_error=cp.last_error,
                retryable=False,
            )

        if cp.anchor_status == "anchored":
            ext_ok, ts_ok, worm_ok = self.verify_checkpoint_proof(cp)
            db.commit()
            return AnchorExecutionResult(
                checkpoint_id=cp.id,
                anchor_mode=self.anchor_mode,
                anchor_status="anchored" if ext_ok else "verification_mismatch",
                anchor_provider=cp.anchor_provider,
                externally_anchored=ext_ok,
                trusted_timestamp_verified=ts_ok,
                immutable_storage_verified=worm_ok,
                attempt_count=int(cp.attempt_count or 0),
                anchor_uri=cp.anchor_uri,
                anchored_at=cp.anchored_at,
                retryable=False,
            )

        existing_proof = dict(cp.anchor_proof) if isinstance(cp.anchor_proof, dict) else {}
        meta = existing_proof.get("anchoring_meta") if isinstance(existing_proof.get("anchoring_meta"), dict) else {}
        if (
            cp.anchor_status == "retry_exhausted"
            or int(cp.attempt_count or 0) >= self.max_attempts
            or meta.get("retry_exhausted") is True
            or meta.get("non_retryable") is True
        ):
            db.commit()
            return AnchorExecutionResult(
                checkpoint_id=cp.id,
                anchor_mode=self.anchor_mode,
                anchor_status="retry_exhausted",
                anchor_provider=cp.anchor_provider,
                externally_anchored=False,
                trusted_timestamp_verified=bool(meta.get("trusted_timestamp_verified")),
                immutable_storage_verified=bool(meta.get("immutable_storage_verified")),
                attempt_count=int(cp.attempt_count or 0),
                last_error=cp.last_error,
                retryable=False,
            )

        if cp.anchor_status == "failed" and cp.next_retry_at is not None and _to_utc(cp.next_retry_at) > _utc_now():
            db.commit()
            return AnchorExecutionResult(
                checkpoint_id=cp.id,
                anchor_mode=self.anchor_mode,
                anchor_status="backoff_pending",
                anchor_provider=cp.anchor_provider,
                externally_anchored=False,
                trusted_timestamp_verified=bool(meta.get("trusted_timestamp_verified")),
                immutable_storage_verified=False,
                attempt_count=int(cp.attempt_count or 0),
                last_error="retry_backoff_pending",
                retryable=True,
            )

        # Validate provider configuration before touching external network
        cfg_error: Optional[Exception] = None
        tsa: Optional[ExternalAnchorProvider] = None
        worm: Optional[ExternalAnchorProvider] = None
        try:
            tsa, worm = self.validate_mode_configuration()
        except Exception as exc:
            cfg_error = exc

        # Claim atomically (releases transaction cleanly via commit inside claim_checkpoint_for_anchoring)
        manifest = _checkpoint_manifest_dict(cp)
        snapshot = {
            "id": cp.id,
            "scope_type": cp.scope_type,
            "scope_id": cp.scope_id,
            "checkpoint_seq": int(cp.checkpoint_seq),
            "event_count": int(cp.event_count),
            "head_hash": cp.head_hash,
            "manifest_hash": cp.manifest_hash,
            "signing_key_id": cp.signing_key_id,
            "created_at": cp.created_at,
            "manifest": manifest,
            "existing_proof": existing_proof,
        }

        claim_token = integrity_service.claim_checkpoint_for_anchoring(
            db,
            cp.id,
            lease_seconds=self.lease_seconds,
            max_attempts=self.max_attempts,
            respect_backoff=True,
        )
        if not claim_token:
            latest = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp.id).first()
            if latest is None:
                return AnchorExecutionResult(
                    checkpoint_id=cp.id,
                    anchor_mode=self.anchor_mode,
                    anchor_status="unavailable",
                    anchor_provider=cp.anchor_provider,
                    externally_anchored=False,
                    trusted_timestamp_verified=False,
                    immutable_storage_verified=False,
                    attempt_count=int(cp.attempt_count or 0),
                    last_error="claim_unavailable",
                    retryable=False,
                )
            if latest.anchor_status == "anchored":
                ext_ok, ts_ok, worm_ok = self.verify_checkpoint_proof(latest)
                return AnchorExecutionResult(
                    checkpoint_id=latest.id,
                    anchor_mode=self.anchor_mode,
                    anchor_status="anchored" if ext_ok else "verification_mismatch",
                    anchor_provider=latest.anchor_provider,
                    externally_anchored=ext_ok,
                    trusted_timestamp_verified=ts_ok,
                    immutable_storage_verified=worm_ok,
                    attempt_count=int(latest.attempt_count or 0),
                    anchor_uri=latest.anchor_uri,
                    anchored_at=latest.anchored_at,
                    retryable=False,
                )
            if latest.anchor_status == "retry_exhausted" or int(latest.attempt_count or 0) >= self.max_attempts:
                return AnchorExecutionResult(
                    checkpoint_id=latest.id,
                    anchor_mode=self.anchor_mode,
                    anchor_status="retry_exhausted",
                    anchor_provider=latest.anchor_provider,
                    externally_anchored=False,
                    trusted_timestamp_verified=False,
                    immutable_storage_verified=False,
                    attempt_count=int(latest.attempt_count or 0),
                    last_error=latest.last_error,
                    retryable=False,
                )
            if latest.anchor_status == "failed" and latest.next_retry_at is not None:
                return AnchorExecutionResult(
                    checkpoint_id=latest.id,
                    anchor_mode=self.anchor_mode,
                    anchor_status="backoff_pending",
                    anchor_provider=latest.anchor_provider,
                    externally_anchored=False,
                    trusted_timestamp_verified=False,
                    immutable_storage_verified=False,
                    attempt_count=int(latest.attempt_count or 0),
                    last_error="retry_backoff_pending",
                    retryable=True,
                )
            return AnchorExecutionResult(
                checkpoint_id=latest.id,
                anchor_mode=self.anchor_mode,
                anchor_status="already_claimed" if latest.anchor_status == "anchoring" else latest.anchor_status,
                anchor_provider=latest.anchor_provider,
                externally_anchored=False,
                trusted_timestamp_verified=False,
                immutable_storage_verified=False,
                attempt_count=int(latest.attempt_count or 0),
                last_error="claim_unavailable",
                retryable=True,
            )

        refreshed = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp.id).first()
        snapshot["attempt_count"] = int(refreshed.attempt_count if refreshed else ((cp.attempt_count or 0) + 1))
        return claim_token, snapshot, tsa, worm, cfg_error

    def _finalize_failure(
        self,
        db: Session,
        *,
        checkpoint_id: str,
        claim_token: str,
        cp_snapshot: dict[str, Any],
        exc: Exception,
        non_retryable: bool,
    ) -> AnchorExecutionResult:
        from app.services.integrity_service import integrity_service

        attempt_num = int(cp_snapshot.get("attempt_count") or 1)
        exhausted = non_retryable or (attempt_num >= self.max_attempts)
        safe_err = _classify_safe_error(exc)

        partial_proof = getattr(exc, "_partial_anchor_proof", None)
        if isinstance(partial_proof, dict):
            merged_proof = dict(partial_proof)
        else:
            merged_proof = dict(cp_snapshot.get("existing_proof") or {})
            merged_proof.setdefault("manifest", cp_snapshot.get("manifest"))

        has_valid_tsa = isinstance(merged_proof.get("rfc3161"), dict)
        meta = dict(merged_proof.get("anchoring_meta") or {})
        meta.update(
            {
                "mode": self.anchor_mode,
                "trusted_timestamp_verified": has_valid_tsa and bool(meta.get("trusted_timestamp_verified")),
                "immutable_storage_verified": False,
                "retry_exhausted": exhausted,
                "non_retryable": non_retryable,
            }
        )
        next_retry_dt: Optional[datetime] = None
        if not exhausted:
            backoff = self.retry_backoff_seconds * (2 ** max(0, attempt_num - 1))
            next_retry_dt = _utc_now() + timedelta(seconds=backoff)
            meta["next_retry_at"] = next_retry_dt.isoformat()
        else:
            meta.pop("next_retry_at", None)
        merged_proof["anchoring_meta"] = meta

        final_db_status = "retry_exhausted" if exhausted else "failed"
        ok = integrity_service.finalize_checkpoint_anchoring(
            db,
            checkpoint_id,
            claim_token,
            anchor_status=final_db_status,
            anchor_provider=self.anchor_mode if self.anchor_mode != "disabled" else "local",
            anchor_uri=None,
            anchor_proof=merged_proof,
            anchored_at=None,
            last_error=safe_err,
            next_retry_at=next_retry_dt,
        )
        if not ok:
            return AnchorExecutionResult(
                checkpoint_id=checkpoint_id,
                anchor_mode=self.anchor_mode,
                anchor_status="stale_claim_rejected",
                anchor_provider=self.anchor_mode,
                externally_anchored=False,
                trusted_timestamp_verified=False,
                immutable_storage_verified=False,
                attempt_count=attempt_num,
                last_error="stale_claim_token_rejected",
                retryable=False,
            )

        return AnchorExecutionResult(
            checkpoint_id=checkpoint_id,
            anchor_mode=self.anchor_mode,
            anchor_status="retry_exhausted" if exhausted else "failed",
            anchor_provider=self.anchor_mode,
            externally_anchored=False,
            trusted_timestamp_verified=bool(meta.get("trusted_timestamp_verified")),
            immutable_storage_verified=False,
            attempt_count=attempt_num,
            last_error=safe_err,
            retryable=not exhausted,
        )

    def verify_checkpoint_proof(self, cp: Optional[IntegrityCheckpoint]) -> tuple[bool, bool, bool]:
        """
        Independently verifies persisted external checkpoint proofs without trusting
        database flags alone. Never fails open or passes partial hybrid proofs.
        Returns (externally_anchored, trusted_timestamp_verified, immutable_storage_verified).
        """
        if cp is None or cp.manifest_hash is None:
            return False, False, False
        if cp.anchor_provider == "local" or cp.anchor_status == "local_only":
            return False, False, False
        if not verify_manifest_integrity(cp) or not verify_checkpoint_hmac(cp):
            return False, False, False

        proof = cp.anchor_proof if isinstance(cp.anchor_proof, dict) else {}
        ts_verified = False
        worm_verified = False

        if isinstance(proof.get("rfc3161"), dict):
            tsa = self._resolve_tsa_provider(strict=False)
            if tsa is not None and tsa.is_configured():
                try:
                    ts_res = tsa.verify(
                        scope_type=cp.scope_type,
                        scope_id=cp.scope_id,
                        manifest_hash=cp.manifest_hash,
                        anchor_uri=None,
                        anchor_proof={"rfc3161": proof["rfc3161"]},
                    )
                    ts_verified = bool(ts_res.verified and ts_res.trusted_timestamp_verified)
                except AnchoringError:
                    ts_verified = False

        if isinstance(proof.get("worm"), dict):
            worm = self._resolve_worm_provider(strict=False)
            if worm is not None and worm.is_configured():
                try:
                    worm_res = worm.verify(
                        scope_type=cp.scope_type,
                        scope_id=cp.scope_id,
                        manifest_hash=cp.manifest_hash,
                        anchor_uri=cp.anchor_uri,
                        anchor_proof=proof,
                        checkpoint_id=cp.id,
                        signing_key_id=cp.signing_key_id,
                    )
                    worm_verified = bool(worm_res.verified and worm_res.immutable_storage_verified)
                except AnchoringError:
                    worm_verified = False

        if cp.anchor_status != "anchored":
            return False, ts_verified, worm_verified

        provider = (cp.anchor_provider or "").strip()
        if provider in ("rfc3161_only", "rfc3161_tsa"):
            return ts_verified, ts_verified, False
        if provider in ("worm_only", "aws_s3_worm", "minio_locked_test"):
            return worm_verified, False, worm_verified
        if provider == "hybrid":
            both_ok = ts_verified and worm_verified
            return both_ok, ts_verified, worm_verified
        return False, ts_verified, worm_verified

    def find_eligible_checkpoints_for_retry(
        self, db: Session, *, limit: int = 10
    ) -> list[IntegrityCheckpoint]:
        """
        Finds bounded eligible pending/failed/lease-expired v1 checkpoints using
        indexed SQL predicates so exhausted, non-retryable, active, or backoff-delayed
        checkpoints never starve newer eligible records.
        """
        if self.anchor_mode == "disabled":
            return []
        is_postgres = db.bind is not None and db.bind.dialect.name == "postgresql"
        now_expr = func.now() if is_postgres else _utc_now()

        return (
            db.query(IntegrityCheckpoint)
            .filter(
                IntegrityCheckpoint.manifest_hash.isnot(None),
                IntegrityCheckpoint.attempt_count < self.max_attempts,
                or_(
                    IntegrityCheckpoint.anchor_status == "pending",
                    and_(
                        IntegrityCheckpoint.anchor_status == "failed",
                        or_(
                            IntegrityCheckpoint.next_retry_at.is_(None),
                            IntegrityCheckpoint.next_retry_at <= now_expr,
                        ),
                    ),
                    and_(
                        IntegrityCheckpoint.anchor_status == "anchoring",
                        IntegrityCheckpoint.claim_expires_at < now_expr,
                    ),
                ),
            )
            .order_by(IntegrityCheckpoint.created_at.asc(), IntegrityCheckpoint.id.asc())
            .limit(max(1, int(limit)))
            .all()
        )

    def run_retry_sweep(
        self,
        session_factory: Callable[[], Session],
        *,
        limit: int = 5,
    ) -> list[AnchorExecutionResult]:
        if self.anchor_mode == "disabled":
            return []
        db = session_factory()
        try:
            eligible_ids = [cp.id for cp in self.find_eligible_checkpoints_for_retry(db, limit=limit)]
        finally:
            db.close()

        results: list[AnchorExecutionResult] = []
        for cp_id in eligible_ids:
            try:
                res = self.anchor_checkpoint_with_factory(session_factory, cp_id)
                results.append(res)
            except Exception as exc:
                logger.warning("Retry sweep failed for checkpoint %s (%s)", cp_id, type(exc).__name__)
        return results
