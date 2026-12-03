import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from app.core.config import settings
from app.services.anchoring.base import (
    AnchoringError,
    AnchorEvidence,
    ExternalVerifyResult,
    ProviderCapabilities,
    ProviderConfigurationError,
    ProviderSecurityError,
    ProviderTransientError,
    ProviderType,
    ProviderVerificationError,
)
from app.services.anchoring.ssrf import (
    ResolverFn,
    SafeNetworkPolicy,
    validate_external_provider_url,
)

WORM_ENVELOPE_SCHEMA_VERSION = 1
DEFAULT_MAX_EVIDENCE_BYTES = 5_242_880  # 5 MiB ceiling

_KEY_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_TRANSIENT_S3_ERROR_CODES = frozenset(
    {
        "Throttling",
        "ThrottlingException",
        "SlowDown",
        "RequestTimeout",
        "RequestTimeoutException",
        "InternalError",
        "ServiceUnavailable",
        "PriorRequestNotComplete",
    }
)
_EXISTING_OBJECT_ERROR_CODES = frozenset(
    {
        "PreconditionFailed",
        "ConditionalRequestConflict",
    }
)
_MISSING_LOCK_OR_OBJECT_CODES = frozenset(
    {
        "ObjectLockConfigurationNotFoundError",
        "NoSuchObjectLockConfiguration",
        "NoSuchKey",
        "NoSuchBucket",
        "NotFound",
        "404",
    }
)


def _validate_version_id(value: Any, *, required: bool, source: str) -> Optional[str]:
    if value is None:
        if required:
            raise ProviderVerificationError(f"Missing WORM object VersionId ({source}).")
        return None
    if (
        not isinstance(value, str)
        or not value.strip()
        or value != value.strip()
        or len(value) > 1024
        or any(ch.isspace() or ord(ch) < 32 for ch in value)
        or value.lower() == "null"
    ):
        raise ProviderVerificationError(f"Malformed WORM object VersionId ({source}).")
    return value


def _canonical_json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _parse_utc_datetime(raw: Any, field_name: str) -> datetime:
    if isinstance(raw, datetime):
        return _to_utc(raw)
    if isinstance(raw, str):
        candidate = raw.strip()
        if candidate.endswith("Z"):
            candidate = candidate[:-1] + "+00:00"
        try:
            return _to_utc(datetime.fromisoformat(candidate))
        except ValueError as exc:
            raise ProviderVerificationError(f"Invalid timestamp for '{field_name}'.") from exc
    raise ProviderVerificationError(f"Missing or invalid timestamp for '{field_name}'.")


def _validate_sha256_hex(value: str, field_name: str) -> str:
    if not isinstance(value, str) or len(value) != 64:
        raise ProviderConfigurationError(f"{field_name} must be a 64-character SHA-256 hex digest.")
    try:
        int(value, 16)
    except ValueError as exc:
        raise ProviderConfigurationError(f"{field_name} must be valid hexadecimal.") from exc
    return value.lower()


def _sanitize_key_segment(value: str, field_name: str) -> str:
    raw = (value or "").strip()
    if (
        not raw
        or raw in (".", "..")
        or ".." in raw
        or "/" in raw
        or "\\" in raw
        or not _KEY_SEGMENT_RE.match(raw)
    ):
        raise ProviderSecurityError(f"Unsafe or invalid S3 key segment for '{field_name}'.")
    return raw


def _build_deterministic_object_key(
    *,
    scope_type: str,
    scope_id: str,
    checkpoint_seq: int,
    manifest_hash: str,
) -> str:
    safe_scope_type = _sanitize_key_segment(scope_type, "scope_type")
    safe_scope_id = _sanitize_key_segment(scope_id, "scope_id")
    if int(checkpoint_seq) < 1:
        raise ProviderConfigurationError("checkpoint_seq must be >= 1.")
    clean_hash = _validate_sha256_hex(manifest_hash, "manifest_hash")
    return f"checkpoints/{safe_scope_type}/{safe_scope_id}/seq-{int(checkpoint_seq):012d}-{clean_hash}.json"


def _parse_s3_uri(anchor_uri: str, expected_bucket: str) -> str:
    raw = (anchor_uri or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        raise ProviderSecurityError("Invalid WORM anchor URI.")
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "s3":
        raise ProviderSecurityError("WORM anchor URI must use the 's3://' scheme.")
    if parsed.netloc != expected_bucket:
        raise ProviderSecurityError("WORM anchor URI bucket does not match configured bucket.")
    if parsed.query or parsed.fragment or parsed.params:
        raise ProviderSecurityError("WORM anchor URI must not contain query parameters or fragments.")
    key = parsed.path.lstrip("/")
    if not key or ".." in key or "\\" in key:
        raise ProviderSecurityError("Unsafe or empty WORM object key in anchor URI.")
    return key


def _extract_client_error_details(exc: Exception) -> tuple[str, Optional[int]]:
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return "", None
    err = response.get("Error") or {}
    meta = response.get("ResponseMetadata") or {}
    code = str(err.get("Code") or "")
    status = meta.get("HTTPStatusCode")
    try:
        status_int = int(status) if status is not None else None
    except (TypeError, ValueError):
        status_int = None
    return code, status_int


def _translate_s3_exception(exc: Exception, operation: str) -> AnchoringError:
    if isinstance(exc, AnchoringError):
        return exc

    code, status = _extract_client_error_details(exc)
    if status is not None and 300 <= status < 400:
        return ProviderSecurityError(f"S3 HTTP redirect ({status}) rejected during {operation}.")
    if code in ("RedirectError", "PermanentRedirect", "TemporaryRedirect"):
        return ProviderSecurityError(f"S3 redirect ({code}) rejected during {operation}.")

    if (
        code in _TRANSIENT_S3_ERROR_CODES
        or status in (429, 500, 502, 503, 504)
        or type(exc).__name__
        in (
            "EndpointConnectionError",
            "ConnectTimeoutError",
            "ReadTimeoutError",
            "ConnectionClosedError",
            "TimeoutError",
        )
    ):
        detail = f"code={code}" if code else type(exc).__name__
        return ProviderTransientError(f"Transient S3 error during {operation} ({detail}).")

    if code in _MISSING_LOCK_OR_OBJECT_CODES or status == 404:
        return ProviderVerificationError(
            f"S3 Object Lock or evidence object missing during {operation} (code={code or status})."
        )

    detail = f"code={code}" if code else type(exc).__name__
    return ProviderVerificationError(f"S3 failure during {operation} ({detail}).")


def _validate_credential_isolation(access_key: Optional[str], secret_key: Optional[str]) -> None:
    jwt_secret = (settings.JWT_SECRET_KEY or "").strip()
    cp_secret = (settings.CHECKPOINT_SIGNING_KEY or "").strip()
    for name, val in (("access_key", access_key), ("secret_key", secret_key)):
        cleaned = (val or "").strip()
        if not cleaned:
            continue
        if (jwt_secret and cleaned == jwt_secret) or (cp_secret and cleaned == cp_secret):
            raise ProviderSecurityError(
                f"WORM {name} must be isolated and must never reuse JWT or checkpoint signing secrets."
            )


def _read_bounded_body(body: Any, max_bytes: int) -> bytes:
    if isinstance(body, (bytes, bytearray)):
        raw = bytes(body)
        if len(raw) > max_bytes:
            raise ProviderSecurityError(f"WORM evidence object exceeds {max_bytes} byte limit.")
        return raw

    if hasattr(body, "read"):
        chunks: list[bytes] = []
        total = 0
        try:
            while True:
                chunk = body.read(65_536)
                if not chunk:
                    break
                if not isinstance(chunk, (bytes, bytearray)):
                    raise ProviderVerificationError("S3 response stream returned non-bytes content.")
                total += len(chunk)
                if total > max_bytes:
                    raise ProviderSecurityError(f"WORM evidence object exceeds {max_bytes} byte limit.")
                chunks.append(bytes(chunk))
        finally:
            if hasattr(body, "close"):
                try:
                    body.close()
                except Exception:
                    pass
        return b"".join(chunks)

    raise ProviderVerificationError("S3 get_object response missing readable Body.")


class _BaseS3ObjectLockProvider:
    """
    Shared S3 Object Lock WORM storage engine implementing ExternalAnchorProvider.

    Subclasses explicitly lock down production vs test-only mode semantics.
    """

    provider_name: str = "aws_s3_worm"
    provider_type: ProviderType = "immutable_storage"

    def __init__(
        self,
        *,
        bucket: Optional[str] = None,
        region: Optional[str] = None,
        endpoint_url: Optional[str] = None,
        access_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        retention_days: Optional[int] = None,
        min_retention_days: Optional[int] = None,
        environment: Optional[str] = None,
        connect_timeout_seconds: Optional[float] = None,
        read_timeout_seconds: Optional[float] = None,
        max_evidence_bytes: Optional[int] = None,
        dns_resolver: Optional[ResolverFn] = None,
        s3_client: Optional[Any] = None,
        s3_client_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.environment = (environment if environment is not None else settings.ENVIRONMENT).strip().lower()
        self.bucket = (bucket if bucket is not None else (settings.ANCHOR_S3_BUCKET or "")).strip()
        self.region = (region if region is not None else (settings.ANCHOR_S3_REGION or "us-east-1")).strip()
        raw_endpoint = endpoint_url if endpoint_url is not None else settings.ANCHOR_S3_ENDPOINT_URL
        self.endpoint_url: Optional[str] = raw_endpoint.strip() if raw_endpoint and raw_endpoint.strip() else None
        raw_ak = access_key if access_key is not None else settings.ANCHOR_S3_ACCESS_KEY
        raw_sk = secret_key if secret_key is not None else settings.ANCHOR_S3_SECRET_KEY
        self._access_key: Optional[str] = raw_ak.strip() if raw_ak and raw_ak.strip() else None
        self._secret_key: Optional[str] = raw_sk.strip() if raw_sk and raw_sk.strip() else None

        _validate_credential_isolation(self._access_key, self._secret_key)

        self.retention_days = int(
            retention_days if retention_days is not None else settings.ANCHOR_S3_RETENTION_DAYS
        )
        self.min_retention_days = int(
            min_retention_days if min_retention_days is not None else self.retention_days
        )
        if self.retention_days < 1 or self.min_retention_days < 1:
            raise ProviderConfigurationError("WORM retention_days and min_retention_days must be >= 1.")
        if self.min_retention_days > self.retention_days:
            raise ProviderConfigurationError("WORM min_retention_days cannot exceed configured retention_days.")

        self.connect_timeout_seconds = float(
            connect_timeout_seconds
            if connect_timeout_seconds is not None
            else settings.ANCHOR_S3_CONNECT_TIMEOUT_SECONDS
        )
        self.read_timeout_seconds = float(
            read_timeout_seconds
            if read_timeout_seconds is not None
            else settings.ANCHOR_S3_READ_TIMEOUT_SECONDS
        )
        self.max_evidence_bytes = int(
            max_evidence_bytes if max_evidence_bytes is not None else settings.ANCHOR_PROOF_MAX_BYTES
        )
        if self.connect_timeout_seconds <= 0 or self.read_timeout_seconds <= 0:
            raise ProviderConfigurationError("WORM S3 network timeouts must be positive.")
        if self.max_evidence_bytes <= 0:
            raise ProviderConfigurationError("WORM max_evidence_bytes must be positive.")

        self.network_policy = SafeNetworkPolicy(
            connect_timeout_seconds=self.connect_timeout_seconds,
            read_timeout_seconds=self.read_timeout_seconds,
            max_response_bytes=self.max_evidence_bytes,
            follow_redirects=False,
            require_https=(not self._allow_http_endpoint()),
        )
        self.dns_resolver = dns_resolver
        self._s3_client = s3_client
        self._s3_client_factory = s3_client_factory

        self._validate_mode_and_endpoint()

    def _allow_http_endpoint(self) -> bool:
        return False

    def _allow_private_endpoint(self) -> bool:
        return False

    def _supports_if_none_match(self) -> bool:
        return True

    def _is_production_grade(self) -> bool:
        return False

    def _addressing_style(self) -> str:
        return "virtual"

    def _validate_mode_and_endpoint(self) -> None:
        if self.endpoint_url:
            validate_external_provider_url(
                self.endpoint_url,
                environment=self.environment,
                allow_http_in_non_prod=self._allow_http_endpoint(),
                allow_private_in_test=self._allow_private_endpoint(),
                resolver=self.dns_resolver,
            )

    def is_configured(self) -> bool:
        return bool(self.bucket and self.region and self._access_key and self._secret_key)

    def _require_configured(self) -> None:
        self._validate_mode_and_endpoint()
        if not self.is_configured():
            raise ProviderConfigurationError(
                f"{self.provider_name} requires configured bucket, region, and dedicated S3 credentials."
            )

    def _get_client(self) -> Any:
        if self._s3_client is not None:
            return self._s3_client
        if self._s3_client_factory is not None:
            return self._s3_client_factory()

        target_url = self.endpoint_url or f"https://s3.{self.region}.amazonaws.com"
        validate_external_provider_url(
            target_url,
            environment=self.environment,
            allow_http_in_non_prod=self._allow_http_endpoint(),
            allow_private_in_test=self._allow_private_endpoint(),
            resolver=self.dns_resolver,
        )

        import boto3  # type: ignore
        from botocore.config import Config  # type: ignore

        client_cfg = Config(
            connect_timeout=self.connect_timeout_seconds,
            read_timeout=self.read_timeout_seconds,
            retries={"max_attempts": 1, "mode": "standard"},
            s3={"addressing_style": self._addressing_style()},
        )
        kwargs: dict[str, Any] = {
            "region_name": self.region,
            "aws_access_key_id": self._access_key,
            "aws_secret_access_key": self._secret_key,
            "verify": True,
            "config": client_cfg,
        }
        if self.endpoint_url:
            kwargs["endpoint_url"] = self.endpoint_url
        client = boto3.client("s3", **kwargs)

        def _reject_redirects(http_response: Any = None, **_: Any) -> None:
            status = getattr(http_response, "status_code", None)
            if isinstance(status, int) and 300 <= status < 400:
                raise ProviderSecurityError(f"S3 HTTP redirect ({status}) prohibited.")

        client.meta.events.register("before-parse.s3.*", _reject_redirects)
        return client

    def _assert_bucket_object_lock_enabled(self, client: Any) -> None:
        try:
            resp = client.get_object_lock_configuration(Bucket=self.bucket)
        except Exception as exc:
            raise _translate_s3_exception(exc, "get_object_lock_configuration") from exc

        lock_cfg = (resp or {}).get("ObjectLockConfiguration")
        if not isinstance(lock_cfg, dict) or lock_cfg.get("ObjectLockEnabled") != "Enabled":
            raise ProviderVerificationError(
                f"Configured bucket '{self.bucket}' does not have ObjectLockEnabled='Enabled'."
            )

    def _verify_live_retention(
        self,
        client: Any,
        *,
        object_key: str,
        reference_created_at: datetime,
        version_id: Optional[str] = None,
    ) -> datetime:
        req: dict[str, Any] = {"Bucket": self.bucket, "Key": object_key}
        if version_id:
            req["VersionId"] = version_id
        try:
            resp = client.get_object_retention(**req)
        except Exception as exc:
            raise _translate_s3_exception(exc, "get_object_retention") from exc

        retention = (resp or {}).get("Retention")
        if not isinstance(retention, dict):
            raise ProviderVerificationError("S3 GetObjectRetention did not return Retention metadata.")

        mode = retention.get("Mode")
        if mode != "COMPLIANCE":
            raise ProviderVerificationError(
                f"WORM object retention mode must be 'COMPLIANCE', got '{mode}'."
            )

        raw_until = retention.get("RetainUntilDate")
        if raw_until is None:
            raise ProviderVerificationError("S3 Object Lock RetainUntilDate is missing.")
        retain_until = _parse_utc_datetime(raw_until, "RetainUntilDate")

        min_required_until = reference_created_at.replace(microsecond=0) + timedelta(
            days=self.min_retention_days
        )
        if retain_until < min_required_until:
            raise ProviderVerificationError(
                "S3 Object Lock RetainUntilDate does not satisfy configured minimum retention duration."
            )
        return retain_until

    def _validate_envelope_and_identity(
        self,
        *,
        raw_bytes: bytes,
        expected_scope_type: str,
        expected_scope_id: str,
        expected_manifest_hash: str,
        expected_checkpoint_seq: Optional[int] = None,
        expected_checkpoint_id: Optional[str] = None,
        expected_event_count: Optional[int] = None,
        expected_head_hash: Optional[str] = None,
        expected_manifest: Optional[dict[str, Any]] = None,
        expected_rfc3161: Optional[dict[str, Any]] = None,
        expected_signing_key_id: Optional[str] = None,
        expected_envelope_sha256: Optional[str] = None,
    ) -> tuple[dict[str, Any], str, datetime]:
        actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        if expected_envelope_sha256 is not None:
            clean_expected_sha = _validate_sha256_hex(expected_envelope_sha256, "envelope_sha256")
            if not hmac.compare_digest(actual_sha256, clean_expected_sha):
                raise ProviderVerificationError("Retrieved WORM evidence SHA-256 digest mismatch.")

        try:
            envelope = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise ProviderVerificationError("Malformed JSON in WORM evidence envelope.") from exc

        if not isinstance(envelope, dict):
            raise ProviderVerificationError("WORM evidence envelope must be a JSON object.")

        if envelope.get("schema_version") != WORM_ENVELOPE_SCHEMA_VERSION:
            raise ProviderVerificationError("Unsupported WORM evidence envelope schema_version.")
        if envelope.get("provider") != self.provider_name:
            raise ProviderVerificationError("WORM evidence envelope provider mismatch.")
        if envelope.get("provider_type") != "immutable_storage":
            raise ProviderVerificationError("WORM evidence envelope provider_type mismatch.")

        env_scope_type = envelope.get("scope_type")
        env_scope_id = envelope.get("scope_id")
        if env_scope_type != expected_scope_type or env_scope_id != expected_scope_id:
            raise ProviderVerificationError("WORM evidence envelope scope identity mismatch.")

        env_checkpoint_id = envelope.get("checkpoint_id")
        if not isinstance(env_checkpoint_id, str) or not env_checkpoint_id.strip():
            raise ProviderVerificationError("WORM evidence envelope missing checkpoint_id.")
        if expected_checkpoint_id is not None and env_checkpoint_id != expected_checkpoint_id:
            raise ProviderVerificationError("WORM evidence envelope checkpoint_id mismatch.")

        env_seq = envelope.get("checkpoint_seq")
        if not isinstance(env_seq, int) or env_seq < 1:
            raise ProviderVerificationError("WORM evidence envelope invalid checkpoint_seq.")
        if expected_checkpoint_seq is not None and env_seq != int(expected_checkpoint_seq):
            raise ProviderVerificationError("WORM evidence envelope checkpoint_seq mismatch.")

        env_manifest_hash = envelope.get("manifest_hash")
        if not isinstance(env_manifest_hash, str) or not hmac.compare_digest(
            env_manifest_hash.lower(), expected_manifest_hash.lower()
        ):
            raise ProviderVerificationError("WORM evidence envelope manifest_hash mismatch.")

        if expected_event_count is not None and envelope.get("event_count") != int(expected_event_count):
            raise ProviderVerificationError("WORM evidence envelope event_count mismatch.")
        if expected_head_hash is not None and not hmac.compare_digest(
            str(envelope.get("head_hash") or "").lower(), expected_head_hash.lower()
        ):
            raise ProviderVerificationError("WORM evidence envelope head_hash mismatch.")

        manifest_obj = envelope.get("manifest")
        if not isinstance(manifest_obj, dict):
            raise ProviderVerificationError("WORM evidence envelope missing canonical manifest object.")
        manifest_sha = hashlib.sha256(_canonical_json_bytes(manifest_obj)).hexdigest()
        if not hmac.compare_digest(manifest_sha, expected_manifest_hash.lower()):
            raise ProviderVerificationError("Canonical manifest SHA-256 does not match manifest_hash.")
        if expected_manifest is not None:
            expected_manifest_sha = hashlib.sha256(_canonical_json_bytes(expected_manifest)).hexdigest()
            if not hmac.compare_digest(manifest_sha, expected_manifest_sha):
                raise ProviderVerificationError("WORM evidence envelope manifest content mismatch.")

        if (
            manifest_obj.get("scope_type") != expected_scope_type
            or manifest_obj.get("scope_id") != expected_scope_id
            or manifest_obj.get("checkpoint_seq") != env_seq
        ):
            raise ProviderVerificationError("Canonical manifest checkpoint identity mismatch.")

        created_at = _parse_utc_datetime(envelope.get("created_at"), "created_at")

        retention_block = envelope.get("retention")
        if not isinstance(retention_block, dict) or retention_block.get("mode") != "COMPLIANCE":
            raise ProviderVerificationError("WORM evidence envelope missing valid COMPLIANCE retention block.")

        if expected_rfc3161 is not None:
            env_rfc = envelope.get("rfc3161")
            if not isinstance(env_rfc, dict):
                raise ProviderVerificationError("Hybrid WORM evidence envelope missing embedded rfc3161 proof.")
            if not hmac.compare_digest(_canonical_json_bytes(env_rfc), _canonical_json_bytes(expected_rfc3161)):
                raise ProviderVerificationError("WORM evidence envelope rfc3161 proof mismatch.")

        env_signing_key_id = envelope.get("signing_key_id")
        if env_signing_key_id is not None:
            if (
                not isinstance(env_signing_key_id, str)
                or not env_signing_key_id.strip()
                or env_signing_key_id != env_signing_key_id.strip()
                or len(env_signing_key_id) > 64
            ):
                raise ProviderVerificationError("WORM evidence envelope contains malformed signing_key_id.")

        if expected_signing_key_id is not None:
            if not isinstance(expected_signing_key_id, str) or not expected_signing_key_id.strip():
                raise ProviderVerificationError("Expected signing_key_id must be a non-empty string.")
            if not isinstance(env_signing_key_id, str) or not hmac.compare_digest(
                env_signing_key_id, expected_signing_key_id.strip()
            ):
                raise ProviderVerificationError(
                    "WORM evidence envelope signing_key_id mismatch or missing."
                )

        return envelope, actual_sha256, created_at

    def _fetch_and_verify_object(
        self,
        client: Any,
        *,
        object_key: str,
        scope_type: str,
        scope_id: str,
        manifest_hash: str,
        checkpoint_seq: Optional[int] = None,
        checkpoint_id: Optional[str] = None,
        event_count: Optional[int] = None,
        head_hash: Optional[str] = None,
        manifest: Optional[dict[str, Any]] = None,
        expected_rfc3161: Optional[dict[str, Any]] = None,
        expected_signing_key_id: Optional[str] = None,
        expected_envelope_sha256: Optional[str] = None,
        version_id: Optional[str] = None,
    ) -> tuple[dict[str, Any], str, datetime, datetime, Optional[str], Optional[str]]:
        self._assert_bucket_object_lock_enabled(client)

        expected_version = _validate_version_id(version_id, required=False, source="proof")
        get_kwargs: dict[str, Any] = {"Bucket": self.bucket, "Key": object_key}
        if expected_version:
            get_kwargs["VersionId"] = expected_version
        try:
            get_resp = client.get_object(**get_kwargs)
        except Exception as exc:
            raise _translate_s3_exception(exc, "get_object") from exc

        returned_version = _validate_version_id(
            (get_resp or {}).get("VersionId"),
            required=True,
            source="S3 get_object",
        )
        assert returned_version is not None
        if expected_version is not None and not hmac.compare_digest(returned_version, expected_version):
            raise ProviderVerificationError(
                f"WORM object VersionId mismatch: expected '{expected_version}', got '{returned_version}'."
            )

        content_len = (get_resp or {}).get("ContentLength")
        if content_len is not None:
            try:
                if int(content_len) > self.max_evidence_bytes:
                    raise ProviderSecurityError(
                        f"WORM evidence object ContentLength exceeds {self.max_evidence_bytes} byte limit."
                    )
            except (TypeError, ValueError):
                pass

        raw_bytes = _read_bounded_body((get_resp or {}).get("Body"), self.max_evidence_bytes)
        envelope, actual_sha256, created_at = self._validate_envelope_and_identity(
            raw_bytes=raw_bytes,
            expected_scope_type=scope_type,
            expected_scope_id=scope_id,
            expected_manifest_hash=manifest_hash,
            expected_checkpoint_seq=checkpoint_seq,
            expected_checkpoint_id=checkpoint_id,
            expected_event_count=event_count,
            expected_head_hash=head_hash,
            expected_manifest=manifest,
            expected_rfc3161=expected_rfc3161,
            expected_signing_key_id=expected_signing_key_id,
            expected_envelope_sha256=expected_envelope_sha256,
        )

        returned_etag = (get_resp or {}).get("ETag")
        if isinstance(returned_etag, str):
            returned_etag = returned_etag.strip('"')

        retain_until = self._verify_live_retention(
            client,
            object_key=object_key,
            reference_created_at=created_at,
            version_id=returned_version,
        )
        return envelope, actual_sha256, created_at, retain_until, returned_version, returned_etag

    def anchor(
        self,
        *,
        scope_type: str,
        scope_id: str,
        checkpoint_seq: int,
        event_count: int,
        head_hash: str,
        manifest_hash: str,
        manifest: dict[str, Any],
        prior_proof: Optional[dict[str, Any]] = None,
        checkpoint_id: Optional[str] = None,
        signing_key_id: Optional[str] = None,
    ) -> AnchorEvidence:
        self._require_configured()

        clean_manifest_hash = _validate_sha256_hex(manifest_hash, "manifest_hash")
        clean_head_hash = _validate_sha256_hex(head_hash, "head_hash")
        if int(event_count) < 0:
            raise ProviderConfigurationError("event_count must be >= 0.")
        if not isinstance(manifest, dict):
            raise ProviderConfigurationError("manifest must be a dictionary.")

        computed_manifest_sha = hashlib.sha256(_canonical_json_bytes(manifest)).hexdigest()
        if not hmac.compare_digest(computed_manifest_sha, clean_manifest_hash):
            raise ProviderVerificationError("Provided manifest does not match manifest_hash.")
        if (
            manifest.get("scope_type") != scope_type
            or manifest.get("scope_id") != scope_id
            or manifest.get("checkpoint_seq") != int(checkpoint_seq)
        ):
            raise ProviderVerificationError("Manifest scope/sequence identity does not match checkpoint args.")

        prior_top = prior_proof if isinstance(prior_proof, dict) else {}
        prior_worm = prior_top.get("worm") if isinstance(prior_top.get("worm"), dict) else {}
        effective_checkpoint_id = (
            (checkpoint_id or "").strip()
            or str(prior_worm.get("checkpoint_id") or "").strip()
            or str(prior_top.get("checkpoint_id") or "").strip()
            or f"{scope_type}:{scope_id}:seq-{int(checkpoint_seq):012d}"
        )
        effective_signing_key_id = (
            (signing_key_id or "").strip()
            or str(prior_worm.get("signing_key_id") or "").strip()
            or str(prior_top.get("signing_key_id") or "").strip()
            or None
        )
        prior_expected_sha = prior_worm.get("envelope_sha256") if isinstance(prior_worm.get("envelope_sha256"), str) else None

        object_key = _build_deterministic_object_key(
            scope_type=scope_type,
            scope_id=scope_id,
            checkpoint_seq=checkpoint_seq,
            manifest_hash=clean_manifest_hash,
        )

        now_utc = datetime.now(timezone.utc).replace(microsecond=0)
        if manifest.get("created_at") is not None:
            created_at_dt = _parse_utc_datetime(manifest["created_at"], "manifest.created_at").replace(microsecond=0)
        else:
            created_at_dt = now_utc

        retain_base = max(created_at_dt, now_utc)
        retain_until = retain_base + timedelta(days=self.retention_days)

        envelope: dict[str, Any] = {
            "schema_version": WORM_ENVELOPE_SCHEMA_VERSION,
            "provider": self.provider_name,
            "provider_type": "immutable_storage",
            "checkpoint_id": effective_checkpoint_id,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "checkpoint_seq": int(checkpoint_seq),
            "event_count": int(event_count),
            "head_hash": clean_head_hash,
            "manifest_hash": clean_manifest_hash,
            "manifest": manifest,
            "signing_key_id": effective_signing_key_id,
            "created_at": created_at_dt.isoformat(),
            "retention": {
                "mode": "COMPLIANCE",
                "retention_days": int(self.retention_days),
                "retain_until": retain_until.isoformat(),
            },
        }
        prior_rfc3161 = (
            prior_proof.get("rfc3161")
            if isinstance(prior_proof, dict) and isinstance(prior_proof.get("rfc3161"), dict)
            else None
        )
        if prior_rfc3161 is not None:
            envelope["rfc3161"] = prior_rfc3161
        envelope_bytes = _canonical_json_bytes(envelope)
        if len(envelope_bytes) > self.max_evidence_bytes:
            raise ProviderSecurityError(
                f"WORM evidence envelope size ({len(envelope_bytes)} bytes) exceeds limit ({self.max_evidence_bytes} bytes)."
            )

        envelope_sha256 = hashlib.sha256(envelope_bytes).hexdigest()
        checksum_b64 = base64.b64encode(bytes.fromhex(envelope_sha256)).decode("ascii")

        client = self._get_client()
        self._assert_bucket_object_lock_enabled(client)

        already_exists = False
        put_version_id: Optional[str] = None
        put_etag: Optional[str] = None

        if not self._supports_if_none_match():
            try:
                client.head_object(Bucket=self.bucket, Key=object_key)
                already_exists = True
            except Exception as head_exc:
                code, status = _extract_client_error_details(head_exc)
                if code in ("404", "NoSuchKey", "NotFound") or status == 404:
                    already_exists = False
                else:
                    raise _translate_s3_exception(head_exc, "head_object") from head_exc

        if not already_exists:
            put_kwargs: dict[str, Any] = {
                "Bucket": self.bucket,
                "Key": object_key,
                "Body": envelope_bytes,
                "ContentType": "application/json",
                "ChecksumSHA256": checksum_b64,
                "ObjectLockMode": "COMPLIANCE",
                "ObjectLockRetainUntilDate": retain_until,
                "Metadata": {
                    "checkpoint_id": effective_checkpoint_id,
                    "scope_type": scope_type,
                    "scope_id": scope_id,
                    "checkpoint_seq": str(int(checkpoint_seq)),
                    "manifest_hash": clean_manifest_hash,
                    "envelope_sha256": envelope_sha256,
                    "schema_version": str(WORM_ENVELOPE_SCHEMA_VERSION),
                },
            }
            if self._supports_if_none_match():
                put_kwargs["IfNoneMatch"] = "*"

            try:
                put_resp = client.put_object(**put_kwargs)
                put_version_id = _validate_version_id(
                    (put_resp or {}).get("VersionId"),
                    required=True,
                    source="S3 put_object",
                )
                raw_etag = (put_resp or {}).get("ETag")
                if isinstance(raw_etag, str):
                    put_etag = raw_etag.strip('"')
            except Exception as put_exc:
                code, status = _extract_client_error_details(put_exc)
                if code in _EXISTING_OBJECT_ERROR_CODES or status in (409, 412):
                    already_exists = True
                elif not isinstance(self, AWSS3WormProvider) and code == "NotImplemented":
                    # Fallback ONLY for non-production S3-compatible test servers lacking If-None-Match
                    try:
                        client.head_object(Bucket=self.bucket, Key=object_key)
                        already_exists = True
                    except Exception as head_exc:
                        h_code, h_status = _extract_client_error_details(head_exc)
                        if h_code in ("404", "NoSuchKey", "NotFound") or h_status == 404:
                            del put_kwargs["IfNoneMatch"]
                            try:
                                put_resp = client.put_object(**put_kwargs)
                                put_version_id = _validate_version_id(
                                    (put_resp or {}).get("VersionId"),
                                    required=True,
                                    source="S3 put_object",
                                )
                            except Exception as retry_exc:
                                raise _translate_s3_exception(retry_exc, "put_object") from retry_exc
                        else:
                            raise _translate_s3_exception(head_exc, "head_object") from head_exc
                else:
                    raise _translate_s3_exception(put_exc, "put_object") from put_exc

        if already_exists:
            prior_version_id = _validate_version_id(
                prior_worm.get("version_id"),
                required=False,
                source="prior worm proof",
            )
            verified_env, actual_sha256, verified_created_at, verified_retain_until, ver_id, ver_etag = (
                self._fetch_and_verify_object(
                    client,
                    object_key=object_key,
                    scope_type=scope_type,
                    scope_id=scope_id,
                    manifest_hash=clean_manifest_hash,
                    checkpoint_seq=checkpoint_seq,
                    checkpoint_id=effective_checkpoint_id,
                    event_count=event_count,
                    head_hash=clean_head_hash,
                    manifest=manifest,
                    expected_rfc3161=prior_rfc3161,
                    expected_signing_key_id=effective_signing_key_id,
                    expected_envelope_sha256=prior_expected_sha,
                    version_id=prior_version_id,
                )
            )
            final_sha256 = actual_sha256
            final_created_at = verified_created_at
            final_retain_until = verified_retain_until
            final_version_id = ver_id
            final_etag = ver_etag
            final_signing_key_id = verified_env.get("signing_key_id")
        else:
            final_retain_until = self._verify_live_retention(
                client,
                object_key=object_key,
                reference_created_at=created_at_dt,
                version_id=put_version_id,
            )
            final_sha256 = envelope_sha256
            final_created_at = created_at_dt
            final_version_id = put_version_id
            final_etag = put_etag
            final_signing_key_id = effective_signing_key_id

        anchor_uri = f"s3://{self.bucket}/{object_key}"
        proof_worm: dict[str, Any] = {
            "schema_version": WORM_ENVELOPE_SCHEMA_VERSION,
            "provider": self.provider_name,
            "bucket": self.bucket,
            "region": self.region,
            "object_key": object_key,
            "version_id": final_version_id,
            "etag": final_etag,
            "envelope_sha256": final_sha256,
            "manifest_hash": clean_manifest_hash,
            "checkpoint_id": effective_checkpoint_id,
            "checkpoint_seq": int(checkpoint_seq),
            "signing_key_id": final_signing_key_id,
            "created_at": final_created_at.isoformat(),
            "retention_mode": "COMPLIANCE",
            "retain_until": final_retain_until.isoformat(),
            "retention_days": int(self.retention_days),
            "production_grade": self._is_production_grade(),
        }

        return AnchorEvidence(
            provider_name=self.provider_name,
            provider_type="immutable_storage",
            manifest_hash=clean_manifest_hash,
            anchor_uri=anchor_uri,
            anchored_at=final_created_at,
            proof_payload={"worm": proof_worm},
            production_grade=self._is_production_grade(),
        )

    def verify(
        self,
        *,
        scope_type: str,
        scope_id: str,
        manifest_hash: str,
        anchor_uri: Optional[str],
        anchor_proof: Optional[dict[str, Any]],
        checkpoint_id: Optional[str] = None,
        signing_key_id: Optional[str] = None,
    ) -> ExternalVerifyResult:
        try:
            self._require_configured()
            clean_manifest_hash = _validate_sha256_hex(manifest_hash, "manifest_hash")
        except (ProviderConfigurationError, ProviderSecurityError) as exc:
            return ExternalVerifyResult(
                verified=False,
                provider_name=self.provider_name,
                provider_type="immutable_storage",
                production_grade=False,
                offline_verifiable=False,
                reason=str(exc),
            )

        if not isinstance(anchor_proof, dict) or not isinstance(anchor_proof.get("worm"), dict):
            return ExternalVerifyResult(
                verified=False,
                provider_name=self.provider_name,
                provider_type="immutable_storage",
                production_grade=False,
                offline_verifiable=False,
                reason="Missing worm proof payload.",
            )

        wproof = anchor_proof["worm"]
        if wproof.get("provider") not in (None, self.provider_name):
            return ExternalVerifyResult(
                verified=False,
                provider_name=self.provider_name,
                provider_type="immutable_storage",
                production_grade=False,
                offline_verifiable=False,
                reason="WORM proof provider does not match configured provider.",
            )
        if wproof.get("bucket") not in (None, self.bucket):
            return ExternalVerifyResult(
                verified=False,
                provider_name=self.provider_name,
                provider_type="immutable_storage",
                production_grade=False,
                offline_verifiable=False,
                reason="WORM proof bucket does not match configured bucket.",
            )

        object_key = wproof.get("object_key")
        expected_sha256 = wproof.get("envelope_sha256")
        if not isinstance(object_key, str) or not object_key.strip():
            return ExternalVerifyResult(
                verified=False,
                provider_name=self.provider_name,
                provider_type="immutable_storage",
                production_grade=False,
                offline_verifiable=False,
                reason="Missing object_key in worm proof payload.",
            )
        if not isinstance(expected_sha256, str) or not expected_sha256.strip():
            return ExternalVerifyResult(
                verified=False,
                provider_name=self.provider_name,
                provider_type="immutable_storage",
                production_grade=False,
                offline_verifiable=False,
                reason="Missing envelope_sha256 in worm proof payload.",
            )

        try:
            safe_scope_type = _sanitize_key_segment(scope_type, "scope_type")
            safe_scope_id = _sanitize_key_segment(scope_id, "scope_id")
            if anchor_uri is not None:
                uri_key = _parse_s3_uri(anchor_uri, self.bucket)
                if uri_key != object_key:
                    raise ProviderSecurityError("WORM anchor_uri key does not match proof object_key.")
            expected_prefix = f"checkpoints/{safe_scope_type}/{safe_scope_id}/"
            if not object_key.startswith(expected_prefix) or not object_key.endswith(f"-{clean_manifest_hash}.json"):
                raise ProviderVerificationError(
                    "WORM object_key does not match expected tenant scope or manifest_hash."
                )

            effective_checkpoint_id = checkpoint_id or (
                wproof.get("checkpoint_id") if isinstance(wproof.get("checkpoint_id"), str) else None
            )
            raw_seq = wproof.get("checkpoint_seq")
            expected_seq = int(raw_seq) if raw_seq is not None else None
            version_id = _validate_version_id(
                wproof.get("version_id"),
                required=True,
                source="worm proof payload",
            )
            expected_rfc3161 = (
                anchor_proof.get("rfc3161")
                if isinstance(anchor_proof.get("rfc3161"), dict)
                else None
            )
            raw_proof_key_id = wproof.get("signing_key_id")
            if raw_proof_key_id is not None:
                if (
                    not isinstance(raw_proof_key_id, str)
                    or not raw_proof_key_id.strip()
                    or raw_proof_key_id != raw_proof_key_id.strip()
                    or len(raw_proof_key_id) > 64
                ):
                    raise ProviderVerificationError("Malformed signing_key_id in WORM proof payload.")

            expected_signing_key_id: Optional[str] = None
            if signing_key_id is not None:
                if (
                    not isinstance(signing_key_id, str)
                    or not signing_key_id.strip()
                    or signing_key_id != signing_key_id.strip()
                    or len(signing_key_id) > 64
                ):
                    raise ProviderVerificationError("Malformed expected signing_key_id.")
                if raw_proof_key_id is not None and not hmac.compare_digest(raw_proof_key_id, signing_key_id):
                    raise ProviderVerificationError("WORM proof payload signing_key_id does not match checkpoint.")
                expected_signing_key_id = signing_key_id
            elif raw_proof_key_id is not None:
                expected_signing_key_id = raw_proof_key_id

            client = self._get_client()
            envelope, actual_sha256, created_at, retain_until, returned_version, _ = (
                self._fetch_and_verify_object(
                    client,
                    object_key=object_key,
                    scope_type=scope_type,
                    scope_id=scope_id,
                    manifest_hash=clean_manifest_hash,
                    checkpoint_seq=expected_seq,
                    checkpoint_id=effective_checkpoint_id,
                    expected_rfc3161=expected_rfc3161,
                    expected_signing_key_id=expected_signing_key_id,
                    expected_envelope_sha256=expected_sha256,
                    version_id=version_id,
                )
            )
        except ProviderTransientError:
            raise
        except (ProviderVerificationError, ProviderConfigurationError, ProviderSecurityError) as exc:
            return ExternalVerifyResult(
                verified=False,
                provider_name=self.provider_name,
                provider_type="immutable_storage",
                production_grade=False,
                offline_verifiable=False,
                reason=str(exc),
            )

        return ExternalVerifyResult(
            verified=True,
            provider_name=self.provider_name,
            provider_type="immutable_storage",
            production_grade=self._is_production_grade(),
            trusted_timestamp_verified=False,
            immutable_storage_verified=True,
            offline_verifiable=False,
            verified_at=retain_until,
            reason="S3 Object Lock COMPLIANCE retention and WORM evidence envelope digest verified.",
            metadata={
                "bucket": self.bucket,
                "object_key": object_key,
                "version_id": returned_version,
                "envelope_sha256": actual_sha256,
                "checkpoint_id": envelope["checkpoint_id"],
                "checkpoint_seq": envelope["checkpoint_seq"],
                "retention_mode": "COMPLIANCE",
                "retain_until": retain_until.isoformat(),
                "created_at": created_at.isoformat(),
            },
        )


class AWSS3WormProvider(_BaseS3ObjectLockProvider):
    """Production-grade AWS S3 Object Lock COMPLIANCE immutable storage provider."""

    provider_name = "aws_s3_worm"
    provider_type: ProviderType = "immutable_storage"

    def _allow_http_endpoint(self) -> bool:
        return False

    def _allow_private_endpoint(self) -> bool:
        return False

    def _supports_if_none_match(self) -> bool:
        return True

    def _is_production_grade(self) -> bool:
        return self.is_configured()

    def _addressing_style(self) -> str:
        return "virtual"

    def capability_check(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_name=self.provider_name,
            provider_type="immutable_storage",
            supports_trusted_timestamp=False,
            supports_immutable_storage=True,
            supports_transparency_log=False,
            supports_offline_verification=False,
            production_grade=self._is_production_grade(),
            notes="AWS S3 Object Lock COMPLIANCE WORM immutable checkpoint evidence storage.",
        )


class MinIOLockedTestProvider(_BaseS3ObjectLockProvider):
    """
    Explicit non-production MinIO Object Lock test provider.

    Blocked in production environments and never reports production_grade=True.
    """

    provider_name = "minio_locked_test"
    provider_type: ProviderType = "immutable_storage"

    def __init__(
        self,
        *,
        allow_http_in_non_prod: bool = True,
        allow_private_in_test: bool = True,
        use_if_none_match: bool = True,
        **kwargs: Any,
    ) -> None:
        self._allow_http_non_prod_flag = bool(allow_http_in_non_prod)
        self._allow_private_test_flag = bool(allow_private_in_test)
        self._use_if_none_match_flag = bool(use_if_none_match)
        super().__init__(**kwargs)

    def _allow_http_endpoint(self) -> bool:
        return self.environment != "production" and self._allow_http_non_prod_flag

    def _allow_private_endpoint(self) -> bool:
        return self.environment != "production" and self._allow_private_test_flag

    def _supports_if_none_match(self) -> bool:
        return self._use_if_none_match_flag

    def _is_production_grade(self) -> bool:
        return False

    def _addressing_style(self) -> str:
        return "path"

    def _validate_mode_and_endpoint(self) -> None:
        if self.environment == "production":
            raise ProviderSecurityError(
                "MinIOLockedTestProvider is strictly prohibited when ENVIRONMENT=production."
            )
        if self.endpoint_url:
            validate_external_provider_url(
                self.endpoint_url,
                environment=self.environment,
                allow_http_in_non_prod=self._allow_http_endpoint(),
                allow_private_in_test=self._allow_private_endpoint(),
                resolver=self.dns_resolver,
            )

    def is_configured(self) -> bool:
        if self.environment == "production":
            return False
        return bool(super().is_configured() and self.endpoint_url)

    def capability_check(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_name=self.provider_name,
            provider_type="immutable_storage",
            supports_trusted_timestamp=False,
            supports_immutable_storage=True,
            supports_transparency_log=False,
            supports_offline_verification=False,
            production_grade=False,
            notes="Non-production MinIO Object Lock test provider; never classified as AWS production WORM.",
        )


def create_worm_provider_from_settings(
    *,
    s3_client: Optional[Any] = None,
    s3_client_factory: Optional[Callable[[], Any]] = None,
    dns_resolver: Optional[ResolverFn] = None,
) -> _BaseS3ObjectLockProvider:
    """Builds the configured WORM storage provider without wiring into checkpoint lifecycle."""
    mode = (settings.ANCHOR_S3_PROVIDER_MODE or "disabled").strip()
    if mode == "aws_s3_worm":
        return AWSS3WormProvider(
            s3_client=s3_client,
            s3_client_factory=s3_client_factory,
            dns_resolver=dns_resolver,
        )
    if mode == "minio_locked_test":
        return MinIOLockedTestProvider(
            s3_client=s3_client,
            s3_client_factory=s3_client_factory,
            dns_resolver=dns_resolver,
        )
    raise ProviderConfigurationError(
        f"WORM provider is not enabled (ANCHOR_S3_PROVIDER_MODE='{mode}')."
    )
