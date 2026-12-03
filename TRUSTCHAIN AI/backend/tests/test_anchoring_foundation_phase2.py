from datetime import datetime, timezone
import hashlib
import pytest

from types import SimpleNamespace
from app.core.config import Settings, settings
from app.services.anchoring import (
    AnchorEvidence,
    ExternalAnchorProvider,
    ExternalVerifyResult,
    JWT_FALLBACK_KEY_ID,
    LEGACY_JWT_KEY_ID,
    ProviderCapabilities,
    ProviderSecurityError,
    SafeNetworkPolicy,
    build_canonical_manifest,
    compute_legacy_checkpoint_signature,
    compute_v1_checkpoint_signature,
    is_disallowed_ip,
    reject_caller_supplied_endpoint,
    resolve_active_signing_key,
    validate_external_provider_url,
    verify_checkpoint_hmac,
)


def test_anchoring_dataclasses_and_invariants():
    good_hash = hashlib.sha256(b"checkpoint-manifest").hexdigest()
    now = datetime.now(timezone.utc)

    caps = ProviderCapabilities(
        provider_name="digicert_tsa",
        provider_type="trusted_timestamp",
        supports_trusted_timestamp=True,
        supports_offline_verification=True,
        production_grade=True,
    )
    assert caps.supports_trusted_timestamp is True
    assert caps.supports_immutable_storage is False

    ev = AnchorEvidence(
        provider_name="digicert_tsa",
        provider_type="trusted_timestamp",
        manifest_hash=good_hash,
        anchor_uri="https://timestamp.digicert.com",
        anchored_at=now,
        proof_payload={"serial": "123"},
        production_grade=True,
    )
    assert ev.manifest_hash == good_hash

    res = ExternalVerifyResult(
        verified=True,
        provider_name="aws_s3_worm",
        provider_type="immutable_storage",
        production_grade=True,
        immutable_storage_verified=True,
        trusted_timestamp_verified=False,
    )
    assert res.verified is True
    assert res.immutable_storage_verified is True
    assert res.trusted_timestamp_verified is False

    with pytest.raises(ValueError):
        ProviderCapabilities(provider_name="   ", provider_type="trusted_timestamp")

    with pytest.raises(ValueError):
        ProviderCapabilities(provider_name="x", provider_type="blockchain")  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        AnchorEvidence(provider_name="tsa", provider_type="trusted_timestamp", manifest_hash="short")

    with pytest.raises(ValueError):
        AnchorEvidence(provider_name="tsa", provider_type="trusted_timestamp", manifest_hash="z" * 64)

    with pytest.raises(ValueError):
        ExternalVerifyResult(
            verified=False,
            provider_name="tsa",
            provider_type="trusted_timestamp",
            trusted_timestamp_verified=True,
        )

    with pytest.raises(ValueError):
        SafeNetworkPolicy(follow_redirects=True)

    with pytest.raises(ValueError):
        SafeNetworkPolicy(connect_timeout_seconds=0)

    with pytest.raises(ValueError):
        SafeNetworkPolicy(max_response_bytes=0)


def test_external_anchor_provider_protocol_compatibility():
    class _StubProvider:
        def __init__(self, ptype: str):
            self.provider_name = f"stub_{ptype}"
            self.provider_type = ptype

        def is_configured(self) -> bool:
            return True

        def capability_check(self) -> ProviderCapabilities:
            return ProviderCapabilities(
                provider_name=self.provider_name,
                provider_type=self.provider_type,  # type: ignore[arg-type]
                supports_trusted_timestamp=(self.provider_type == "trusted_timestamp"),
                supports_immutable_storage=(self.provider_type == "immutable_storage"),
                supports_transparency_log=(self.provider_type == "transparency_log"),
                production_grade=False,
            )

        def anchor(
            self,
            *,
            scope_type: str,
            scope_id: str,
            checkpoint_seq: int,
            event_count: int,
            head_hash: str,
            manifest_hash: str,
            manifest: dict,
            prior_proof=None,
        ) -> AnchorEvidence:
            return AnchorEvidence(
                provider_name=self.provider_name,
                provider_type=self.provider_type,  # type: ignore[arg-type]
                manifest_hash=manifest_hash,
                production_grade=False,
            )

        def verify(
            self,
            *,
            scope_type: str,
            scope_id: str,
            manifest_hash: str,
            anchor_uri,
            anchor_proof,
        ) -> ExternalVerifyResult:
            return ExternalVerifyResult(
                verified=True,
                provider_name=self.provider_name,
                provider_type=self.provider_type,  # type: ignore[arg-type]
                trusted_timestamp_verified=(self.provider_type == "trusted_timestamp"),
                immutable_storage_verified=(self.provider_type == "immutable_storage"),
            )

    mhash = "a" * 64
    for ptype in ("trusted_timestamp", "immutable_storage", "transparency_log"):
        p = _StubProvider(ptype)
        assert isinstance(p, ExternalAnchorProvider)
        assert p.is_configured() is True
        caps = p.capability_check()
        assert caps.provider_type == ptype
        ev = p.anchor(
            scope_type="organization",
            scope_id="ORG-TEST01",
            checkpoint_seq=1,
            event_count=2,
            head_hash="b" * 64,
            manifest_hash=mhash,
            manifest={"manifest_version": 1},
        )
        assert ev.manifest_hash == mhash
        vr = p.verify(
            scope_type="organization",
            scope_id="ORG-TEST01",
            manifest_hash=mhash,
            anchor_uri=None,
            anchor_proof=None,
        )
        assert vr.verified is True


def test_ssrf_url_validation_accepts_public_https_and_rejects_unsafe_targets():
    public_dns = lambda host, port: ["93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"]

    ok = validate_external_provider_url(
        "https://tsa.example.org/tsr",
        environment="production",
        resolver=public_dns,
    )
    assert ok == "https://tsa.example.org/tsr"

    # Reject caller-supplied endpoint override
    reject_caller_supplied_endpoint(None)
    reject_caller_supplied_endpoint("   ")
    with pytest.raises(ProviderSecurityError):
        reject_caller_supplied_endpoint("https://attacker.example.com/tsa")

    # Reject invalid/insecure schemes, empty, whitespace, and embedded credentials
    for bad_url in (
        "",
        "   ",
        "http://tsa.example.org/tsr",
        "ftp://tsa.example.org/tsr",
        "file:///etc/passwd",
        "https://tsa.example.org/a b",
        "https://user:secret@tsa.example.org/tsr",
        "https:///no-host",
    ):
        with pytest.raises(ProviderSecurityError):
            validate_external_provider_url(bad_url, environment="production", resolver=public_dns)

    # Reject loopback and private IPs directly & via DNS resolution
    for unsafe_url in (
        "https://localhost/tsr",
        "https://sub.localhost/tsr",
        "https://metadata.internal/latest",
        "https://127.0.0.1/tsr",
        "https://[::1]/tsr",
        "https://[::ffff:127.0.0.1]/tsr",
        "https://10.0.0.15/tsr",
        "https://172.16.5.4/tsr",
        "https://192.168.1.25/tsr",
        "https://[fc00::1]/tsr",
        "https://169.254.169.254/latest/meta-data/",
        "https://[fe80::1]/tsr",
        "https://224.0.0.1/tsr",
        "https://[ff02::1]/tsr",
        "https://0.0.0.0/tsr",
        "https://[::]/tsr",
        "https://240.0.0.1/tsr",
    ):
        with pytest.raises(ProviderSecurityError):
            validate_external_provider_url(unsafe_url, environment="production", resolver=public_dns)

    # Reject DNS resolving to private / link-local / mixed IP lists / empty
    for bad_dns in (
        lambda h, p: ["127.0.0.1"],
        lambda h, p: ["169.254.169.254"],
        lambda h, p: ["93.184.216.34", "10.1.2.3"],
        lambda h, p: [],
    ):
        with pytest.raises(ProviderSecurityError):
            validate_external_provider_url("https://tsa.example.org/tsr", environment="production", resolver=bad_dns)

    def _dns_err(h, p):
        raise OSError("lookup failed")

    with pytest.raises(ProviderSecurityError):
        validate_external_provider_url("https://tsa.example.org/tsr", environment="production", resolver=_dns_err)

    assert is_disallowed_ip("93.184.216.34") is None
    assert is_disallowed_ip("169.254.169.254") is not None


def test_config_phase2_validation_and_phase1_backward_compatibility(tmp_path):
    # Default ANCHOR_MODE stays disabled & existing staging works with no TSA/WORM credentials
    default_cfg = Settings()
    assert default_cfg.ANCHOR_MODE == "disabled"
    assert default_cfg.ANCHOR_TSA_ENABLED is False
    assert default_cfg.ANCHOR_WORM_ENABLED is False
    assert default_cfg.ANCHOR_S3_PROVIDER_MODE == "disabled"
    default_cfg.validate_production_settings()

    staging_phase1_cfg = Settings(
        ENVIRONMENT="staging",
        JWT_SECRET_KEY="J" * 40,
        CHECKPOINT_REQUIRE_SEPARATE_KEY=True,
        CHECKPOINT_SIGNING_KEY="C" * 40,
        CHECKPOINT_SIGNING_KEY_ID="trustchain-checkpoint-v1",
    )
    staging_phase1_cfg.validate_production_settings()

    # Production blocks test-only MinIO mode unconditionally
    with pytest.raises(ValueError, match="minio_locked_test"):
        Settings(
            ENVIRONMENT="production",
            JWT_SECRET_KEY="J" * 40,
            DATABASE_URL="postgresql://user:pass@db:5432/trustchain_prod",
            COOKIE_SECURE=True,
            ANCHOR_S3_PROVIDER_MODE="minio_locked_test",
        ).validate_production_settings()

    # Invalid enum/bounds rejected
    with pytest.raises(ValueError, match="ANCHOR_TSA_REVOCATION_MODE"):
        Settings(ANCHOR_TSA_REVOCATION_MODE="ignore_all").validate_production_settings()

    with pytest.raises(ValueError, match="ANCHOR_S3_PROVIDER_MODE"):
        Settings(ANCHOR_S3_PROVIDER_MODE="s3_magic").validate_production_settings()

    with pytest.raises(ValueError, match="ANCHOR_TSA_TIMEOUT_SECONDS"):
        Settings(ANCHOR_TSA_TIMEOUT_SECONDS=0).validate_production_settings()

    with pytest.raises(ValueError, match="ANCHOR_S3_RETENTION_DAYS"):
        Settings(ANCHOR_S3_RETENTION_DAYS=0).validate_production_settings()

    with pytest.raises(ValueError, match="ANCHOR_MAX_ATTEMPTS"):
        Settings(ANCHOR_MAX_ATTEMPTS=0).validate_production_settings()

    # Credential isolation: S3 credentials must never reuse JWT_SECRET_KEY or CHECKPOINT_SIGNING_KEY
    with pytest.raises(ValueError, match="ANCHOR_S3_SECRET_KEY"):
        Settings(
            JWT_SECRET_KEY="J" * 40,
            ANCHOR_S3_SECRET_KEY="J" * 40,
        ).validate_production_settings()

    with pytest.raises(ValueError, match="ANCHOR_S3_ACCESS_KEY"):
        Settings(
            JWT_SECRET_KEY="J" * 40,
            CHECKPOINT_SIGNING_KEY="C" * 40,
            ANCHOR_S3_ACCESS_KEY="C" * 40,
        ).validate_production_settings()

    # Enabled modes require matching provider config & HTTPS/CA in production
    with pytest.raises(ValueError, match="ANCHOR_TSA_ENABLED"):
        Settings(ANCHOR_MODE="rfc3161_only", ANCHOR_TSA_ENABLED=False).validate_production_settings()

    with pytest.raises(ValueError, match="ANCHOR_WORM_ENABLED"):
        Settings(ANCHOR_MODE="worm_only", ANCHOR_WORM_ENABLED=False).validate_production_settings()

    with pytest.raises(ValueError, match="HTTPS"):
        Settings(
            ENVIRONMENT="production",
            JWT_SECRET_KEY="J" * 40,
            DATABASE_URL="postgresql://user:pass@db:5432/trustchain_prod",
            COOKIE_SECURE=True,
            ANCHOR_MODE="rfc3161_only",
            ANCHOR_TSA_ENABLED=True,
            ANCHOR_TSA_URL="http://tsa.example.org/tsr",
            ANCHOR_TSA_CA_BUNDLE_PATH="/etc/ssl/tsa.pem",
        ).validate_production_settings()

    # Valid production hybrid configuration passes when TSA CA bundle is a valid X.509 CA certificate
    from datetime import timedelta
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TrustChain Foundation Test CA")])
    now = datetime.now(timezone.utc)
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )
    ca_bundle = tmp_path / "tsa_ca.pem"
    ca_bundle.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    prod_hybrid_cfg = Settings(
        ENVIRONMENT="production",
        JWT_SECRET_KEY="J" * 40,
        CHECKPOINT_REQUIRE_SEPARATE_KEY=True,
        CHECKPOINT_SIGNING_KEY="C" * 40,
        CHECKPOINT_SIGNING_KEY_ID="trustchain-checkpoint-v1",
        DATABASE_URL="postgresql://user:pass@db:5432/trustchain_prod",
        COOKIE_SECURE=True,
        ANCHOR_MODE="hybrid",
        ANCHOR_TSA_ENABLED=True,
        ANCHOR_TSA_URL="https://tsa.example.org/tsr",
        ANCHOR_TSA_CA_BUNDLE_PATH=str(ca_bundle),
        ANCHOR_WORM_ENABLED=True,
        ANCHOR_S3_PROVIDER_MODE="aws_s3_worm",
        ANCHOR_S3_BUCKET="trustchain-prod-checkpoints-worm",
        ANCHOR_S3_ACCESS_KEY="AKIAEXAMPLEANCHORKEY",
        ANCHOR_S3_SECRET_KEY="S" * 40,
    )
    prod_hybrid_cfg.validate_production_settings()

    # Batch A M3: invalid CA bundle, trust_store_only in prod, missing WORM creds, doc S3 reuse, short lease
    with pytest.raises(ValueError, match="missing or unreadable"):
        Settings(
            ENVIRONMENT="production",
            JWT_SECRET_KEY="J" * 40,
            DATABASE_URL="postgresql://user:pass@db:5432/trustchain_prod",
            COOKIE_SECURE=True,
            ANCHOR_MODE="rfc3161_only",
            ANCHOR_TSA_ENABLED=True,
            ANCHOR_TSA_URL="https://tsa.example.org/tsr",
            ANCHOR_TSA_CA_BUNDLE_PATH=str(tmp_path / "nonexistent.pem"),
        ).validate_production_settings()

    with pytest.raises(ValueError, match="trust_store_only"):
        Settings(
            ENVIRONMENT="production",
            JWT_SECRET_KEY="J" * 40,
            DATABASE_URL="postgresql://user:pass@db:5432/trustchain_prod",
            COOKIE_SECURE=True,
            ANCHOR_MODE="rfc3161_only",
            ANCHOR_TSA_ENABLED=True,
            ANCHOR_TSA_URL="https://tsa.example.org/tsr",
            ANCHOR_TSA_CA_BUNDLE_PATH=str(ca_bundle),
            ANCHOR_TSA_REVOCATION_MODE="trust_store_only",
        ).validate_production_settings()

    with pytest.raises(ValueError, match="ANCHOR_S3_ACCESS_KEY"):
        Settings(
            ENVIRONMENT="production",
            JWT_SECRET_KEY="J" * 40,
            DATABASE_URL="postgresql://user:pass@db:5432/trustchain_prod",
            COOKIE_SECURE=True,
            ANCHOR_MODE="worm_only",
            ANCHOR_WORM_ENABLED=True,
            ANCHOR_S3_PROVIDER_MODE="aws_s3_worm",
            ANCHOR_S3_BUCKET="trustchain-prod-checkpoints-worm",
        ).validate_production_settings()

    with pytest.raises(ValueError, match="document storage"):
        Settings(
            JWT_SECRET_KEY="J" * 40,
            S3_ACCESS_KEY="SHAREDDOCACCESSKEY",
            S3_SECRET_KEY="SHAREDDOCSECRETKEY",
            ANCHOR_S3_ACCESS_KEY="SHAREDDOCACCESSKEY",
            ANCHOR_S3_SECRET_KEY="DISTINCTWORMSECRET",
        ).validate_production_settings()

    with pytest.raises(ValueError, match="CHECKPOINT_CLAIM_LEASE_SECONDS"):
        Settings(
            ANCHOR_MODE="hybrid",
            ANCHOR_TSA_ENABLED=True,
            ANCHOR_TSA_URL="https://tsa.example.org/tsr",
            ANCHOR_WORM_ENABLED=True,
            ANCHOR_S3_PROVIDER_MODE="minio_locked_test",
            ANCHOR_S3_BUCKET="test-bucket",
            CHECKPOINT_CLAIM_LEASE_SECONDS=15,
        ).validate_production_settings()


def test_phase1_manifest_and_hmac_behavior_unchanged(monkeypatch):
    # Legacy JWT secret length check remains intact
    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(ENVIRONMENT="production", JWT_SECRET_KEY="short").validate_production_settings()

    # Absent CHECKPOINT_SIGNING_KEY continues to resolve explicitly to jwt-hmac-fallback
    monkeypatch.setattr(settings, "CHECKPOINT_SIGNING_KEY", None)
    key_id, sec = resolve_active_signing_key()
    assert key_id == JWT_FALLBACK_KEY_ID
    assert sec == settings.JWT_SECRET_KEY

    # Legacy pre-manifest checkpoint signature continues to verify cleanly
    head = "c" * 64
    leg_sig = compute_legacy_checkpoint_signature("AUD-1", "audit", 2, head, settings.JWT_SECRET_KEY)
    leg_cp = SimpleNamespace(
        scope_type="audit",
        scope_id="AUD-1",
        event_count=2,
        head_hash=head,
        signature=leg_sig,
        manifest_hash=None,
        signing_key_id=LEGACY_JWT_KEY_ID,
    )
    assert verify_checkpoint_hmac(leg_cp) is True

    # v1 canonical manifest + dedicated key signature verifies cleanly
    monkeypatch.setattr(settings, "CHECKPOINT_SIGNING_KEY", "K" * 40)
    monkeypatch.setattr(settings, "CHECKPOINT_SIGNING_KEY_ID", "trustchain-checkpoint-v1")
    v1_key_id, v1_sec = resolve_active_signing_key()
    assert v1_key_id == "trustchain-checkpoint-v1"

    now = datetime.now(timezone.utc)
    manifest, _, mhash = build_canonical_manifest(
        "organization", "ORG-1", 1, "0" * 64, 3, head, now
    )
    v1_sig = compute_v1_checkpoint_signature(v1_key_id, mhash, v1_sec)
    v1_cp = SimpleNamespace(
        scope_type="organization",
        scope_id="ORG-1",
        checkpoint_seq=1,
        prev_checkpoint_hash="0" * 64,
        event_count=3,
        head_hash=head,
        created_at=now,
        manifest_hash=mhash,
        signing_key_id=v1_key_id,
        signature=v1_sig,
        anchor_proof={"manifest": manifest},
    )
    assert verify_checkpoint_hmac(v1_cp) is True

