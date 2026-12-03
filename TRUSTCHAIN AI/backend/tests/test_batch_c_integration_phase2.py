"""
Batch C Integration, Concurrency & Deployment Readiness Tests (Phase 2).

Covers:
  - Isolated PostgreSQL 16 concurrency & lease correctness (row locking, multi-worker
    claims, expired lease recovery, stale token rejection, partial unique active
    lease index, DB-time due filtering, transaction rollback + retry).
  - Concurrent Failed -> Queued atomic re-enqueue, Completed preservation, and
    PostgreSQL unique-key conflict handling.
  - Redis unavailability, timeouts, push failures after DB creation, duplicate
    deliveries, unknown task IDs, foreign message preservation, and worker restart recovery.
  - X.509 CA bundle & archived CA bundle parsing, constraints, validity, and
    production configuration consistency validation.
  - WORM object VersionId presence/format/match enforcement, 412 recovery identity
    and retention guards, and transient vs verification error classification.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import threading
from typing import Any, Optional
import uuid

from botocore.exceptions import ClientError, ConnectTimeoutError
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
import httpx
import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, settings
from app.database.migrations import run_safe_migrations
from app.database.session import Base
from app.models.maturity import AgentWorkerLease
from app.models.security import BackgroundTaskRecord, IntegrityCheckpoint, Organization
from app.services.anchoring import (
    AWSS3WormProvider,
    AnchorCoordinator,
    ProviderConfigurationError,
    ProviderTransientError,
    ProviderVerificationError,
    RFC3161TSAProvider,
    build_canonical_manifest,
)
from app.services.integrity_service import integrity_service
from app.services.organization_event_service import organization_event_service
from app.services.task_queue_service import REDIS_QUEUE_KEY, task_queue_service
from app.worker import process_worker_cycle, run_worker_loop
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


# ---------------------------------------------------------------------------
# Strict PostgreSQL Isolation Harness (trustchain_test_iso temporary schema)
# ---------------------------------------------------------------------------


def _require_isolated_postgres_url() -> str:
    pg_url = os.environ.get("TEST_POSTGRES_URL", "").strip()
    if not pg_url:
        pytest.skip("TEST_POSTGRES_URL is not set; skipping PostgreSQL concurrency tests.")

    parsed = make_url(pg_url)
    backend = parsed.get_backend_name()
    if backend != "postgresql":
        raise RuntimeError(f"TEST_POSTGRES_URL must use postgresql, got '{backend}'.")

    db_name = (parsed.database or "").strip()
    lower_db = db_name.lower()
    if (
        not db_name
        or "staging" in lower_db
        or "prod" in lower_db
        or lower_db in {"trustchain", "postgres", "template0", "template1"}
        or lower_db != "trustchain_test_iso"
    ):
        raise RuntimeError(
            f"Refusing to run Batch C PostgreSQL tests against unapproved DB '{db_name}'."
        )
    return pg_url


@contextmanager
def _isolated_pg_schema():
    pg_url = _require_isolated_postgres_url()
    schema_name = f"batch_c_iso_{uuid.uuid4().hex[:10]}"
    root_eng = create_engine(pg_url, pool_pre_ping=True)
    with root_eng.connect() as conn:
        current_db = conn.execute(text("SELECT current_database()")).scalar_one()
    assert current_db == "trustchain_test_iso"

    with root_eng.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema_name}"))

    eng = create_engine(pg_url, pool_pre_ping=True, pool_size=12, max_overflow=12)

    @event.listens_for(eng, "connect")
    def _set_search_path(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute(f"SET search_path TO {schema_name}")
        cur.close()
        dbapi_conn.commit()

    try:
        Base.metadata.create_all(bind=eng)
        run_safe_migrations(eng)
        Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
        yield eng, Session, schema_name
    finally:
        eng.dispose()
        with root_eng.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {schema_name} CASCADE"))
        root_eng.dispose()


def _make_isolated_sqlite_factory(tmp_path: Path):
    db_file = tmp_path / f"batch_c_iso_{uuid.uuid4().hex[:8]}.db"
    eng = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=eng)
    run_safe_migrations(eng)
    return eng, sessionmaker(autocommit=False, autoflush=False, bind=eng)


def _seed_org_and_checkpoint(
    Session,
    *,
    org_id: Optional[str] = None,
    event_count: int = 2,
) -> tuple[str, str]:
    oid = org_id or f"ORG-BC-{uuid.uuid4().hex[:8].upper()}"
    db = Session()
    try:
        db.add(Organization(id=oid, name=f"BatchC Org {oid}", slug=oid.lower()))
        db.commit()
        for idx in range(event_count):
            organization_event_service.record_event(db, oid, "policy_updated", f"Event #{idx + 1}")
        cp = integrity_service.create_checkpoint(db, oid, scope_type="organization")
        assert cp is not None
        return oid, cp.id
    finally:
        db.close()


def _make_mock_tsa(*, fail_exc: Optional[Exception] = None):
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa()
    crl_der = _build_crl_der(ca_key, ca_cert)
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    state = {"anchor_calls": 0, "fail_exc": fail_exc}

    def _tsa_http(req: httpx.Request) -> httpx.Response:
        if state["fail_exc"] is not None:
            raise state["fail_exc"]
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


def _make_mock_worm(mock_s3: Optional[_InMemoryS3WormMock] = None):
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


# ===========================================================================
# 2. PostgreSQL Concurrency & Lease Correctness (Actual PostgreSQL 16)
# ===========================================================================


@pytest.fixture(autouse=True)
def _reset_task_queue_flag():
    task_queue_service.startup()
    yield


def test_pg_01_multi_worker_same_checkpoint_and_multi_checkpoint_concurrency(monkeypatch):
    with _isolated_pg_schema() as (_, Session, _):
        monkeypatch.setattr(settings, "ANCHOR_MODE", "hybrid")

        # 1. Raw SQL lease claim race across 6 concurrent threads on PostgreSQL -> strictly 1 claim winner
        _, cp_claim_race = _seed_org_and_checkpoint(Session)
        claim_barrier = threading.Barrier(6, timeout=15)

        def _claim_raw():
            s = Session()
            try:
                claim_barrier.wait()
                return integrity_service.claim_checkpoint_for_anchoring(s, cp_claim_race, lease_seconds=45)
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=6) as pool:
            claim_tokens = [f.result() for f in [pool.submit(_claim_raw) for _ in range(6)]]
        winners = [t for t in claim_tokens if t is not None]
        assert len(winners) == 1

        # 2. 6 concurrent coordinator workers race on the same checkpoint -> external providers invoked ONCE
        _, cp_single = _seed_org_and_checkpoint(Session)
        tsa, tsa_state = _make_mock_tsa()
        worm, s3 = _make_mock_worm()
        coord = AnchorCoordinator(anchor_mode="hybrid", tsa_provider=tsa, worm_provider=worm, use_settings_fallback=False)

        barrier = threading.Barrier(6, timeout=15)

        def _race_single():
            barrier.wait()
            return coord.anchor_checkpoint_with_factory(Session, cp_single)

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = [f.result() for f in [pool.submit(_race_single) for _ in range(6)]]

        assert all(r.anchor_status in ("anchored", "already_claimed") for r in results)
        assert any(r.anchor_status == "anchored" and r.externally_anchored for r in results)
        assert tsa_state["anchor_calls"] == 1
        assert len(s3.put_calls) == 1

        db = Session()
        try:
            cp = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_single).one()
            assert cp.anchor_status == "anchored"
            assert cp.attempt_count == 1
            assert cp.claim_token is None
        finally:
            db.close()

        # 4 different checkpoints claimed & anchored concurrently without interference
        multi_ids = [_seed_org_and_checkpoint(Session)[1] for _ in range(4)]
        multi_barrier = threading.Barrier(4, timeout=15)

        def _claim_distinct(target_cp_id: str):
            s = Session()
            try:
                multi_barrier.wait()
                return integrity_service.claim_checkpoint_for_anchoring(s, target_cp_id, lease_seconds=45)
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=4) as pool:
            toks = [f.result() for f in [pool.submit(_claim_distinct, cid) for cid in multi_ids]]
        assert all(tok is not None for tok in toks)
        assert len(set(toks)) == 4


def test_pg_02_expired_lease_recovery_and_stale_token_rejection(monkeypatch):
    with _isolated_pg_schema() as (_, Session, _):
        monkeypatch.setattr(settings, "ANCHOR_MODE", "worm_only")
        _, cp_id = _seed_org_and_checkpoint(Session)

        db = Session()
        try:
            tok1 = integrity_service.claim_checkpoint_for_anchoring(db, cp_id, lease_seconds=30)
            assert tok1 is not None

            # Before expiry relative to PostgreSQL now(), second claim must fail
            tok_blocked = integrity_service.claim_checkpoint_for_anchoring(db, cp_id, lease_seconds=30)
            assert tok_blocked is None

            # Expire lease using PostgreSQL server clock (func.now() - 10 seconds)
            db.execute(
                text(
                    "UPDATE integrity_checkpoints "
                    "SET claim_expires_at = NOW() - INTERVAL '10 seconds' "
                    "WHERE id = :cid"
                ),
                {"cid": cp_id},
            )
            db.commit()

            # Recovery claim succeeds with fresh token and incremented attempt_count
            tok2 = integrity_service.claim_checkpoint_for_anchoring(db, cp_id, lease_seconds=30)
            assert tok2 is not None and tok2 != tok1

            # Stale tok1 cannot finalize either failure or success
            assert (
                integrity_service.finalize_checkpoint_anchoring(
                    db,
                    cp_id,
                    tok1,
                    anchor_status="anchored",
                    anchor_provider="aws_s3_worm",
                    anchor_uri="s3://fake/stale",
                )
                is False
            )
            assert (
                integrity_service.finalize_checkpoint_anchoring(
                    db,
                    cp_id,
                    tok2,
                    anchor_status="anchored",
                    anchor_provider="aws_s3_worm",
                    anchor_uri="s3://fake/winner",
                )
                is True
            )

            cp = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_id).one()
            assert cp.attempt_count == 2
            assert cp.anchor_status == "anchored"
            assert cp.anchor_uri == "s3://fake/winner"
            assert cp.claim_token is None
        finally:
            db.close()


def test_pg_03_active_lease_partial_unique_index_enforcement():
    with _isolated_pg_schema() as (eng, Session, _):
        db1 = Session()
        db2 = Session()
        task_id = f"TSK-PG-{uuid.uuid4().hex[:8]}"
        try:
            with eng.connect() as conn:
                idx_rows = conn.execute(
                    text(
                        "SELECT indexname, indexdef FROM pg_indexes "
                        "WHERE schemaname = current_schema() AND tablename = 'agent_worker_leases'"
                    )
                ).fetchall()
            assert any(r[0] == "uq_agent_worker_leases_active_task" for r in idx_rows)

            now = datetime.now(timezone.utc)
            l1 = AgentWorkerLease(
                id=f"LSE-{uuid.uuid4().hex[:8]}",
                organization_id="ORG-DEFAULT",
                investigation_id="CP-1",
                task_id=task_id,
                worker_id="pg-worker-1",
                status="active",
                lease_expires_at=now + timedelta(seconds=60),
                heartbeat_at=now,
            )
            db1.add(l1)
            db1.commit()

            # Second active lease for same task_id violates partial unique index on PostgreSQL
            l2 = AgentWorkerLease(
                id=f"LSE-{uuid.uuid4().hex[:8]}",
                organization_id="ORG-DEFAULT",
                investigation_id="CP-1",
                task_id=task_id,
                worker_id="pg-worker-2",
                status="active",
                lease_expires_at=now + timedelta(seconds=60),
                heartbeat_at=now,
            )
            db2.add(l2)
            with pytest.raises(IntegrityError):
                db2.commit()
            db2.rollback()

            # Releasing first lease frees active slot so a new lease succeeds cleanly
            l1.status = "released"
            db1.commit()

            l3 = AgentWorkerLease(
                id=f"LSE-{uuid.uuid4().hex[:8]}",
                organization_id="ORG-DEFAULT",
                investigation_id="CP-1",
                task_id=task_id,
                worker_id="pg-worker-3",
                status="active",
                lease_expires_at=now + timedelta(seconds=60),
                heartbeat_at=now,
            )
            db2.add(l3)
            db2.commit()
            assert db2.query(AgentWorkerLease).filter(
                AgentWorkerLease.task_id == task_id,
                AgentWorkerLease.status == "active",
            ).count() == 1
        finally:
            db1.close()
            db2.close()


def test_pg_04_db_time_due_filtering_concurrent_retry_and_rollback(monkeypatch):
    with _isolated_pg_schema() as (_, Session, _):
        monkeypatch.setattr(settings, "ANCHOR_MODE", "worm_only")
        _, cp_future = _seed_org_and_checkpoint(Session)
        _, cp_due = _seed_org_and_checkpoint(Session)
        _, cp_exhausted = _seed_org_and_checkpoint(Session)

        db = Session()
        try:
            # Put cp_future into failed with PostgreSQL NOW() + 10 min, cp_due with NOW() - 5 sec
            db.execute(
                text(
                    "UPDATE integrity_checkpoints "
                    "SET anchor_status='failed', attempt_count=1, next_retry_at = NOW() + INTERVAL '10 minutes' "
                    "WHERE id = :cid"
                ),
                {"cid": cp_future},
            )
            db.execute(
                text(
                    "UPDATE integrity_checkpoints "
                    "SET anchor_status='failed', attempt_count=1, next_retry_at = NOW() - INTERVAL '5 seconds' "
                    "WHERE id = :cid"
                ),
                {"cid": cp_due},
            )
            db.execute(
                text(
                    "UPDATE integrity_checkpoints "
                    "SET anchor_status='retry_exhausted', attempt_count=3, next_retry_at = NULL "
                    "WHERE id = :cid"
                ),
                {"cid": cp_exhausted},
            )
            db.commit()

            # Uncommitted rollback does not pollute checkpoint state
            row_future = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_future).one()
            row_future.anchor_status = "anchored"
            db.flush()
            db.rollback()
            assert db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_future).one().anchor_status == "failed"

            worm, s3 = _make_mock_worm()
            coord = AnchorCoordinator(anchor_mode="worm_only", worm_provider=worm, max_attempts=3, use_settings_fallback=False)

            eligible = coord.find_eligible_checkpoints_for_retry(db, limit=10)
            assert [c.id for c in eligible] == [cp_due]
            assert integrity_service.claim_checkpoint_for_anchoring(db, cp_future, respect_backoff=True) is None
        finally:
            db.close()

        # 4 concurrent retry sweep threads race on the single due checkpoint -> only 1 external write
        worm_r, s3_r = _make_mock_worm()
        coord_r = AnchorCoordinator(anchor_mode="worm_only", worm_provider=worm_r, max_attempts=3, use_settings_fallback=False)
        barrier = threading.Barrier(4, timeout=15)

        def _sweep():
            barrier.wait()
            return coord_r.run_retry_sweep(Session, limit=5)

        with ThreadPoolExecutor(max_workers=4) as pool:
            all_res = [f.result() for f in [pool.submit(_sweep) for _ in range(4)]]

        anchored_hits = [r for sub in all_res for r in sub if r.checkpoint_id == cp_due and r.anchor_status == "anchored"]
        assert len(anchored_hits) == 1
        assert len(s3_r.put_calls) == 1

        db = Session()
        try:
            done_cp = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_due).one()
            assert done_cp.anchor_status == "anchored"
            assert done_cp.attempt_count == 2
        finally:
            db.close()

        # Verify transient provider failure during claim commits 'failed' state with next_retry_at
        _, cp_trans = _seed_org_and_checkpoint(Session)
        s3_fail = _InMemoryS3WormMock(
            next_error=(
                "put_object",
                ClientError({"Error": {"Code": "SlowDown"}, "ResponseMetadata": {"HTTPStatusCode": 503}}, "PutObject"),
            )
        )
        worm_f, _ = _make_mock_worm(s3_fail)
        coord_f = AnchorCoordinator(
            anchor_mode="worm_only",
            worm_provider=worm_f,
            max_attempts=3,
            retry_backoff_seconds=45,
            use_settings_fallback=False,
        )
        fail_res = coord_f.anchor_checkpoint_with_factory(Session, cp_trans)
        assert fail_res.anchor_status == "failed"
        assert fail_res.retryable is True

        db = Session()
        try:
            tr = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_trans).one()
            assert tr.anchor_status == "failed"
            assert tr.attempt_count == 1
            assert tr.claim_token is None
            assert tr.next_retry_at is not None
        finally:
            db.close()


# ===========================================================================
# 3. Failed -> Queued Concurrency on PostgreSQL
# ===========================================================================


def test_pg_05_concurrent_failed_to_queued_reenqueue_and_completed_protection(monkeypatch):
    with _isolated_pg_schema() as (_, Session, _):
        monkeypatch.setattr(settings, "REDIS_URL", None)
        org_id = f"ORG-FQ-{uuid.uuid4().hex[:8]}"
        cp_id = f"CP-FQ-{uuid.uuid4().hex[:8]}"
        idem_key = f"external_checkpoint_anchor:{cp_id}"
        orig_task_id = f"TSK-FQ-{uuid.uuid4().hex[:8]}"

        db = Session()
        try:
            db.add(
                BackgroundTaskRecord(
                    id=orig_task_id,
                    organization_id=org_id,
                    resource_id=cp_id,
                    task_type="external_checkpoint_anchor",
                    status="Failed",
                    idempotency_key=idem_key,
                    retry_count=2,
                    max_retries=2,
                    progress_pct=15,
                    error_details="prior tsa timeout",
                    completed_at=datetime.now(timezone.utc),
                )
            )
            db.commit()
        finally:
            db.close()

        async def _noop():
            return None

        # Cross-tenant idempotency conflict rejected
        db = Session()
        try:
            with pytest.raises(ValueError, match="Idempotency key conflict"):
                task_queue_service.enqueue(
                    db,
                    "ORG-OTHER",
                    cp_id,
                    "external_checkpoint_anchor",
                    _noop,
                    idempotency_key=idem_key,
                    dispatch_local=False,
                    allow_retry_on_failed=True,
                )
            # allow_retry_on_failed=False preserves Failed cleanly without IntegrityError
            unchanged = task_queue_service.enqueue(
                db,
                org_id,
                cp_id,
                "external_checkpoint_anchor",
                _noop,
                idempotency_key=idem_key,
                dispatch_local=False,
                allow_retry_on_failed=False,
            )
            assert unchanged.id == orig_task_id
            assert unchanged.status == "Failed"
        finally:
            db.close()

        # 6 concurrent threads re-enqueue Failed -> Queued atomically
        barrier = threading.Barrier(6, timeout=15)

        def _concurrent_reenqueue():
            s = Session()
            try:
                barrier.wait()
                rec = task_queue_service.enqueue(
                    s,
                    org_id,
                    cp_id,
                    "external_checkpoint_anchor",
                    _noop,
                    idempotency_key=idem_key,
                    dispatch_local=False,
                    allow_retry_on_failed=True,
                )
                return rec.id, rec.status
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = [f.result() for f in [pool.submit(_concurrent_reenqueue) for _ in range(6)]]

        assert all(tid == orig_task_id and st == "Queued" for tid, st in outcomes)

        db = Session()
        try:
            rows = db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.idempotency_key == idem_key).all()
            assert len(rows) == 1
            assert rows[0].status == "Queued"
            assert rows[0].retry_count == 0
            assert rows[0].error_details is None
            assert rows[0].completed_at is None

            # Mark Completed; concurrent re-enqueue attempts must NEVER reset Completed
            completed_ts = datetime.now(timezone.utc)
            rows[0].status = "Completed"
            rows[0].progress_pct = 100
            rows[0].completed_at = completed_ts
            db.commit()
        finally:
            db.close()

        comp_barrier = threading.Barrier(4, timeout=15)

        def _concurrent_after_completed():
            s = Session()
            try:
                comp_barrier.wait()
                rec = task_queue_service.enqueue(
                    s,
                    org_id,
                    cp_id,
                    "external_checkpoint_anchor",
                    _noop,
                    idempotency_key=idem_key,
                    dispatch_local=False,
                    allow_retry_on_failed=True,
                )
                return rec.id, rec.status, rec.progress_pct
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=4) as pool:
            comp_outcomes = [f.result() for f in [pool.submit(_concurrent_after_completed) for _ in range(4)]]
        assert all(tid == orig_task_id and st == "Completed" and pct == 100 for tid, st, pct in comp_outcomes)


# ===========================================================================
# 4. Redis Failure & Task Consistency
# ===========================================================================


def test_redis_01_unavailable_and_timeout_push_preserves_db_authoritative_state(
    tmp_path: Path, monkeypatch
):
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        monkeypatch.setattr(settings, "ANCHOR_MODE", "worm_only")
        # 1. Unreachable REDIS_URL during enqueue -> DB remains authoritative Queued; worker completes via DB fallback
        monkeypatch.setattr(settings, "REDIS_URL", "redis://127.0.0.1:63999/0")
        oid1, cp1 = _seed_org_and_checkpoint(Session)
        worm1, _ = _make_mock_worm()
        coord1 = AnchorCoordinator(anchor_mode="worm_only", worm_provider=worm1, use_settings_fallback=False)

        async def _noop():
            return None

        db = Session()
        try:
            rec1 = task_queue_service.enqueue(
                db,
                oid1,
                cp1,
                "external_checkpoint_anchor",
                _noop,
                idempotency_key=f"ext:{cp1}",
                dispatch_local=False,
            )
            assert rec1.status == "Queued"
            cp_row1 = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp1).one()
            assert cp_row1.anchor_status == "pending"
        finally:
            db.close()

        # Worker poll with failing Redis client falls back to DB queue cleanly
        class _FailingRedis:
            def llen(self, key: str) -> int:
                raise ConnectionError("redis down during poll")

        dispatched = asyncio.run(
            process_worker_cycle(
                worker_id="redis-down-worker",
                redis_client=_FailingRedis(),
                session_factory=Session,
                coordinator=coord1,
                enable_retry_sweep=False,
            )
        )
        assert dispatched is True
        db = Session()
        try:
            assert db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp1).one().anchor_status == "anchored"
            assert db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.id == rec1.id).one().status == "Completed"
        finally:
            db.close()

        # 2. Redis push throws TimeoutError AFTER DB task creation -> DB task persists & recovers cleanly
        oid2, cp2 = _seed_org_and_checkpoint(Session)

        class _TimeoutPushRedis:
            def rpush(self, key: str, value: str) -> int:
                raise TimeoutError("redis rpush timed out")

        monkeypatch.setattr(task_queue_service, "_get_redis_client", staticmethod(lambda: _TimeoutPushRedis()))
        db = Session()
        try:
            rec2 = task_queue_service.enqueue(
                db,
                oid2,
                cp2,
                "external_checkpoint_anchor",
                _noop,
                idempotency_key=f"ext:{cp2}",
                dispatch_local=False,
            )
            assert rec2.status == "Queued"
            # Checkpoint stays pending (never silently dropped or marked anchored)
            assert db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp2).one().anchor_status == "pending"
        finally:
            db.close()

        asyncio.run(
            process_worker_cycle(
                worker_id="timeout-fallback-worker",
                redis_client=None,
                session_factory=Session,
                coordinator=coord1,
                enable_retry_sweep=False,
            )
        )
        db = Session()
        try:
            assert db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp2).one().anchor_status == "anchored"
            assert db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.id == rec2.id).one().status == "Completed"
        finally:
            db.close()
    finally:
        eng.dispose()


def test_redis_02_duplicate_delivery_unknown_tasks_and_worker_restart_recovery(
    tmp_path: Path, monkeypatch
):
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        monkeypatch.setattr(settings, "ANCHOR_MODE", "worm_only")
        oid, cp_id = _seed_org_and_checkpoint(Session)
        worm, s3 = _make_mock_worm()
        coord = AnchorCoordinator(anchor_mode="worm_only", worm_provider=worm, use_settings_fallback=False)

        class _MemRedis:
            def __init__(self) -> None:
                self.items: list[str] = []

            def llen(self, key: str) -> int:
                return len(self.items)

            def lpop(self, key: str) -> Optional[str]:
                return self.items.pop(0) if self.items else None

            def rpush(self, key: str, val: str) -> int:
                self.items.append(val)
                return len(self.items)

        redis_mem = _MemRedis()
        monkeypatch.setattr(settings, "REDIS_URL", "redis://localhost:6379/0")
        monkeypatch.setattr(task_queue_service, "_get_redis_client", staticmethod(lambda: redis_mem))

        async def _noop():
            return None

        db = Session()
        try:
            rec = task_queue_service.enqueue(
                db,
                oid,
                cp_id,
                "external_checkpoint_anchor",
                _noop,
                idempotency_key=f"dup:{cp_id}",
                dispatch_local=False,
            )
            assert len(redis_mem.items) == 1
        finally:
            db.close()

        # Inject duplicate message + unknown DB task ID + foreign service message
        redis_mem.rpush(
            REDIS_QUEUE_KEY,
            json.dumps(
                {
                    "task_id": rec.id,
                    "organization_id": oid,
                    "resource_id": cp_id,
                    "task_type": "external_checkpoint_anchor",
                }
            ),
        )
        redis_mem.rpush(
            REDIS_QUEUE_KEY,
            json.dumps(
                {
                    "task_id": "TSK-UNKNOWN-9999",
                    "organization_id": oid,
                    "resource_id": cp_id,
                    "task_type": "external_checkpoint_anchor",
                }
            ),
        )
        foreign_payload = json.dumps({"task_id": "TSK-FOREIGN", "task_type": "billing_export", "resource_id": "X"})
        redis_mem.rpush(REDIS_QUEUE_KEY, foreign_payload)

        for idx in range(4):
            asyncio.run(
                process_worker_cycle(
                    worker_id=f"dup-worker-{idx}",
                    redis_client=redis_mem,
                    session_factory=Session,
                    coordinator=coord,
                    enable_retry_sweep=False,
                )
            )

        assert len(s3.put_calls) == 1
        assert redis_mem.items == [foreign_payload]
        db = Session()
        try:
            assert db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_id).one().anchor_status == "anchored"
            assert db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.id == rec.id).one().status == "Completed"
        finally:
            db.close()

        # Worker restart & stale lease recovery via run_worker_loop(once=True)
        oid_r, cp_r = _seed_org_and_checkpoint(Session)
        stale_task_id = f"TSK-CRASH-{uuid.uuid4().hex[:8]}"
        db = Session()
        try:
            expired = datetime.now(timezone.utc) - timedelta(seconds=30)
            db.add(
                BackgroundTaskRecord(
                    id=stale_task_id,
                    organization_id=oid_r,
                    resource_id=cp_r,
                    task_type="external_checkpoint_anchor",
                    status="Running",
                    retry_count=0,
                    max_retries=2,
                    idempotency_key=f"crash:{cp_r}",
                )
            )
            db.add(
                AgentWorkerLease(
                    id=f"LSE-{uuid.uuid4().hex[:8]}",
                    organization_id=oid_r,
                    investigation_id=cp_r,
                    task_id=stale_task_id,
                    worker_id="crashed-worker",
                    status="active",
                    lease_expires_at=expired,
                    heartbeat_at=expired,
                )
            )
            db.commit()
        finally:
            db.close()

        monkeypatch.setattr(settings, "REDIS_URL", None)
        asyncio.run(
            run_worker_loop(
                once=True,
                session_factory=Session,
                coordinator=coord,
                redis_client=None,
            )
        )
        db = Session()
        try:
            cp_done = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_r).one()
            t_done = db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.id == stale_task_id).one()
            assert cp_done.anchor_status == "anchored"
            assert t_done.status == "Completed"
            leases = db.query(AgentWorkerLease).filter(AgentWorkerLease.task_id == stale_task_id).all()
            assert any(ls.status == "expired" for ls in leases)
        finally:
            db.close()
    finally:
        eng.dispose()


# ===========================================================================
# 5. Certificate & Configuration Validation
# ===========================================================================


def _build_test_cert_pem(
    *,
    is_ca: bool = True,
    include_bc: bool = True,
    key_cert_sign: bool = True,
    not_before_offset_days: int = -10,
    not_after_offset_days: int = 365,
) -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TrustChain Config Validation CA")])
    now = datetime.now(timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now + timedelta(days=not_before_offset_days))
        .not_valid_after(now + timedelta(days=not_after_offset_days))
    )
    if include_bc:
        builder = builder.add_extension(
            x509.BasicConstraints(ca=is_ca, path_length=1 if is_ca else None),
            critical=True,
        )
    builder = builder.add_extension(
        x509.KeyUsage(
            digital_signature=not is_ca,
            content_commitment=False,
            key_encipherment=False,
            data_encipherment=False,
            key_agreement=False,
            key_cert_sign=key_cert_sign,
            crl_sign=is_ca,
            encipher_only=False,
            decipher_only=False,
        ),
        critical=True,
    )
    return builder.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)


def test_cert_config_01_ca_and_archive_bundle_validation(tmp_path: Path):
    valid_ca_file = tmp_path / "valid_ca.pem"
    valid_ca_file.write_bytes(_build_test_cert_pem(is_ca=True))

    expired_ca_file = tmp_path / "expired_archive_ca.pem"
    expired_ca_file.write_bytes(
        _build_test_cert_pem(is_ca=True, not_before_offset_days=-400, not_after_offset_days=-5)
    )

    empty_file = tmp_path / "empty_ca.pem"
    empty_file.write_bytes(b"")

    garbage_file = tmp_path / "garbage_ca.pem"
    garbage_file.write_text("READABLE BUT NOT A CERTIFICATE\n", encoding="utf-8")

    corrupt_pem_file = tmp_path / "corrupt_pem_ca.pem"
    corrupt_pem_file.write_text("-----BEGIN CERTIFICATE-----\nINVALIDBASE64!\n-----END CERTIFICATE-----\n", encoding="utf-8")

    non_ca_leaf_file = tmp_path / "non_ca_leaf.pem"
    non_ca_leaf_file.write_bytes(_build_test_cert_pem(is_ca=False, key_cert_sign=False))

    def _prod_tsa_settings(**overrides: Any) -> Settings:
        base = dict(
            ENVIRONMENT="production",
            JWT_SECRET_KEY="J" * 40,
            CHECKPOINT_REQUIRE_SEPARATE_KEY=True,
            CHECKPOINT_SIGNING_KEY="C" * 40,
            DATABASE_URL="postgresql://u:p@db:5432/trustchain_prod",
            COOKIE_SECURE=True,
            ANCHOR_MODE="rfc3161_only",
            ANCHOR_TSA_ENABLED=True,
            ANCHOR_TSA_URL="https://tsa.example.org/tsr",
            ANCHOR_TSA_CA_BUNDLE_PATH=str(valid_ca_file),
        )
        base.update(overrides)
        return Settings(**base)

    # Valid active CA + valid expired archived CA bundle succeeds in production
    _prod_tsa_settings(ANCHOR_TSA_ARCHIVED_CA_BUNDLE_PATH=str(expired_ca_file)).validate_production_settings()

    # Empty, unreadable, malformed, non-CA, or expired active CA bundles rejected
    with pytest.raises(ValueError, match="empty"):
        _prod_tsa_settings(ANCHOR_TSA_CA_BUNDLE_PATH=str(empty_file)).validate_production_settings()

    with pytest.raises(ValueError, match="malformed|valid"):
        _prod_tsa_settings(ANCHOR_TSA_CA_BUNDLE_PATH=str(garbage_file)).validate_production_settings()

    with pytest.raises(ValueError, match="malformed|valid"):
        _prod_tsa_settings(ANCHOR_TSA_CA_BUNDLE_PATH=str(corrupt_pem_file)).validate_production_settings()

    with pytest.raises(ValueError, match="non-CA"):
        _prod_tsa_settings(ANCHOR_TSA_CA_BUNDLE_PATH=str(non_ca_leaf_file)).validate_production_settings()

    with pytest.raises(ValueError, match="expired"):
        _prod_tsa_settings(ANCHOR_TSA_CA_BUNDLE_PATH=str(expired_ca_file)).validate_production_settings()

    # Invalid archived CA bundle rejected even if active CA is valid (including malformed/non-CA)
    with pytest.raises(ValueError, match="ANCHOR_TSA_ARCHIVED_CA_BUNDLE_PATH"):
        _prod_tsa_settings(ANCHOR_TSA_ARCHIVED_CA_BUNDLE_PATH=str(garbage_file)).validate_production_settings()

    with pytest.raises(ValueError, match="non-CA"):
        _prod_tsa_settings(ANCHOR_TSA_ARCHIVED_CA_BUNDLE_PATH=str(non_ca_leaf_file)).validate_production_settings()

    # Explicit invalid CA bundle path also rejected when ANCHOR_MODE=disabled in production
    with pytest.raises(ValueError, match="malformed|valid"):
        _prod_tsa_settings(ANCHOR_MODE="disabled", ANCHOR_TSA_ENABLED=False, ANCHOR_TSA_CA_BUNDLE_PATH=str(garbage_file)).validate_production_settings()

    # RFC3161TSAProvider itself also fails closed on bad CA or archived CA bundles
    bad_provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        ca_bundle_path=str(garbage_file),
        environment="production",
        dns_resolver=_TSA_DNS,
    )
    assert bad_provider.is_configured() is False
    with pytest.raises(ProviderConfigurationError, match="malformed|valid"):
        bad_provider.anchor(
            scope_type="organization",
            scope_id="ORG-CFG",
            checkpoint_seq=1,
            event_count=1,
            head_hash="a" * 64,
            manifest_hash="b" * 64,
            manifest={"manifest_version": 1},
        )


# ===========================================================================
# 6. WORM Storage Verification Hardening (VersionId, 412, Transient vs Verify)
# ===========================================================================


class _MutableVersionS3Mock(_InMemoryS3WormMock):
    def __init__(self, *, override_put_version: Any = "USE_DEFAULT", override_get_version: Any = "USE_DEFAULT", **kwargs: Any):
        super().__init__(**kwargs)
        self.override_put_version = override_put_version
        self.override_get_version = override_get_version

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **kwargs: Any) -> dict[str, Any]:
        resp = super().put_object(Bucket=Bucket, Key=Key, Body=Body, **kwargs)
        if self.override_put_version != "USE_DEFAULT":
            resp["VersionId"] = self.override_put_version
        return resp

    def get_object(self, *, Bucket: str, Key: str, **kwargs: Any) -> dict[str, Any]:
        resp = super().get_object(Bucket=Bucket, Key=Key, **kwargs)
        if self.override_get_version != "USE_DEFAULT":
            resp["VersionId"] = self.override_get_version
        return resp


def _worm_sample():
    ts = datetime.now(timezone.utc).replace(microsecond=0)
    head_hash = "c" * 64
    manifest, _, manifest_hash = build_canonical_manifest(
        scope_type="organization",
        scope_id="ORG-WORM-C",
        checkpoint_seq=1,
        prev_checkpoint_hash="0" * 64,
        event_count=4,
        head_hash=head_hash,
        created_at=ts,
    )
    return manifest, manifest_hash, head_hash


def test_worm_c_01_missing_malformed_and_unexpected_version_id_rejected():
    manifest, manifest_hash, head_hash = _worm_sample()

    # 1. S3 put_object omits VersionId -> fails closed
    s3_no_ver = _MutableVersionS3Mock(override_put_version=None)
    p_no_ver, _ = _make_mock_worm(s3_no_ver)
    with pytest.raises(ProviderVerificationError, match="Missing WORM object VersionId"):
        p_no_ver.anchor(
            scope_type="organization",
            scope_id="ORG-WORM-C",
            checkpoint_seq=1,
            event_count=4,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
            checkpoint_id="CP-WORM-NV",
        )

    # 2. Anchor cleanly, then verify missing/malformed/mismatched VersionIds
    s3_ok = _MutableVersionS3Mock()
    p_ok, _ = _make_mock_worm(s3_ok)
    ev = p_ok.anchor(
        scope_type="organization",
        scope_id="ORG-WORM-C",
        checkpoint_seq=1,
        event_count=4,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-WORM-V1",
        signing_key_id="hmac-key-v1",
    )

    # Missing version_id in proof -> verify=False
    proof_missing_v = {"worm": {k: v for k, v in ev.proof_payload["worm"].items() if k != "version_id"}}
    res_mv = p_ok.verify(
        scope_type="organization",
        scope_id="ORG-WORM-C",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=proof_missing_v,
        checkpoint_id="CP-WORM-V1",
        signing_key_id="hmac-key-v1",
    )
    assert res_mv.verified is False
    assert "Missing WORM object VersionId" in res_mv.reason

    # Malformed version_id in proof -> verify=False
    for bad_ver in ("", "   ", "null", "bad\nver", 12345):
        proof_bad_v = {"worm": {**ev.proof_payload["worm"], "version_id": bad_ver}}
        res_bv = p_ok.verify(
            scope_type="organization",
            scope_id="ORG-WORM-C",
            manifest_hash=manifest_hash,
            anchor_uri=ev.anchor_uri,
            anchor_proof=proof_bad_v,
            checkpoint_id="CP-WORM-V1",
            signing_key_id="hmac-key-v1",
        )
        assert res_bv.verified is False
        assert "Malformed WORM object VersionId" in res_bv.reason

    # Unexpected version returned by S3 get_object ('v-9999' != 'v-0001') -> verify=False
    s3_ok.override_get_version = "v-9999"
    res_uv = p_ok.verify(
        scope_type="organization",
        scope_id="ORG-WORM-C",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
        checkpoint_id="CP-WORM-V1",
        signing_key_id="hmac-key-v1",
    )
    assert res_uv.verified is False
    assert "VersionId mismatch" in res_uv.reason

    # Missing VersionId from S3 get_object -> verify=False
    s3_ok.override_get_version = None
    res_gv_none = p_ok.verify(
        scope_type="organization",
        scope_id="ORG-WORM-C",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
        checkpoint_id="CP-WORM-V1",
        signing_key_id="hmac-key-v1",
    )
    assert res_gv_none.verified is False
    assert "Missing WORM object VersionId" in res_gv_none.reason


def test_worm_c_02_412_recovery_identity_retention_and_error_classification():
    manifest, manifest_hash, head_hash = _worm_sample()
    s3 = _MutableVersionS3Mock()
    provider, _ = _make_mock_worm(s3)

    ev = provider.anchor(
        scope_type="organization",
        scope_id="ORG-WORM-C",
        checkpoint_seq=1,
        event_count=4,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-WORM-REC",
        signing_key_id="hmac-key-rec",
    )
    obj_key = ev.proof_payload["worm"]["object_key"]
    orig_body = s3.objects[obj_key]["body"]

    # 1. Valid 412 existing-object recovery succeeds cleanly without overwriting
    rec_ev = provider.anchor(
        scope_type="organization",
        scope_id="ORG-WORM-C",
        checkpoint_seq=1,
        event_count=4,
        head_hash=head_hash,
        manifest_hash=manifest_hash,
        manifest=manifest,
        checkpoint_id="CP-WORM-REC",
        signing_key_id="hmac-key-rec",
        prior_proof=ev.proof_payload,
    )
    assert rec_ev.anchor_uri == ev.anchor_uri
    assert s3.objects[obj_key]["body"] == orig_body

    # 2. Mismatched checkpoint_id during 412 recovery rejected without overwrite
    with pytest.raises(ProviderVerificationError, match="checkpoint_id mismatch"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-WORM-C",
            checkpoint_seq=1,
            event_count=4,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
            checkpoint_id="CP-WORM-DIFFERENT",
            signing_key_id="hmac-key-rec",
        )
    assert s3.objects[obj_key]["body"] == orig_body

    # 3. Mismatched signing_key_id during 412 recovery rejected without overwrite
    with pytest.raises(ProviderVerificationError, match="signing_key_id mismatch"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-WORM-C",
            checkpoint_seq=1,
            event_count=4,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
            checkpoint_id="CP-WORM-REC",
            signing_key_id="hmac-key-other",
        )
    assert s3.objects[obj_key]["body"] == orig_body

    # 4. Invalid retention metadata (GOVERNANCE or short duration) on existing object rejected
    s3.objects[obj_key]["mode"] = "GOVERNANCE"
    with pytest.raises(ProviderVerificationError, match="COMPLIANCE"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-WORM-C",
            checkpoint_seq=1,
            event_count=4,
            head_hash=head_hash,
            manifest_hash=manifest_hash,
            manifest=manifest,
            checkpoint_id="CP-WORM-REC",
            signing_key_id="hmac-key-rec",
        )
    s3.objects[obj_key]["mode"] = "COMPLIANCE"

    # 5. Transient S3 failures propagate ProviderTransientError; missing object gives verified=False
    s3.next_error = ("get_object", ConnectTimeoutError(endpoint_url="https://s3.us-east-1.amazonaws.com"))
    with pytest.raises(ProviderTransientError, match="ConnectTimeoutError"):
        provider.verify(
            scope_type="organization",
            scope_id="ORG-WORM-C",
            manifest_hash=manifest_hash,
            anchor_uri=ev.anchor_uri,
            anchor_proof=ev.proof_payload,
            checkpoint_id="CP-WORM-REC",
            signing_key_id="hmac-key-rec",
        )

    del s3.objects[obj_key]
    res_missing = provider.verify(
        scope_type="organization",
        scope_id="ORG-WORM-C",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
        checkpoint_id="CP-WORM-REC",
        signing_key_id="hmac-key-rec",
    )
    assert res_missing.verified is False
    assert res_missing.immutable_storage_verified is False


def test_free_tier_r2_storage_no_prod_local_fallback_neon_ssl_and_upstash(monkeypatch, tmp_path: Path):
    import sys
    import types
    from fastapi import HTTPException
    from app.services.storage_service import storage_service

    # 1. Production blocks local filesystem document storage cleanly
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    assert storage_service.storage_health() == {"backend": "local", "status": "misconfigured"}
    with pytest.raises(HTTPException) as exc_save:
        storage_service.save_document("ORG-R2", "pdf", b"%PDF-1.4\nhello")
    assert exc_save.value.status_code == 500
    assert "STORAGE_BACKEND=s3" in exc_save.value.detail

    local_probe = str((settings.UPLOAD_DIR / "ORG-R2" / "file.pdf").resolve())
    with pytest.raises(HTTPException) as exc_read:
        storage_service.read_document(local_probe, "ORG-R2")
    assert exc_read.value.status_code == 500

    # 2. Cloudflare R2 HTTPS endpoint + s3v4 path addressing + non-HTTPS rejection in production
    captured_boto_kwargs: dict[str, Any] = {}

    class _R2MockClient:
        def head_bucket(self, Bucket: str):
            return {"ResponseMetadata": {"HTTPStatusCode": 200}}

        def put_object(self, **kwargs):
            captured_boto_kwargs["put"] = kwargs
            return {}

        def get_object(self, **kwargs):
            return {"Body": io.BytesIO(b"%PDF-1.4\nr2doc")}

    fake_boto3 = types.ModuleType("boto3")

    def _client(service: str, **kwargs):
        captured_boto_kwargs["client"] = kwargs
        return _R2MockClient()

    fake_boto3.client = _client
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "s3")
    monkeypatch.setattr(settings, "S3_BUCKET", "trustchain-r2-docs")
    monkeypatch.setattr(settings, "S3_REGION", "auto")
    monkeypatch.setattr(settings, "S3_ENDPOINT_URL", "http://insecure-r2.local")
    with pytest.raises(HTTPException, match="HTTPS"):
        storage_service._s3_client()

    monkeypatch.setattr(settings, "S3_ENDPOINT_URL", "https://acct123.r2.cloudflarestorage.com")
    monkeypatch.setattr(settings, "S3_ACCESS_KEY", "r2ak")
    monkeypatch.setattr(settings, "S3_SECRET_KEY", "r2sk")
    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "boto3", fake_boto3)
        ref = storage_service.save_document("ORG-R2", "pdf", b"%PDF-1.4\nr2doc")
        assert ref.startswith("s3://trustchain-r2-docs/documents/ORG-R2/")
        assert captured_boto_kwargs["client"]["endpoint_url"] == "https://acct123.r2.cloudflarestorage.com"
        assert captured_boto_kwargs["client"]["region_name"] == "auto"
        cfg = captured_boto_kwargs["client"]["config"]
        assert cfg.signature_version == "s3v4"
        assert cfg.s3["addressing_style"] == "path"
        assert captured_boto_kwargs["put"]["ACL"] == "private"
        assert storage_service.read_document(ref, "ORG-R2") == b"%PDF-1.4\nr2doc"

    # 3. Neon postgres:// SSL URL normalization & Upstash TLS rediss:// ping handling
    neon_cfg = Settings(
        ENVIRONMENT="production",
        DATABASE_URL="postgres://neondb_owner:pw@ep-pooler.aws.neon.tech/neondb?sslmode=require",
        JWT_SECRET_KEY="J" * 40,
        CHECKPOINT_REQUIRE_SEPARATE_KEY=True,
        CHECKPOINT_SIGNING_KEY="C" * 40,
        COOKIE_SECURE=True,
        COOKIE_SAMESITE="none",
        DB_POOL_SIZE=5,
        DB_MAX_OVERFLOW=5,
    )
    assert neon_cfg.DATABASE_URL == "postgresql+psycopg2://neondb_owner:pw@ep-pooler.aws.neon.tech/neondb?sslmode=require"
    neon_cfg.validate_production_settings()

    monkeypatch.setattr(settings, "REDIS_URL", "rediss://default:tok@fake-upstash.upstash.io:6379")
    client = task_queue_service._get_redis_client()
    assert client is not None
    ping = task_queue_service.ping_redis()
    assert ping["configured"] is True
    assert ping["connected"] is False

