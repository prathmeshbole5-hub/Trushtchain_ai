import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import threading
import uuid
from typing import Any, Optional

from cryptography.hazmat.primitives import serialization
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.database.session import Base, get_db
from app.main import app
from app.models.security import BackgroundTaskRecord, IntegrityCheckpoint, Organization, OrganizationMembership, User
from app.services.anchoring import (
    AWSS3WormProvider,
    AnchorCoordinator,
    ProviderSecurityError,
    ProviderTransientError,
    RFC3161TSAProvider,
)
from app.services.integrity_service import integrity_service
from app.services.organization_event_service import organization_event_service
from app.services.task_queue_service import REDIS_QUEUE_KEY, task_queue_service
from app.worker import process_worker_cycle
from tests.test_tsa_provider_phase2 import (
    OID_TSA_POLICY_DEFAULT,
    OID_TSA_URL,
    _PUBLIC_DNS as _TSA_DNS,
    _build_crl_der,
    _generate_ca_and_tsa,
    _make_mock_client_factory,
    _sign_tsp_response,
)
from tests.test_worm_storage_phase2 import (
    _InMemoryS3WormMock,
    _PUBLIC_DNS as _S3_DNS,
    _TEST_AK,
    _TEST_BUCKET,
    _TEST_SK,
)


@pytest.fixture(autouse=True)
def _reset_task_queue_flag():
    task_queue_service.startup()
    yield


def _make_isolated_sqlite_factory(tmp_path: Path):
    db_file = tmp_path / f"phase2_coord_{uuid.uuid4().hex[:8]}.db"
    eng = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=eng)
    return eng, sessionmaker(autocommit=False, autoflush=False, bind=eng)


def _seed_org_and_checkpoint(
    Session, *, org_id: Optional[str] = None, event_count: int = 2
) -> tuple[str, str]:
    oid = org_id or f"ORG-CRD-{uuid.uuid4().hex[:8].upper()}"
    db = Session()
    try:
        db.add(Organization(id=oid, name=f"Coord Org {oid}", slug=oid.lower()))
        db.commit()
        for idx in range(event_count):
            organization_event_service.record_event(
                db, oid, "policy_updated", f"Event #{idx + 1}"
            )
        cp = integrity_service.create_checkpoint(db, oid, scope_type="organization")
        assert cp is not None
        return oid, cp.id
    finally:
        db.close()


def _make_real_mock_tsa(*, fail_next: Optional[Exception] = None):
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa()
    crl_der = _build_crl_der(ca_key, ca_cert)
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    state = {"anchor_calls": 0, "fail_next": fail_next}

    def _tsa_http(req: httpx.Request) -> httpx.Response:
        if state["fail_next"] is not None:
            exc = state["fail_next"]
            state["fail_next"] = None
            raise exc
        return httpx.Response(
            200,
            content=_sign_tsp_response(req.content, tsa_key, tsa_cert, ca_cert),
            headers={"Content-Type": "application/timestamp-reply"},
        )

    tsa = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        policy_oid=OID_TSA_POLICY_DEFAULT,
        revocation_mode="snapshot_or_crl",
        environment="production",
        is_test_ca=True,
        dns_resolver=_TSA_DNS,
        http_client_factory=_make_mock_client_factory(_tsa_http, crl_der=crl_der),
    )

    orig_anchor = tsa.anchor

    def _counting_anchor(**kwargs):
        state["anchor_calls"] += 1
        return orig_anchor(**kwargs)

    tsa.anchor = _counting_anchor  # type: ignore[method-assign]
    return tsa, state


def _make_real_mock_worm(mock_s3: Optional[_InMemoryS3WormMock] = None):
    s3 = mock_s3 or _InMemoryS3WormMock()
    worm = AWSS3WormProvider(
        bucket=_TEST_BUCKET,
        region="us-east-1",
        access_key=_TEST_AK,
        secret_key=_TEST_SK,
        retention_days=365,
        environment="production",
        dns_resolver=_S3_DNS,
        s3_client=s3,
    )
    return worm, s3


class _FakeRedisList:
    def __init__(self) -> None:
        self.lists: dict[str, list[str]] = {}

    def rpush(self, key: str, value: str) -> int:
        bucket = self.lists.setdefault(key, [])
        bucket.append(value)
        return len(bucket)

    def lpop(self, key: str) -> Optional[str]:
        bucket = self.lists.get(key) or []
        if not bucket:
            return None
        return bucket.pop(0)

    def llen(self, key: str) -> int:
        return len(self.lists.get(key) or [])


def test_1_disabled_mode_makes_zero_external_calls(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "ANCHOR_MODE", "disabled")
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        oid, cp_id = _seed_org_and_checkpoint(Session)
        tsa, tsa_state = _make_real_mock_tsa()
        worm, s3 = _make_real_mock_worm()

        coord = AnchorCoordinator(anchor_mode="disabled", tsa_provider=tsa, worm_provider=worm)
        db = Session()
        try:
            res = coord.anchor_checkpoint(db, cp_id)
            assert res.anchor_mode == "disabled"
            assert res.anchor_status == "local_only"
            assert res.externally_anchored is False
            assert tsa_state["anchor_calls"] == 0
            assert len(s3.put_calls) == 0

            chain = integrity_service.verify_organization_chain(db, oid)
            assert chain["local_checkpoint_valid"] is True
            assert chain["externally_anchored"] is False
            assert chain["checkpoint_anchored"] is False
        finally:
            db.close()
    finally:
        eng.dispose()


def test_2_all_enabled_modes_anchor_and_verify_honestly(tmp_path: Path, monkeypatch):
    # A. rfc3161_only
    monkeypatch.setattr(settings, "ANCHOR_MODE", "rfc3161_only")
    eng1, Session1 = _make_isolated_sqlite_factory(tmp_path)
    try:
        oid, cp_id = _seed_org_and_checkpoint(Session1)
        tsa, _ = _make_real_mock_tsa()
        coord = AnchorCoordinator(anchor_mode="rfc3161_only", tsa_provider=tsa, use_settings_fallback=False)
        res = coord.anchor_checkpoint_with_factory(Session1, cp_id)
        assert res.anchor_status == "anchored"
        assert res.externally_anchored is True
        assert res.trusted_timestamp_verified is True
        assert res.immutable_storage_verified is False

        db = Session1()
        try:
            cp = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_id).one()
            ext_ok, ts_ok, worm_ok = coord.verify_checkpoint_proof(cp)
            assert (ext_ok, ts_ok, worm_ok) == (True, True, False)
        finally:
            db.close()
    finally:
        eng1.dispose()

    # B. worm_only
    monkeypatch.setattr(settings, "ANCHOR_MODE", "worm_only")
    eng2, Session2 = _make_isolated_sqlite_factory(tmp_path)
    try:
        oid, cp_id = _seed_org_and_checkpoint(Session2)
        worm, s3 = _make_real_mock_worm()
        coord = AnchorCoordinator(anchor_mode="worm_only", worm_provider=worm, use_settings_fallback=False)
        res = coord.anchor_checkpoint_with_factory(Session2, cp_id)
        assert res.anchor_status == "anchored"
        assert res.externally_anchored is True
        assert res.trusted_timestamp_verified is False
        assert res.immutable_storage_verified is True
        assert len(s3.objects) == 1

        db = Session2()
        try:
            cp = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_id).one()
            assert coord.verify_checkpoint_proof(cp) == (True, False, True)
        finally:
            db.close()
    finally:
        eng2.dispose()

    # C. hybrid (both TSA & WORM embedded and verified)
    monkeypatch.setattr(settings, "ANCHOR_MODE", "hybrid")
    eng3, Session3 = _make_isolated_sqlite_factory(tmp_path)
    try:
        oid, cp_id = _seed_org_and_checkpoint(Session3)
        tsa, _ = _make_real_mock_tsa()
        worm, s3 = _make_real_mock_worm()
        coord = AnchorCoordinator(anchor_mode="hybrid", tsa_provider=tsa, worm_provider=worm, use_settings_fallback=False)
        res = coord.anchor_checkpoint_with_factory(Session3, cp_id)
        assert res.anchor_status == "anchored"
        assert res.anchor_provider == "hybrid"
        assert res.externally_anchored is True
        assert res.trusted_timestamp_verified is True
        assert res.immutable_storage_verified is True

        stored_env = json.loads(next(iter(s3.objects.values()))["body"].decode("utf-8"))
        assert "rfc3161" in stored_env and "tsp_token_b64" in stored_env["rfc3161"]

        db = Session3()
        try:
            cp = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_id).one()
            assert coord.verify_checkpoint_proof(cp) == (True, True, True)
        finally:
            db.close()
    finally:
        eng3.dispose()


def test_3_configuration_failure_no_silent_downgrade(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "ANCHOR_MODE", "hybrid")
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        _, cp_id = _seed_org_and_checkpoint(Session)
        tsa, tsa_state = _make_real_mock_tsa()
        # Hybrid missing WORM must fail configuration without silently downgrading to rfc3161_only
        coord = AnchorCoordinator(anchor_mode="hybrid", tsa_provider=tsa, worm_provider=None, use_settings_fallback=False)
        res = coord.anchor_checkpoint_with_factory(Session, cp_id)
        assert res.anchor_status == "retry_exhausted"
        assert res.externally_anchored is False
        assert res.last_error and res.last_error.startswith("configuration_error:")
        assert tsa_state["anchor_calls"] == 0
    finally:
        eng.dispose()


def test_4_tsa_failure_and_worm_failure_handled_honestly(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "ANCHOR_MODE", "hybrid")
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        _, cp_id = _seed_org_and_checkpoint(Session)
        tsa_bad, _ = _make_real_mock_tsa(fail_next=httpx.ReadTimeout("tsa down"))
        worm, s3 = _make_real_mock_worm()
        coord = AnchorCoordinator(anchor_mode="hybrid", tsa_provider=tsa_bad, worm_provider=worm, use_settings_fallback=False)
        res = coord.anchor_checkpoint_with_factory(Session, cp_id)
        assert res.anchor_status == "failed"
        assert res.retryable is True
        assert res.externally_anchored is False
        assert res.last_error and res.last_error.startswith("transient_error:")
        assert len(s3.put_calls) == 0
    finally:
        eng.dispose()


def test_5_hybrid_partial_failure_preserves_tsa_and_reuses_on_retry(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "ANCHOR_MODE", "hybrid")
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        _, cp_id = _seed_org_and_checkpoint(Session)
        tsa, tsa_state = _make_real_mock_tsa()
        from botocore.exceptions import ClientError

        mock_s3 = _InMemoryS3WormMock(
            next_error=(
                "put_object",
                ClientError(
                    {"Error": {"Code": "SlowDown", "Message": "busy"}, "ResponseMetadata": {"HTTPStatusCode": 503}},
                    "PutObject",
                ),
            )
        )
        worm, _ = _make_real_mock_worm(mock_s3)
        coord = AnchorCoordinator(anchor_mode="hybrid", tsa_provider=tsa, worm_provider=worm, use_settings_fallback=False)

        # Attempt 1: TSA succeeds, WORM fails transiently -> TSA preserved, hybrid NOT anchored
        r1 = coord.anchor_checkpoint_with_factory(Session, cp_id)
        assert r1.anchor_status == "failed"
        assert r1.retryable is True
        assert r1.trusted_timestamp_verified is True
        assert r1.immutable_storage_verified is False
        assert r1.externally_anchored is False
        assert tsa_state["anchor_calls"] == 1

        db = Session()
        try:
            cp = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_id).one()
            assert isinstance(cp.anchor_proof, dict) and "rfc3161" in cp.anchor_proof
            assert coord.verify_checkpoint_proof(cp) == (False, True, False)

            # Verify backoff blocks immediate direct retry before next_retry_at
            early = coord.anchor_checkpoint_with_factory(Session, cp_id)
            assert early.anchor_status == "backoff_pending"
            assert early.attempt_count == 1

            # Even if DB anchor_status is maliciously forced to 'anchored' with missing WORM, verify rejects it!
            cp.anchor_status = "anchored"
            db.commit()
            assert coord.verify_checkpoint_proof(cp) == (False, True, False)
            cp.anchor_status = "failed"
            cp.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
        finally:
            db.close()

        # Attempt 2: Retry MUST reuse persisted TSA proof (no 2nd tsa.anchor call!) and succeed on WORM
        r2 = coord.anchor_checkpoint_with_factory(Session, cp_id)
        assert r2.anchor_status == "anchored"
        assert r2.externally_anchored is True
        assert r2.trusted_timestamp_verified is True
        assert r2.immutable_storage_verified is True
        assert tsa_state["anchor_calls"] == 1
    finally:
        eng.dispose()


def test_6_worm_succeeds_db_finalization_fails_recovers_existing_object_without_overwrite(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "ANCHOR_MODE", "worm_only")
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        _, cp_id = _seed_org_and_checkpoint(Session)
        worm, s3 = _make_real_mock_worm()
        coord = AnchorCoordinator(anchor_mode="worm_only", worm_provider=worm, use_settings_fallback=False, lease_seconds=1)

        orig_finalize = integrity_service.finalize_checkpoint_anchoring

        def _failing_finalize_once(*args, **kwargs):
            raise RuntimeError("Simulated DB crash after S3 upload")

        monkeypatch.setattr(integrity_service, "finalize_checkpoint_anchoring", _failing_finalize_once)
        with pytest.raises(RuntimeError, match="Simulated DB crash"):
            coord.anchor_checkpoint_with_factory(Session, cp_id)
        monkeypatch.setattr(integrity_service, "finalize_checkpoint_anchoring", orig_finalize)

        assert len(s3.objects) == 1
        key = next(iter(s3.objects.keys()))
        orig_ver = s3.objects[key]["version_id"]

        # Force lease expiration and recover cleanly
        db = Session()
        try:
            cp = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_id).one()
            assert cp.anchor_status == "anchoring"
            cp.claim_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
            db.commit()
        finally:
            db.close()

        recovered = coord.anchor_checkpoint_with_factory(Session, cp_id)
        assert recovered.anchor_status == "anchored"
        assert recovered.externally_anchored is True
        assert recovered.immutable_storage_verified is True
        # Existing S3 object was never overwritten
        assert s3.objects[key]["version_id"] == orig_ver
    finally:
        eng.dispose()


def test_7_concurrent_claims_expired_lease_and_stale_token_rejection(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "ANCHOR_MODE", "worm_only")
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        _, cp_id = _seed_org_and_checkpoint(Session)
        worm, s3 = _make_real_mock_worm()
        coord = AnchorCoordinator(anchor_mode="worm_only", worm_provider=worm, use_settings_fallback=False)

        # Barrier across 6 workers racing to anchor -> only 1 claims and uploads!
        workers = 6
        barrier = threading.Barrier(workers, timeout=10)

        def _race():
            barrier.wait()
            return coord.anchor_checkpoint_with_factory(Session, cp_id)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = [f.result() for f in [pool.submit(_race) for _ in range(workers)]]

        anchored_cnt = sum(1 for r in results if r.anchor_status == "anchored")
        assert anchored_cnt >= 1
        assert len(s3.put_calls) == 1

        # Stale claim token finalization rejection after lease expiry
        _, cp2_id = _seed_org_and_checkpoint(Session)
        db = Session()
        try:
            stale_tok = integrity_service.claim_checkpoint_for_anchoring(db, cp2_id, lease_seconds=10)
            assert stale_tok is not None
            cp2 = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp2_id).one()
            cp2.claim_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
            db.commit()

            newer_tok = integrity_service.claim_checkpoint_for_anchoring(db, cp2_id, lease_seconds=30)
            assert newer_tok is not None and newer_tok != stale_tok

            assert (
                integrity_service.finalize_checkpoint_anchoring(
                    db, cp2_id, stale_tok, anchor_status="failed", anchor_provider="worm_only", last_error="stale"
                )
                is False
            )
            assert (
                integrity_service.finalize_checkpoint_anchoring(
                    db, cp2_id, newer_tok, anchor_status="anchored", anchor_provider="worm_only"
                )
                is True
            )
        finally:
            db.close()
    finally:
        eng.dispose()


def test_8_retry_exhaustion_and_tampered_local_checkpoint_rejection(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "ANCHOR_MODE", "tsa_only" if False else "worm_only")
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        _, cp_id = _seed_org_and_checkpoint(Session)
        from botocore.exceptions import ClientError

        mock_s3 = _InMemoryS3WormMock()
        worm, _ = _make_real_mock_worm(mock_s3)
        coord = AnchorCoordinator(
            anchor_mode="worm_only",
            worm_provider=worm,
            max_attempts=2,
            retry_backoff_seconds=0,
            use_settings_fallback=False,
        )

        for _ in range(2):
            mock_s3.next_error = (
                "put_object",
                ClientError({"Error": {"Code": "SlowDown"}, "ResponseMetadata": {"HTTPStatusCode": 503}}, "PutObject"),
            )
            res = coord.anchor_checkpoint_with_factory(Session, cp_id)
            assert res.externally_anchored is False

        # 3rd call hits retry exhaustion -> zero S3 calls
        puts_before = len(mock_s3.put_calls)
        r3 = coord.anchor_checkpoint_with_factory(Session, cp_id)
        assert r3.anchor_status == "retry_exhausted"
        assert r3.retryable is False
        assert len(mock_s3.put_calls) == puts_before

        # Tampered local HMAC / manifest rejected before external calls
        _, cp_tampered_id = _seed_org_and_checkpoint(Session)
        db = Session()
        try:
            cp_bad = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_tampered_id).one()
            cp_bad.signature = "0" * 64
            db.commit()
        finally:
            db.close()

        from app.services.anchoring import ProviderVerificationError

        with pytest.raises(ProviderVerificationError, match="HMAC|manifest"):
            coord.anchor_checkpoint_with_factory(Session, cp_tampered_id)

        # Invalid tenant ownership rejected
        with pytest.raises(ProviderSecurityError, match="Cross-organization"):
            coord.anchor_checkpoint_with_factory(Session, cp_id, expected_organization_id="ORG-WRONG")
    finally:
        eng.dispose()


def test_9_worker_external_anchor_duplicate_delivery_unknown_task_and_retry_sweep(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "ANCHOR_MODE", "hybrid")
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        oid, cp_id = _seed_org_and_checkpoint(Session)
        tsa, tsa_state = _make_real_mock_tsa()
        worm, s3 = _make_real_mock_worm()
        coord = AnchorCoordinator(anchor_mode="hybrid", tsa_provider=tsa, worm_provider=worm, use_settings_fallback=False)

        fake_redis = _FakeRedisList()
        unknown_redis_payload = json.dumps(
            {
                "task_id": "TSK-UNKNOWN1",
                "organization_id": oid,
                "resource_id": "RES-FUTURE",
                "task_type": "future_unknown_task",
            }
        )
        fake_redis.rpush(REDIS_QUEUE_KEY, unknown_redis_payload)

        # Seed unknown DB task + valid external_checkpoint_anchor DB task
        db = Session()
        try:
            unknown_db_task = BackgroundTaskRecord(
                id="TSK-UNK-DB",
                organization_id=oid,
                resource_id="RES-UNK-DB",
                task_type="future_unknown_db_task",
                status="Queued",
            )
            valid_task = BackgroundTaskRecord(
                id="TSK-ANCHOR1",
                organization_id=oid,
                resource_id=cp_id,
                task_type="external_checkpoint_anchor",
                status="Queued",
                idempotency_key=f"external_checkpoint_anchor:{cp_id}",
            )
            dup_task = BackgroundTaskRecord(
                id="TSK-ANCHOR-DUP",
                organization_id=oid,
                resource_id=cp_id,
                task_type="external_checkpoint_anchor",
                status="Queued",
                idempotency_key=f"external_checkpoint_anchor-dup:{cp_id}",
            )
            db.add_all([unknown_db_task, valid_task, dup_task])
            db.commit()
        finally:
            db.close()

        # Cycle 1: Redis unknown preserved without loss, DB skips unknown and runs valid anchor task
        dispatched1 = asyncio.run(
            process_worker_cycle(
                worker_id="test-worker-1",
                redis_client=fake_redis,
                session_factory=Session,
                coordinator=coord,
            )
        )
        assert dispatched1 is True
        assert fake_redis.llen(REDIS_QUEUE_KEY) == 1
        assert fake_redis.lists[REDIS_QUEUE_KEY][0] == unknown_redis_payload

        # Cycle 2: Duplicate task completes idempotently without duplicate external TSA/WORM calls
        dispatched2 = asyncio.run(
            process_worker_cycle(
                worker_id="test-worker-1",
                redis_client=fake_redis,
                session_factory=Session,
                coordinator=coord,
            )
        )
        assert dispatched2 is True
        assert tsa_state["anchor_calls"] == 1
        assert len(s3.put_calls) == 1

        # Cycle 3: retry sweep skips unknown DB task (preserved intact!) and picks up eligible failed checkpoint
        _, cp_retry_id = _seed_org_and_checkpoint(Session)
        db = Session()
        try:
            cp_r = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_retry_id).one()
            cp_r.anchor_status = "failed"
            cp_r.attempt_count = 1
            db.commit()
        finally:
            db.close()

        dispatched3 = asyncio.run(
            process_worker_cycle(
                worker_id="test-worker-1",
                redis_client=fake_redis,
                session_factory=Session,
                coordinator=coord,
                enable_retry_sweep=True,
            )
        )
        assert dispatched3 is True

        db = Session()
        try:
            assert db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.id == "TSK-UNK-DB").one().status == "Queued"
            assert db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.id == "TSK-ANCHOR1").one().status == "Completed"
            assert db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_id).one().anchor_status == "anchored"
            assert db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_retry_id).one().anchor_status == "anchored"
        finally:
            db.close()
    finally:
        eng.dispose()


def test_10_historical_prefix_and_api_tenant_scoped_contract(tmp_path: Path, monkeypatch):
    eng, Session = _make_isolated_sqlite_factory(tmp_path)

    def _override_get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    uid = uuid.uuid4().hex[:8].upper()
    org_a = f"ORG-APIA-{uid}"
    org_b = f"ORG-APIB-{uid}"
    admin_id = f"USR-AD-{uid}"

    monkeypatch.setattr(settings, "ANCHOR_MODE", "hybrid")
    monkeypatch.setattr(settings, "ANCHOR_TSA_ENABLED", True)
    monkeypatch.setattr(settings, "ANCHOR_TSA_URL", OID_TSA_URL)
    monkeypatch.setattr(settings, "ANCHOR_WORM_ENABLED", True)
    monkeypatch.setattr(settings, "ANCHOR_S3_PROVIDER_MODE", "aws_s3_worm")
    monkeypatch.setattr(settings, "ANCHOR_S3_BUCKET", _TEST_BUCKET)
    monkeypatch.setattr(settings, "REDIS_URL", None)
    app.dependency_overrides[get_db] = _override_get_db

    db = Session()
    try:
        db.add_all(
            [
                Organization(id=org_a, name="Org A", slug=f"orga-{uid.lower()}"),
                Organization(id=org_b, name="Org B", slug=f"orgb-{uid.lower()}"),
                User(
                    id=admin_id,
                    email=f"adm_{uid.lower()}@trustchain.test",
                    full_name="Admin",
                    password_hash=hash_password("StrongPassword123!"),
                    is_active=True,
                    is_super_admin=False,
                ),
                OrganizationMembership(id=str(uuid.uuid4()), user_id=admin_id, organization_id=org_a, role="Organization Admin"),
            ]
        )
        db.commit()
        organization_event_service.record_event(db, org_a, "ev1", "First event")
        organization_event_service.record_event(db, org_a, "ev2", "Second event")
        organization_event_service.record_event(db, org_b, "evb1", "Org B event")
        cp_b = integrity_service.create_checkpoint(db, org_b, scope_type="organization")
        assert cp_b is not None
        cp_b_id = cp_b.id
        admin_tok = create_access_token(admin_id, f"adm_{uid.lower()}@trustchain.test", False)
    finally:
        db.close()

    try:
        tsa, _ = _make_real_mock_tsa()
        worm, _ = _make_real_mock_worm()
        coord = AnchorCoordinator(anchor_mode="hybrid", tsa_provider=tsa, worm_provider=worm, use_settings_fallback=False)

        # Patch IntegrityService._verify_external_anchor to use our mocked hybrid coordinator for API verification checks
        monkeypatch.setattr(integrity_service, "_verify_external_anchor", lambda cp: coord.verify_checkpoint_proof(cp))

        with TestClient(app) as client:
            res = client.post(
                f"/api/integrity/{org_a}/checkpoint",
                headers={"Authorization": f"Bearer {admin_tok}", "X-Organization-Id": org_a},
            )
            assert res.status_code == 200, res.text
            body = res.json()
            cp_a_id = body["checkpoint_id"]
            assert body["anchor_status"] == "pending"
            assert body["anchor_mode"] == "hybrid"
            assert body["externally_anchored"] is False
            assert "anchor_proof" not in body
            assert "tsp_token_b64" not in json.dumps(body)

            # Worker cycle picks up queued external_checkpoint_anchor task
            dispatched = asyncio.run(
                process_worker_cycle(worker_id="api-test-worker", session_factory=Session, coordinator=coord)
            )
            assert dispatched is True

            # Append a 3rd event after anchoring -> historical checkpoint becomes anchored prefix!
            db_ev = Session()
            try:
                organization_event_service.record_event(db_ev, org_a, "ev3", "Third event after anchor")
                chain_res = integrity_service.verify_organization_chain(db_ev, org_a)
                assert chain_res["verified"] is True
                assert chain_res["local_checkpoint_valid"] is False
                assert chain_res["local_prefix_valid"] is True
                assert chain_res["anchored_prefix_valid"] is True
                assert chain_res["anchored_prefix_event_count"] == 2
            finally:
                db_ev.close()

            # Read checkpoint status via API (tenant-scoped, minimal operational info, zero secrets/tokens)
            st_res = client.get(
                f"/api/integrity/checkpoints/{cp_a_id}",
                headers={"Authorization": f"Bearer {admin_tok}", "X-Organization-Id": org_a},
            )
            assert st_res.status_code == 200, st_res.text
            st_body = st_res.json()
            assert st_body["checkpoint_id"] == cp_a_id
            assert st_body["anchor_status"] == "anchored"
            assert st_body["externally_anchored"] is True
            assert st_body["checkpoint_anchored"] is True
            assert st_body["trusted_timestamp_verified"] is True
            assert st_body["immutable_storage_verified"] is True
            assert "anchor_proof" not in st_body
            assert _TEST_SK not in json.dumps(st_body)

            # Cross-org checkpoint access returns 403
            forbidden = client.get(
                f"/api/integrity/checkpoints/{cp_b_id}",
                headers={"Authorization": f"Bearer {admin_tok}", "X-Organization-Id": org_a},
            )
            assert forbidden.status_code == 403
            assert forbidden.json()["detail"] == "Cross-organization access denied."
    finally:
        app.dependency_overrides.clear()
        eng.dispose()
