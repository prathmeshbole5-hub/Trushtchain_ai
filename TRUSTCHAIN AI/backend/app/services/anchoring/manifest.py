import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Any, Optional
from app.core.config import settings

MANIFEST_VERSION = 1
LEGACY_JWT_KEY_ID = "legacy-jwt-hmac"
JWT_FALLBACK_KEY_ID = "jwt-hmac-fallback"


def normalize_utc_iso(ts: datetime) -> str:
    ts_utc = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)
    return ts_utc.isoformat()


def build_canonical_manifest(
    scope_type: str,
    scope_id: str,
    checkpoint_seq: int,
    prev_checkpoint_hash: str,
    event_count: int,
    head_hash: str,
    created_at: datetime | str,
) -> tuple[dict[str, Any], str, str]:
    """
    Constructs the deterministic canonical v1 checkpoint manifest, its compact
    sorted JSON string, and its SHA-256 manifest_hash.
    """
    created_iso = created_at if isinstance(created_at, str) else normalize_utc_iso(created_at)
    manifest: dict[str, Any] = {
        "manifest_version": MANIFEST_VERSION,
        "scope_type": scope_type,
        "scope_id": scope_id,
        "checkpoint_seq": int(checkpoint_seq),
        "prev_checkpoint_hash": prev_checkpoint_hash,
        "event_count": int(event_count),
        "head_hash": head_hash,
        "created_at": created_iso,
    }
    canonical_json = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
    manifest_hash = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
    return manifest, canonical_json, manifest_hash


def _load_retired_verification_keys() -> dict[str, str]:
    raw = settings.CHECKPOINT_VERIFICATION_KEYS_JSON
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {
                str(k): str(v)
                for k, v in parsed.items()
                if isinstance(k, str) and isinstance(v, str) and v
            }
    except Exception:
        return {}
    return {}


def resolve_active_signing_key() -> tuple[str, str]:
    """
    Resolves the active local checkpoint HMAC signing key and key ID.
    Never emits an 'hmac-v2' / 'checkpoint-hmac-v2' identifier when falling back
    to JWT_SECRET_KEY.
    """
    dedicated_key = (settings.CHECKPOINT_SIGNING_KEY or "").strip()
    if dedicated_key:
        key_id = (settings.CHECKPOINT_SIGNING_KEY_ID or "").strip() or "checkpoint-hmac-v2"
        if key_id in (LEGACY_JWT_KEY_ID, JWT_FALLBACK_KEY_ID):
            raise ValueError(f"Reserved signing_key_id '{key_id}' cannot be used with CHECKPOINT_SIGNING_KEY.")
        return key_id, dedicated_key
    return JWT_FALLBACK_KEY_ID, settings.JWT_SECRET_KEY


def resolve_verification_secrets(signing_key_id: Optional[str]) -> list[str]:
    """
    Resolves candidate HMAC verification secrets for a persisted checkpoint
    strictly scoped to its recorded signing_key_id.
    """
    retired = _load_retired_verification_keys()
    effective_id = signing_key_id or LEGACY_JWT_KEY_ID
    secrets_out: list[str] = []

    if effective_id in (LEGACY_JWT_KEY_ID, JWT_FALLBACK_KEY_ID):
        if settings.JWT_SECRET_KEY:
            secrets_out.append(settings.JWT_SECRET_KEY)
        if effective_id in retired and retired[effective_id] not in secrets_out:
            secrets_out.append(retired[effective_id])
        return secrets_out

    dedicated_key = (settings.CHECKPOINT_SIGNING_KEY or "").strip()
    if dedicated_key and effective_id == settings.CHECKPOINT_SIGNING_KEY_ID:
        secrets_out.append(dedicated_key)
    if effective_id in retired and retired[effective_id] not in secrets_out:
        secrets_out.append(retired[effective_id])
    return secrets_out


def compute_legacy_checkpoint_signature(
    scope_id: str,
    scope_type: str,
    event_count: int,
    head_hash: str,
    secret: str,
) -> str:
    if scope_type == "audit":
        payload = f"{scope_id}:{event_count}:{head_hash}"
    else:
        payload = f"{scope_type}:{scope_id}:{event_count}:{head_hash}"
    return hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def compute_v1_checkpoint_signature(
    signing_key_id: str,
    manifest_hash: str,
    secret: str,
) -> str:
    payload = f"v1:{signing_key_id}:{manifest_hash}"
    return hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_manifest_integrity(checkpoint: Any) -> bool:
    """Verifies that a v1 checkpoint's manifest_hash matches its database fields."""
    if not checkpoint.manifest_hash:
        return True
    if checkpoint.checkpoint_seq is None or not checkpoint.prev_checkpoint_hash:
        return False
    _, _, recomputed_hash = build_canonical_manifest(
        scope_type=checkpoint.scope_type,
        scope_id=checkpoint.scope_id,
        checkpoint_seq=checkpoint.checkpoint_seq,
        prev_checkpoint_hash=checkpoint.prev_checkpoint_hash,
        event_count=checkpoint.event_count,
        head_hash=checkpoint.head_hash,
        created_at=checkpoint.created_at,
    )
    if not hmac.compare_digest(checkpoint.manifest_hash, recomputed_hash):
        return False

    proof = checkpoint.anchor_proof if isinstance(checkpoint.anchor_proof, dict) else {}
    stored_manifest = proof.get("manifest")
    if isinstance(stored_manifest, dict):
        canonical_stored = json.dumps(stored_manifest, sort_keys=True, separators=(",", ":"))
        stored_hash = hashlib.sha256(canonical_stored.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(checkpoint.manifest_hash, stored_hash):
            return False
    return True


def verify_checkpoint_hmac(checkpoint: Any) -> bool:
    """
    Validates local HMAC authenticity for both legacy pre-manifest checkpoints
    and v1 manifest-backed checkpoints using key-separated verification lookup.
    """
    if not checkpoint.signature:
        return False
    if checkpoint.manifest_hash is None:
        secrets_list = resolve_verification_secrets(checkpoint.signing_key_id or LEGACY_JWT_KEY_ID)
        for sec in secrets_list:
            expected = compute_legacy_checkpoint_signature(
                checkpoint.scope_id,
                checkpoint.scope_type,
                checkpoint.event_count,
                checkpoint.head_hash,
                sec,
            )
            if hmac.compare_digest(checkpoint.signature, expected):
                return True
        return False

    if not verify_manifest_integrity(checkpoint):
        return False

    effective_key_id = checkpoint.signing_key_id
    if not effective_key_id:
        return False
    secrets_list = resolve_verification_secrets(effective_key_id)
    for sec in secrets_list:
        expected = compute_v1_checkpoint_signature(effective_key_id, checkpoint.manifest_hash, sec)
        if hmac.compare_digest(checkpoint.signature, expected):
            return True
    return False
