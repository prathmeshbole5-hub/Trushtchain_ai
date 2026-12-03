from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from typing import Any, Optional

from botocore.exceptions import ClientError
import pytest

from app.core.config import settings
from app.services.anchoring import (
    AWSS3WormProvider,
    ExternalAnchorProvider,
    MinIOLockedTestProvider,
    ProviderConfigurationError,
    ProviderSecurityError,
    ProviderTransientError,
    ProviderVerificationError,
    WORM_ENVELOPE_SCHEMA_VERSION,
    build_canonical_manifest,
)

_TEST_AK = "AKIAIOSFODNN7WORMEXAMPLE"
_TEST_SK = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYWORMEXAMPLEKEY"
_TEST_BUCKET = "trustchain-worm-audit-bucket"
_PUBLIC_DNS = lambda host, port: ["52.217.1.10"]


def _client_error(code: str, status: int = 400, message: str = "error") -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "S3Operation",
    )


class _InMemoryS3WormMock:
    """In-memory AWS S3 Object Lock simulator for deterministic unit tests."""

    def __init__(
        self,
        *,
        object_lock_enabled: bool = True,
        supports_if_none_match: bool = True,
        force_retention_mode: Optional[str] = None,
        force_retain_until: Optional[datetime] = None,
        drop_retention_metadata: bool = False,
        next_error: Optional[tuple[str, Exception]] = None,
    ) -> None:
        self.object_lock_enabled = object_lock_enabled
        self.supports_if_none_match = supports_if_none_match
        self.force_retention_mode = force_retention_mode
        self.force_retain_until = force_retain_until
        self.drop_retention_metadata = drop_retention_metadata
        self.next_error = next_error  # (op_name, exception)
        self.objects: dict[str, dict[str, Any]] = {}
        self.put_calls: list[dict[str, Any]] = []
        self.get_calls: list[dict[str, Any]] = []

    def _maybe_raise(self, op_name: str) -> None:
        if self.next_error and self.next_error[0] == op_name:
            exc = self.next_error[1]
            self.next_error = None
            raise exc

    def get_object_lock_configuration(self, *, Bucket: str) -> dict[str, Any]:
        self._maybe_raise("get_object_lock_configuration")
        if not self.object_lock_enabled:
            raise _client_error("ObjectLockConfigurationNotFoundError", 404, "No Object Lock config")
        return {"ObjectLockConfiguration": {"ObjectLockEnabled": "Enabled"}}

    def head_object(self, *, Bucket: str, Key: str, **kwargs: Any) -> dict[str, Any]:
        self._maybe_raise("head_object")
        obj = self.objects.get(Key)
        if obj is None:
            raise _client_error("404", 404, "Not Found")
        return {
            "ContentLength": len(obj["body"]),
            "ETag": obj["etag"],
            "VersionId": obj["version_id"],
        }

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **kwargs: Any) -> dict[str, Any]:
        self.put_calls.append({"Bucket": Bucket, "Key": Key, **kwargs})
        self._maybe_raise("put_object")

        if "IfNoneMatch" in kwargs:
            if not self.supports_if_none_match:
                raise _client_error("NotImplemented", 501, "IfNoneMatch unsupported")
            if kwargs["IfNoneMatch"] == "*" and Key in self.objects:
                raise _client_error("PreconditionFailed", 412, "At least one precondition failed")

        body_bytes = bytes(Body)
        sha_hex = hashlib.sha256(body_bytes).hexdigest()
        version_id = f"v-{len(self.put_calls):04d}"
        etag = f'"{hashlib.md5(body_bytes).hexdigest()}"'
        self.objects[Key] = {
            "body": body_bytes,
            "sha256": sha_hex,
            "etag": etag,
            "version_id": version_id,
            "mode": self.force_retention_mode or kwargs.get("ObjectLockMode"),
            "retain_until": self.force_retain_until or kwargs.get("ObjectLockRetainUntilDate"),
            "metadata": dict(kwargs.get("Metadata") or {}),
        }
        return {"ETag": etag, "VersionId": version_id}

    def get_object(self, *, Bucket: str, Key: str, **kwargs: Any) -> dict[str, Any]:
        self.get_calls.append({"Bucket": Bucket, "Key": Key, **kwargs})
        self._maybe_raise("get_object")
        obj = self.objects.get(Key)
        if obj is None:
            raise _client_error("NoSuchKey", 404, "The specified key does not exist.")
        return {
            "Body": io.BytesIO(obj["body"]),
            "ContentLength": len(obj["body"]),
            "ETag": obj["etag"],
            "VersionId": obj["version_id"],
        }

    def get_object_retention(self, *, Bucket: str, Key: str, **kwargs: Any) -> dict[str, Any]:
        self._maybe_raise("get_object_retention")
        obj = self.objects.get(Key)
        if obj is None:
            raise _client_error("NoSuchKey", 404, "The specified key does not exist.")
        if self.drop_retention_metadata:
            return {}
        ret: dict[str, Any] = {}
        if obj["mode"] is not None:
            ret["Mode"] = obj["mode"]
        if obj["retain_until"] is not None:
            ret["RetainUntilDate"] = obj["retain_until"]
        return {"Retention": ret} if ret else {}


def _sample_checkpoint(
    *,
    scope_type: str = "organization",
    scope_id: str = "ORG-TEST01",
    seq: int = 1,
    created_at: Optional[datetime] = None,
) -> tuple[dict[str, Any], str, str]:
    ts = (created_at or datetime.now(timezone.utc)).replace(microsecond=0)
    head_hash = "b" * 64
    prev_hash = "0" * 64
    manifest, _, manifest_hash = build_canonical_manifest(
        scope_type=scope_type,
        scope_id=scope_id,
        checkpoint_seq=seq,
        prev_checkpoint_hash=prev_hash,
        event_count=12,
        head_hash=head_hash,
        created_at=ts,
    )
    return manifest, manifest_hash, head_hash


def _make_aws_provider(mock_s3: _InMemoryS3WormMock, **overrides: Any) -> AWSS3WormProvider:
    params = dict(
        bucket=_TEST_BUCKET,
        region="us-east-1",
        access_key=_TEST_AK,
        secret_key=_TEST_SK,
        retention_days=365,
        environment="production",
        dns_resolver=_PUBLIC_DNS,
        s3_client=mock_s3,
    )
    params.update(overrides)
    return AWSS3WormProvider(**params)


def test_1_valid_compliance_upload_and_envelope_integrity():
    mock_s3 = _InMemoryS3WormMock()
    provider = _make_aws_provider(mock_s3)

    assert isinstance(provider, ExternalAnchorProvider)
    assert provider.is_configured() is True
    caps = provider.capability_check()
    assert caps.supports_immutable_storage is True
    assert caps.supports_trusted_timestamp is False
    assert caps.production_grade is True

    manifest, manifest_hash, head_hash = _sample_checkpoint()
    ev = provider.anchor(
        scope_type="organization",
        scope_id="ORG-TEST01",
        checkpoint_seq=1,
        event_count=12,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-0001",
        signing_key_id="trustchain-checkpoint-v1",
    )

    assert ev.provider_name == "aws_s3_worm"
    assert ev.provider_type == "immutable_storage"
    assert ev.production_grade is True
    assert ev.manifest_hash == manifest_hash
    expected_key = f"checkpoints/organization/ORG-TEST01/seq-000000000001-{manifest_hash}.json"
    assert ev.anchor_uri == f"s3://{_TEST_BUCKET}/{expected_key}"

    assert len(mock_s3.put_calls) == 1
    put = mock_s3.put_calls[0]
    assert put["IfNoneMatch"] == "*"
    assert put["ObjectLockMode"] == "COMPLIANCE"
    assert put["ChecksumSHA256"]

    stored = json.loads(mock_s3.objects[expected_key]["body"].decode("utf-8"))
    assert stored["schema_version"] == WORM_ENVELOPE_SCHEMA_VERSION
    assert stored["checkpoint_id"] == "CP-0001"
    assert stored["signing_key_id"] == "trustchain-checkpoint-v1"
    assert stored["manifest_hash"] == manifest_hash
    assert stored["retention"]["mode"] == "COMPLIANCE"

    proof_json = json.dumps(ev.proof_payload)
    assert _TEST_AK not in proof_json
    assert _TEST_SK not in proof_json
    assert "AWSAccessKeyId" not in proof_json


def test_2_missing_object_lock_support_rejected():
    mock_s3 = _InMemoryS3WormMock(object_lock_enabled=False)
    provider = _make_aws_provider(mock_s3)
    manifest, manifest_hash, head_hash = _sample_checkpoint()

    with pytest.raises(ProviderVerificationError, match="Object Lock|ObjectLock"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-TEST01",
            checkpoint_seq=1,
            event_count=12,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
        )
    assert len(mock_s3.put_calls) == 0


def test_3_governance_mode_rejected():
    mock_s3 = _InMemoryS3WormMock(force_retention_mode="GOVERNANCE")
    provider = _make_aws_provider(mock_s3)
    manifest, manifest_hash, head_hash = _sample_checkpoint()

    with pytest.raises(ProviderVerificationError, match="COMPLIANCE"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-TEST01",
            checkpoint_seq=1,
            event_count=12,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
        )


def test_4_missing_retention_metadata_rejected():
    mock_s3 = _InMemoryS3WormMock(drop_retention_metadata=True)
    provider = _make_aws_provider(mock_s3)
    manifest, manifest_hash, head_hash = _sample_checkpoint()

    with pytest.raises(ProviderVerificationError, match="Retention"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-TEST01",
            checkpoint_seq=1,
            event_count=12,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
        )


def test_5_insufficient_retention_rejected():
    short_until = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=30)
    mock_s3 = _InMemoryS3WormMock(force_retain_until=short_until)
    provider = _make_aws_provider(mock_s3, retention_days=365, min_retention_days=365)
    manifest, manifest_hash, head_hash = _sample_checkpoint()

    with pytest.raises(ProviderVerificationError, match="minimum retention"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-TEST01",
            checkpoint_seq=1,
            event_count=12,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
        )


def test_6_existing_object_retrieved_and_independently_verified_without_overwrite():
    mock_s3 = _InMemoryS3WormMock()
    provider = _make_aws_provider(mock_s3)
    manifest, manifest_hash, head_hash = _sample_checkpoint()

    first = provider.anchor(
        scope_type="organization",
        scope_id="ORG-TEST01",
        checkpoint_seq=1,
        event_count=12,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-RETRY-1",
    )
    key = first.proof_payload["worm"]["object_key"]
    original_version = mock_s3.objects[key]["version_id"]

    # Second attempt triggers PreconditionFailed (412) via If-None-Match: *
    second = provider.anchor(
        scope_type="organization",
        scope_id="ORG-TEST01",
        checkpoint_seq=1,
        event_count=12,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-RETRY-1",
        prior_proof=first.proof_payload,
    )
    assert second.anchor_uri == first.anchor_uri
    assert second.proof_payload["worm"]["envelope_sha256"] == first.proof_payload["worm"]["envelope_sha256"]
    assert mock_s3.objects[key]["version_id"] == original_version


def test_7_existing_object_with_mismatched_content_rejected():
    mock_s3 = _InMemoryS3WormMock()
    provider = _make_aws_provider(mock_s3)
    manifest, manifest_hash, head_hash = _sample_checkpoint()

    first = provider.anchor(
        scope_type="organization",
        scope_id="ORG-TEST01",
        checkpoint_seq=1,
        event_count=12,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-ORIG",
    )
    key = first.proof_payload["worm"]["object_key"]
    tampered_body = json.loads(mock_s3.objects[key]["body"].decode("utf-8"))
    tampered_body["checkpoint_id"] = "CP-TAMPERED"
    mock_s3.objects[key]["body"] = json.dumps(tampered_body, sort_keys=True, separators=(",", ":")).encode("utf-8")

    with pytest.raises(ProviderVerificationError, match="mismatch"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-TEST01",
            checkpoint_seq=1,
            event_count=12,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
            checkpoint_id="CP-ORIG",
        )
    # Never overwrote existing object
    assert b"CP-TAMPERED" in mock_s3.objects[key]["body"]


def test_8_digest_mismatch_fails_verification():
    mock_s3 = _InMemoryS3WormMock()
    provider = _make_aws_provider(mock_s3)
    manifest, manifest_hash, head_hash = _sample_checkpoint()

    ev = provider.anchor(
        scope_type="organization",
        scope_id="ORG-TEST01",
        checkpoint_seq=1,
        event_count=12,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-DIGEST",
    )
    key = ev.proof_payload["worm"]["object_key"]
    # Mutate stored object slightly (whitespace change) -> SHA-256 no longer matches proof
    mock_s3.objects[key]["body"] = mock_s3.objects[key]["body"] + b" "

    res = provider.verify(
        scope_type="organization",
        scope_id="ORG-TEST01",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
    )
    assert res.verified is False
    assert res.immutable_storage_verified is False
    assert "digest mismatch" in (res.reason or "").lower()


def test_9_invalid_evidence_envelope_fails_verification():
    mock_s3 = _InMemoryS3WormMock()
    provider = _make_aws_provider(mock_s3)
    manifest, manifest_hash, head_hash = _sample_checkpoint()

    ev = provider.anchor(
        scope_type="organization",
        scope_id="ORG-TEST01",
        checkpoint_seq=1,
        event_count=12,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-ENV",
    )
    key = ev.proof_payload["worm"]["object_key"]
    bad_bytes = json.dumps({"schema_version": 99, "garbage": True}).encode("utf-8")
    mock_s3.objects[key]["body"] = bad_bytes
    tampered_proof = json.loads(json.dumps(ev.proof_payload))
    tampered_proof["worm"]["envelope_sha256"] = hashlib.sha256(bad_bytes).hexdigest()

    res = provider.verify(
        scope_type="organization",
        scope_id="ORG-TEST01",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=tampered_proof,
    )
    assert res.verified is False
    assert "schema_version" in (res.reason or "")


def test_10_wrong_checkpoint_identity_rejected():
    mock_s3 = _InMemoryS3WormMock()
    provider = _make_aws_provider(mock_s3)
    manifest, manifest_hash, head_hash = _sample_checkpoint(scope_id="ORG-ALPHA")

    ev = provider.anchor(
        scope_type="organization",
        scope_id="ORG-ALPHA",
        checkpoint_seq=1,
        event_count=12,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-ALPHA-1",
    )

    # Wrong scope_id
    res_scope = provider.verify(
        scope_type="organization",
        scope_id="ORG-BRAVO",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
    )
    assert res_scope.verified is False

    # Wrong checkpoint_id
    res_cp = provider.verify(
        scope_type="organization",
        scope_id="ORG-ALPHA",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
        checkpoint_id="CP-WRONG-ID",
    )
    assert res_cp.verified is False
    assert "checkpoint_id" in (res_cp.reason or "")

    # Caller-supplied arbitrary bucket URI rejected
    res_uri = provider.verify(
        scope_type="organization",
        scope_id="ORG-ALPHA",
        manifest_hash=manifest_hash,
        anchor_uri="s3://attacker-bucket/" + ev.proof_payload["worm"]["object_key"],
        anchor_proof=ev.proof_payload,
    )
    assert res_uri.verified is False
    assert "bucket" in (res_uri.reason or "").lower()


def test_11_oversized_evidence_rejected():
    mock_s3 = _InMemoryS3WormMock()
    provider = _make_aws_provider(mock_s3, max_evidence_bytes=256)
    manifest, manifest_hash, head_hash = _sample_checkpoint()

    with pytest.raises(ProviderSecurityError, match="exceeds limit"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-TEST01",
            checkpoint_seq=1,
            event_count=12,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
        )

    # Also test oversized download rejection during verify()
    large_provider = _make_aws_provider(mock_s3, max_evidence_bytes=65_536)
    ev = large_provider.anchor(
        scope_type="organization",
        scope_id="ORG-TEST01",
        checkpoint_seq=1,
        event_count=12,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
    )
    res = provider.verify(
        scope_type="organization",
        scope_id="ORG-TEST01",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
    )
    assert res.verified is False
    assert "limit" in (res.reason or "").lower()


def test_12_transient_provider_failures_and_redirect_rejection():
    mock_s3 = _InMemoryS3WormMock(next_error=("put_object", _client_error("SlowDown", 503, "Slow down")))
    provider = _make_aws_provider(mock_s3)
    manifest, manifest_hash, head_hash = _sample_checkpoint()

    with pytest.raises(ProviderTransientError, match="SlowDown"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-TEST01",
            checkpoint_seq=1,
            event_count=12,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
        )

    mock_s3.next_error = ("put_object", _client_error("PermanentRedirect", 301, "Redirect"))
    with pytest.raises(ProviderSecurityError, match="redirect"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-TEST01",
            checkpoint_seq=1,
            event_count=12,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
        )


def test_13_production_rejection_of_minio_test_mode_and_minio_non_prod_behavior():
    with pytest.raises(ProviderSecurityError, match="production"):
        MinIOLockedTestProvider(
            bucket=_TEST_BUCKET,
            region="us-east-1",
            endpoint_url="http://minio:9000",
            access_key=_TEST_AK,
            secret_key=_TEST_SK,
            environment="production",
        )

    # Also verify AWS provider rejects HTTP endpoints and reused JWT secrets
    with pytest.raises(ProviderSecurityError, match="HTTPS"):
        AWSS3WormProvider(
            bucket=_TEST_BUCKET,
            region="us-east-1",
            endpoint_url="http://s3.example.com",
            access_key=_TEST_AK,
            secret_key=_TEST_SK,
            environment="production",
            dns_resolver=_PUBLIC_DNS,
        )

    with pytest.raises(ProviderSecurityError, match="isolated"):
        AWSS3WormProvider(
            bucket=_TEST_BUCKET,
            region="us-east-1",
            access_key=_TEST_AK,
            secret_key=settings.JWT_SECRET_KEY,
            environment="testing",
        )

    # Non-production MinIO works and NEVER reports production_grade=True
    mock_minio = _InMemoryS3WormMock(supports_if_none_match=False)
    minio_provider = MinIOLockedTestProvider(
        bucket=_TEST_BUCKET,
        region="us-east-1",
        endpoint_url="http://minio:9000",
        access_key=_TEST_AK,
        secret_key=_TEST_SK,
        environment="development",
        dns_resolver=lambda h, p: ["172.18.0.5"],
        s3_client=mock_minio,
    )
    caps = minio_provider.capability_check()
    assert caps.provider_name == "minio_locked_test"
    assert caps.supports_immutable_storage is True
    assert caps.production_grade is False

    manifest, manifest_hash, head_hash = _sample_checkpoint()
    ev = minio_provider.anchor(
        scope_type="organization",
        scope_id="ORG-TEST01",
        checkpoint_seq=1,
        event_count=12,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-MINIO-1",
    )
    assert ev.production_grade is False
    vr = minio_provider.verify(
        scope_type="organization",
        scope_id="ORG-TEST01",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
    )
    assert vr.verified is True
    assert vr.production_grade is False
    assert vr.immutable_storage_verified is True
    assert vr.trusted_timestamp_verified is False


def test_14_successful_independent_verification():
    mock_s3 = _InMemoryS3WormMock()
    provider = _make_aws_provider(mock_s3)
    manifest, manifest_hash, head_hash = _sample_checkpoint()

    ev = provider.anchor(
        scope_type="organization",
        scope_id="ORG-TEST01",
        checkpoint_seq=1,
        event_count=12,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-IND-1",
    )

    # Independently verify even with a fresh AWS provider instance pointing to same bucket
    verifier = _make_aws_provider(mock_s3)
    res = verifier.verify(
        scope_type="organization",
        scope_id="ORG-TEST01",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
    )
    assert res.verified is True
    assert res.production_grade is True
    assert res.immutable_storage_verified is True
    assert res.trusted_timestamp_verified is False
    assert res.offline_verifiable is False
    assert res.metadata["retention_mode"] == "COMPLIANCE"
    assert res.metadata["checkpoint_id"] == "CP-IND-1"


def test_15_failed_verification_when_object_or_metadata_unavailable():
    mock_s3 = _InMemoryS3WormMock()
    provider = _make_aws_provider(mock_s3)
    manifest, manifest_hash, head_hash = _sample_checkpoint()

    ev = provider.anchor(
        scope_type="organization",
        scope_id="ORG-TEST01",
        checkpoint_seq=1,
        event_count=12,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-MISSING-META",
    )

    # 1. Retention metadata disappears / downgraded -> verify fails despite prior anchor success
    mock_s3.drop_retention_metadata = True
    res_no_ret = provider.verify(
        scope_type="organization",
        scope_id="ORG-TEST01",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
    )
    assert res_no_ret.verified is False
    assert res_no_ret.immutable_storage_verified is False

    # 2. Live S3 retention downgraded to GOVERNANCE -> verify fails even though JSON envelope still says COMPLIANCE
    mock_s3.drop_retention_metadata = False
    key = ev.proof_payload["worm"]["object_key"]
    mock_s3.objects[key]["mode"] = "GOVERNANCE"
    res_gov = provider.verify(
        scope_type="organization",
        scope_id="ORG-TEST01",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
    )
    assert res_gov.verified is False
    assert "COMPLIANCE" in (res_gov.reason or "")

    # 3. Object deleted from bucket -> verify fails
    del mock_s3.objects[key]
    res_deleted = provider.verify(
        scope_type="organization",
        scope_id="ORG-TEST01",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
    )
    assert res_deleted.verified is False
    assert res_deleted.immutable_storage_verified is False
