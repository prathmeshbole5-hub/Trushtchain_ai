import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import threading
import uuid

from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.database.migrations import run_safe_migrations
from app.database.session import Base, get_db
from app.main import app
from app.models.maturity import AgentWorkerLease
from app.models.security import BackgroundTaskRecord, IntegrityCheckpoint, Organization, OrganizationMembership, User
from app.services.anchoring import AnchorCoordinator, AnchorExecutionResult
from app.services.integrity_service import integrity_service
from app.services.organization_event_service import organization_event_service
from app.services.task_queue_service import task_queue_service
from app.worker import _run_external_checkpoint_anchor, process_worker_cycle
from tests.test_anchor_coordinator_phase2 import (
    _make_isolated_sqlite_factory,
    _make_real_mock_tsa,
    _make_real_mock_worm,
    _seed_org_and_checkpoint,
)
from tests.test_tsa_provider_phase2 import OID_TSA_URL
from tests.test_worm_storage_phase2 import _InMemoryS3WormMock, _TEST_BUCKET


@pytest.fixture(autouse=True)
def _reset_task_queue_flag():
    task_queue_service.startup()
    yield


def test_h1_failed_task_reenqueue_completed_reuse_and_concurrent_idempotency(
    tmp_path: Path, monkeypatch
):
    eng, Session = _make_isolated_sqlite_factory(tmp_path)

    def _override_get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    uid = uuid.uuid4().hex[:8].upper()
    org_id = f"ORG-H1-{uid}"
    admin_id = f"USR-H1-{uid}"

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
                Organization(id=org_id, name="H1 Org", slug=f"h1-{uid.lower()}"),
                User(
                    id=admin_id,
                    email=f"h1_{uid.lower()}@trustchain.test",
                    full_name="H1 Admin",
                    password_hash=hash_password("StrongPassword123!"),
                    is_active=True,
                    is_super_admin=False,
                ),
                OrganizationMembership(
                    id=str(uuid.uuid4()),
                    user_id=admin_id,
                    organization_id=org_id,
                    role="Organization Admin",
                ),
            ]
        )
        db.commit()
        organization_event_service.record_event(db, org_id, "seed", "Seed event")
        admin_tok = create_access_token(admin_id, f"h1_{uid.lower()}@trustchain.test", False)
    finally:
        db.close()

    try:
        with TestClient(app) as client:
            # 1. Concurrent API checkpoint POSTs -> single checkpoint & single task (no IntegrityError)
            headers = {"Authorization": f"Bearer {admin_tok}", "X-Organization-Id": org_id}
            res1 = client.post(f"/api/integrity/{org_id}/checkpoint", headers=headers)
            assert res1.status_code == 200, res1.text
            cp_id = res1.json()["checkpoint_id"]

            # Simulate worker failure: BackgroundTaskRecord -> Failed, checkpoint -> failed
            db = Session()
            try:
                t_row = (
                    db.query(BackgroundTaskRecord)
                    .filter(BackgroundTaskRecord.resource_id == cp_id)
                    .one()
                )
                t_row.status = "Failed"
                t_row.error_details = "transient_error"
                cp = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_id).one()
                cp.anchor_status = "failed"
                db.commit()
                orig_task_id = t_row.id
            finally:
                db.close()

            # 2. Re-enqueue after Failed MUST NOT raise IntegrityError and reuses same record cleanly
            res2 = client.post(f"/api/integrity/{org_id}/checkpoint", headers=headers)
            assert res2.status_code == 200, res2.text

            db = Session()
            try:
                tasks = (
                    db.query(BackgroundTaskRecord)
                    .filter(BackgroundTaskRecord.resource_id == cp_id)
                    .all()
                )
                assert len(tasks) == 1
                assert tasks[0].id == orig_task_id
                assert tasks[0].status == "Queued"

                # 3. Repeated enqueue after Completed returns the Completed record without new tasks
                tasks[0].status = "Completed"
                db.commit()
                cp.anchor_status = "anchored"
                db.commit()

                async def _noop():
                    return None

                t_comp = task_queue_service.enqueue(
                    db,
                    org_id,
                    cp_id,
                    "external_checkpoint_anchor",
                    _noop,
                    idempotency_key=f"external_checkpoint_anchor:{cp_id}",
                    dispatch_local=False,
                    allow_retry_on_failed=True,
                )
                assert t_comp.id == orig_task_id
                assert t_comp.status == "Completed"
            finally:
                db.close()

        # 4. Concurrent enqueue stress on brand-new idempotency_key across 6 threads -> zero IntegrityError
        conc_key = f"external_checkpoint_anchor:CP-CONC-{uid}"
        barrier = threading.Barrier(6, timeout=10)

        async def _noop_conc():
            return None

        def _worker_enqueue():
            s = Session()
            try:
                barrier.wait()
                return task_queue_service.enqueue(
                    s,
                    org_id,
                    f"CP-CONC-{uid}",
                    "external_checkpoint_anchor",
                    _noop_conc,
                    idempotency_key=conc_key,
                    dispatch_local=False,
                    allow_retry_on_failed=True,
                ).id
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=6) as pool:
            ids = [f.result() for f in [pool.submit(_worker_enqueue) for _ in range(6)]]
        assert len(set(ids)) == 1
    finally:
        app.dependency_overrides.clear()
        eng.dispose()


def test_c1_sql_retry_schedule_no_starvation_and_direct_backoff_enforcement(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "ANCHOR_MODE", "worm_only")
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        # 1. Seed 55 older ineligible checkpoints: non-retryable/retry_exhausted + future backoff
        org_id = f"ORG-STARV-{uuid.uuid4().hex[:6].upper()}"
        db = Session()
        try:
            db.add(Organization(id=org_id, name="Starvation Org", slug=org_id.lower()))
            db.commit()
            for i in range(55):
                ev = organization_event_service.record_event(db, org_id, "seed", f"Seed {i}")
                status = "retry_exhausted" if i < 30 else "failed"
                next_r = (
                    None
                    if i < 30
                    else (datetime.now(timezone.utc) + timedelta(minutes=10))
                )
                db.add(
                    IntegrityCheckpoint(
                        id=f"CP-OLD-{i:03d}",
                        scope_type="organization",
                        scope_id=org_id,
                        event_count=ev.sequence_number,
                        head_hash=ev.current_hash,
                        signature="a" * 64,
                        created_at=datetime.now(timezone.utc) - timedelta(hours=2) + timedelta(seconds=i),
                        checkpoint_seq=i + 1,
                        prev_checkpoint_hash="0" * 64,
                        manifest_hash=f"{i:064x}",
                        signing_key_id="trustchain-checkpoint-v1",
                        anchor_provider="worm_only",
                        anchor_status=status,
                        attempt_count=1,
                        next_retry_at=next_r,
                    )
                )
            db.commit()
        finally:
            db.close()

        # 56th valid pending checkpoint created AFTER the 55 ineligible rows
        _, eligible_cp_id = _seed_org_and_checkpoint(Session)
        worm, s3 = _make_real_mock_worm()
        coord = AnchorCoordinator(
            anchor_mode="worm_only",
            worm_provider=worm,
            retry_backoff_seconds=30,
            use_settings_fallback=False,
        )

        db = Session()
        try:
            eligible = coord.find_eligible_checkpoints_for_retry(db, limit=5)
            assert [c.id for c in eligible] == [eligible_cp_id]
        finally:
            db.close()

        # 2. Direct task delivery BEFORE next_retry_at must NOT claim or call S3 or increment attempt_count
        _, backoff_cp_id = _seed_org_and_checkpoint(Session)
        mock_s3 = _InMemoryS3WormMock(
            next_error=(
                "put_object",
                ClientError({"Error": {"Code": "SlowDown"}, "ResponseMetadata": {"HTTPStatusCode": 503}}, "PutObject"),
            )
        )
        worm_b, _ = _make_real_mock_worm(mock_s3)
        coord_b = AnchorCoordinator(
            anchor_mode="worm_only",
            worm_provider=worm_b,
            retry_backoff_seconds=60,
            max_attempts=3,
            use_settings_fallback=False,
        )

        r1 = coord_b.anchor_checkpoint_with_factory(Session, backoff_cp_id)
        assert r1.anchor_status == "failed"
        assert r1.attempt_count == 1
        puts_after_first = len(mock_s3.put_calls)

        # Enqueue direct external_checkpoint_anchor task before next_retry_at -> blocked cleanly!
        db = Session()
        try:
            cp_b = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == backoff_cp_id).one()
            assert cp_b.next_retry_at is not None

            async def _noop():
                return None

            t_early = task_queue_service.enqueue(
                db,
                cp_b.scope_id,
                backoff_cp_id,
                "external_checkpoint_anchor",
                _noop,
                idempotency_key=f"early:{backoff_cp_id}",
                dispatch_local=False,
            )
            early_tid = t_early.id
        finally:
            db.close()

        asyncio.run(
            process_worker_cycle(
                worker_id="backoff-worker",
                session_factory=Session,
                coordinator=coord_b,
                enable_retry_sweep=False,
            )
        )

        db = Session()
        try:
            cp_b = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == backoff_cp_id).one()
            t_row = db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.id == early_tid).one()
            # No double-counting & no premature external call!
            assert cp_b.attempt_count == 1
            assert len(mock_s3.put_calls) == puts_after_first
            assert t_row.status == "Failed"
            assert "retry_backoff_pending" in (t_row.error_details or "")

            # Once next_retry_at expires, retry sweep completes it cleanly at attempt_count=2
            cp_b.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=2)
            db.commit()
        finally:
            db.close()

        sweep_res = coord_b.run_retry_sweep(Session, limit=5)
        assert any(r.checkpoint_id == backoff_cp_id and r.anchor_status == "anchored" for r in sweep_res)
        db = Session()
        try:
            cp_done = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == backoff_cp_id).one()
            assert cp_done.attempt_count == 2
            assert cp_done.next_retry_at is None
        finally:
            db.close()
    finally:
        eng.dispose()


def test_c1_no_double_attempt_counting_in_worker_task_execution(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "ANCHOR_MODE", "worm_only")
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        oid, cp_id = _seed_org_and_checkpoint(Session)
        mock_s3 = _InMemoryS3WormMock(
            next_error=(
                "put_object",
                ClientError({"Error": {"Code": "SlowDown"}, "ResponseMetadata": {"HTTPStatusCode": 503}}, "PutObject"),
            )
        )
        worm, _ = _make_real_mock_worm(mock_s3)
        coord = AnchorCoordinator(
            anchor_mode="worm_only",
            worm_provider=worm,
            retry_backoff_seconds=60,
            max_attempts=3,
            use_settings_fallback=False,
        )

        db = Session()
        try:
            async def _noop():
                return None

            rec = task_queue_service.enqueue(
                db,
                oid,
                cp_id,
                "external_checkpoint_anchor",
                _noop,
                idempotency_key=f"nodup:{cp_id}",
                dispatch_local=False,
            )
            tid = rec.id
        finally:
            db.close()

        asyncio.run(
            process_worker_cycle(
                worker_id="single-attempt-worker",
                session_factory=Session,
                coordinator=coord,
                enable_retry_sweep=False,
            )
        )

        db = Session()
        try:
            cp = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_id).one()
            task = db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.id == tid).one()
            # Exactly 1 attempt happened (not burned 3x inside TaskQueueService)
            assert cp.attempt_count == 1
            assert cp.anchor_status == "failed"
            assert cp.next_retry_at is not None
            assert len(mock_s3.put_calls) == 1
            assert task.status == "Failed"
        finally:
            db.close()
    finally:
        eng.dispose()


@pytest.mark.parametrize(
    "status_name",
    ["already_claimed", "stale_claim_rejected", "verification_mismatch"],
)
def test_m2_non_success_coordinator_outcomes_never_mark_task_completed(tmp_path: Path, status_name: str):
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        oid, cp_id = _seed_org_and_checkpoint(Session)

        class _StubCoord(AnchorCoordinator):
            def anchor_checkpoint_with_factory(self, session_factory, checkpoint_id, **kwargs):
                return AnchorExecutionResult(
                    checkpoint_id=checkpoint_id,
                    anchor_mode="hybrid",
                    anchor_status=status_name,
                    anchor_provider="hybrid",
                    externally_anchored=False,
                    trusted_timestamp_verified=False,
                    immutable_storage_verified=False,
                    attempt_count=1,
                    last_error=status_name,
                    retryable=(status_name == "already_claimed"),
                )

        db = Session()
        try:
            async def _noop():
                return None

            rec = task_queue_service.enqueue(
                db,
                oid,
                cp_id,
                "external_checkpoint_anchor",
                _noop,
                idempotency_key=f"m2:{status_name}:{cp_id}",
                dispatch_local=False,
            )
            tid = rec.id
        finally:
            db.close()

        asyncio.run(
            process_worker_cycle(
                worker_id="m2-worker",
                session_factory=Session,
                coordinator=_StubCoord(anchor_mode="hybrid"),
                enable_retry_sweep=False,
            )
        )

        db = Session()
        try:
            task = db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.id == tid).one()
            assert task.status == "Failed"
            assert status_name in (task.error_details or "")
        finally:
            db.close()
    finally:
        eng.dispose()


def test_m2_concurrent_db_task_lease_exclusivity_and_additive_migration(tmp_path: Path):
    # 1. Verify additive migration preserves existing rows and adds next_retry_at + indexes cleanly
    mig_file = tmp_path / "mig_batch_a.db"
    mig_eng = create_engine(f"sqlite:///{mig_file.as_posix()}")
    with mig_eng.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE organizations (id VARCHAR(36) PRIMARY KEY, name VARCHAR(256) NOT NULL, "
                "slug VARCHAR(128) NOT NULL, retention_days INTEGER NOT NULL DEFAULT 365, "
                "settings_json JSON, created_at TIMESTAMP NOT NULL)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE integrity_checkpoints (id VARCHAR(64) PRIMARY KEY, scope_type VARCHAR(32) NOT NULL DEFAULT 'audit', "
                "scope_id VARCHAR(36) NOT NULL, event_count INTEGER NOT NULL, head_hash VARCHAR(64) NOT NULL, "
                "signature VARCHAR(128) NOT NULL, created_at TIMESTAMP NOT NULL, manifest_hash VARCHAR(64), "
                "anchor_proof JSON)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE agent_worker_leases (id VARCHAR(64) PRIMARY KEY, organization_id VARCHAR(36) NOT NULL, "
                "investigation_id VARCHAR(36) NOT NULL, task_id VARCHAR(64) NOT NULL, worker_id VARCHAR(64) NOT NULL, "
                "status VARCHAR(32) NOT NULL DEFAULT 'active', lease_expires_at TIMESTAMP NOT NULL, "
                "heartbeat_at TIMESTAMP NOT NULL, created_at TIMESTAMP NOT NULL)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO integrity_checkpoints (id, scope_type, scope_id, event_count, head_hash, signature, created_at, manifest_hash, anchor_proof) "
                "VALUES ('CP-PRESERVED', 'audit', 'AUD-1', 1, 'a', 'b', CURRENT_TIMESTAMP, 'm', :proof)"
            ),
            {"proof": '{"keep":true}'},
        )

    run_safe_migrations(mig_eng)
    run_safe_migrations(mig_eng)

    insp = inspect(mig_eng)
    cols = {c["name"] for c in insp.get_columns("integrity_checkpoints")}
    assert "next_retry_at" in cols
    cp_idx = {i["name"] for i in insp.get_indexes("integrity_checkpoints")}
    assert "ix_integrity_checkpoints_retry_schedule" in cp_idx
    lease_idx = {i["name"] for i in insp.get_indexes("agent_worker_leases")}
    assert "uq_agent_worker_leases_active_task" in lease_idx

    with mig_eng.connect() as conn:
        row = conn.execute(
            text("SELECT id, anchor_proof FROM integrity_checkpoints WHERE id = 'CP-PRESERVED'")
        ).fetchone()
        assert row is not None and row[1] == '{"keep":true}'
    mig_eng.dispose()

    # 2. Verify concurrent _execute_with_retry on same BackgroundTaskRecord runs coro only once
    eng, Session = _make_isolated_sqlite_factory(tmp_path)
    try:
        oid, cp_id = _seed_org_and_checkpoint(Session)
        db = Session()
        try:
            rec = BackgroundTaskRecord(
                id="TSK-RACE-1",
                organization_id=oid,
                resource_id=cp_id,
                task_type="single_document_audit",
                status="Queued",
            )
            db.add(rec)
            db.commit()
        finally:
            db.close()

        exec_count = {"n": 0}
        lock = threading.Lock()

        async def _slow_job():
            with lock:
                exec_count["n"] += 1
            await asyncio.sleep(0.15)

        async def _race():
            await asyncio.gather(
                task_queue_service._execute_with_retry("TSK-RACE-1", _slow_job, worker_id="w1", session_factory=Session),
                task_queue_service._execute_with_retry("TSK-RACE-1", _slow_job, worker_id="w2", session_factory=Session),
            )

        asyncio.run(_race())
        assert exec_count["n"] == 1
    finally:
        eng.dispose()
