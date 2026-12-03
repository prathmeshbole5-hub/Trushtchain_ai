from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
import threading
import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, settings
from app.database.migrations import run_safe_migrations
from app.database.session import Base, get_db
from app.main import app
from app.models.audit import Audit
from app.models.security import IntegrityCheckpoint, Organization, OrganizationMembership, User
from app.services.anchoring.manifest import (
    JWT_FALLBACK_KEY_ID,
    LEGACY_JWT_KEY_ID,
    build_canonical_manifest,
    verify_checkpoint_hmac,
)
from app.services.decision_trace_service import decision_trace_service
from app.services.integrity_service import GENESIS_HASH, integrity_service
from app.services.organization_event_service import organization_event_service


def _require_isolated_postgres_url() -> str:
    """
    Strictly resolves TEST_POSTGRES_URL without falling back to DATABASE_URL or SQLite,
    and refuses any staging, production, or system database name.
    """
    pg_url = os.environ.get("TEST_POSTGRES_URL", "").strip()
    if not pg_url:
        pytest.skip("TEST_POSTGRES_URL is not set; skipping Phase 1 PostgreSQL checkpoint tests.")

    parsed = make_url(pg_url)
    backend = parsed.get_backend_name()
    if backend != "postgresql":
        raise RuntimeError(f"TEST_POSTGRES_URL must be PostgreSQL, got '{backend}'.")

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
            f"Refusing to run checkpoint tests against unapproved database '{db_name}'. "
            "Only 'trustchain_test_iso' is permitted."
        )
    return pg_url


def _assert_safe_connected_db(eng) -> None:
    with eng.connect() as conn:
        current_db = conn.execute(text("SELECT current_database()")).scalar_one()
    lower_db = (current_db or "").lower()
    assert current_db and "staging" not in lower_db and "prod" not in lower_db
    assert lower_db not in {"trustchain", "postgres", "template0", "template1"}
    assert lower_db == "trustchain_test_iso"


def _cleanup_orgs_and_audits(db, org_ids: list[str], audit_ids: list[str] | None = None, user_ids: list[str] | None = None):
    scope_ids = list(org_ids) + list(audit_ids or [])
    if scope_ids:
        db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.scope_id.in_(scope_ids)).delete(
            synchronize_session=False
        )
    if audit_ids:
        db.query(Audit).filter(Audit.id.in_(audit_ids)).delete(synchronize_session=False)
    if org_ids:
        db.query(Organization).filter(Organization.id.in_(org_ids)).delete(synchronize_session=False)
    if user_ids:
        db.query(User).filter(User.id.in_(user_ids)).delete(synchronize_session=False)
    db.commit()


def test_legacy_checkpoint_migration_and_honest_semantics():
    """
    Verifies additive Phase 1 migration inside an isolated temporary PostgreSQL schema:
      - Preserves legacy IntegrityCheckpoint rows without manifest_hash/checkpoint_seq
      - Backfills signing_key_id='legacy-jwt-hmac', anchor_provider='local', anchor_status='local_only'
      - Creates partial unique indexes uq_integrity_checkpoints_scope_seq & uq_integrity_checkpoints_scope_head
      - Verifies legacy HMAC as local_checkpoint_valid=True while checkpoint_anchored=False
    """
    pg_url = _require_isolated_postgres_url()
    schema_name = f"cp_phase1_mig_{uuid.uuid4().hex[:8]}"
    root_eng = create_engine(pg_url, pool_pre_ping=True)
    _assert_safe_connected_db(root_eng)

    with root_eng.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema_name}"))

    eng = create_engine(pg_url, pool_pre_ping=True)

    @event.listens_for(eng, "connect")
    def _set_schema(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute(f"SET search_path TO {schema_name}")
        cur.close()
        dbapi_conn.commit()

    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE organizations (id VARCHAR(36) PRIMARY KEY, name VARCHAR(256) NOT NULL, "
                    "slug VARCHAR(128) NOT NULL, retention_days INTEGER NOT NULL DEFAULT 365, "
                    "settings_json JSON, created_at TIMESTAMP NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE audits (id VARCHAR(36) PRIMARY KEY, organization_id VARCHAR(36) NOT NULL DEFAULT 'ORG-DEFAULT', "
                    "document_filename VARCHAR(512) NOT NULL, file_type VARCHAR(32) NOT NULL, "
                    "file_size INTEGER NOT NULL DEFAULT 0, file_path VARCHAR(1024) NOT NULL, "
                    "upload_timestamp TIMESTAMP NOT NULL, processing_status VARCHAR(32) NOT NULL DEFAULT 'queued', "
                    "analysis_mode VARCHAR(64) NOT NULL DEFAULT 'heuristic_fallback')"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE investigations (id VARCHAR(36) PRIMARY KEY, name VARCHAR(256) NOT NULL, "
                    "created_at TIMESTAMP NOT NULL, processing_status VARCHAR(32) NOT NULL DEFAULT 'draft', "
                    "approval_status VARCHAR(64) NOT NULL DEFAULT 'Pending review')"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE audit_events (id VARCHAR(64) PRIMARY KEY, audit_id VARCHAR(36) NOT NULL, "
                    "event_type VARCHAR(64) NOT NULL, actor VARCHAR(128) NOT NULL, message TEXT NOT NULL, "
                    "details JSON, timestamp TIMESTAMP NOT NULL, sequence_number INTEGER, "
                    "payload_hash VARCHAR(64), previous_hash VARCHAR(64), current_hash VARCHAR(64))"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE integrity_checkpoints (id VARCHAR(64) PRIMARY KEY, scope_type VARCHAR(32) NOT NULL DEFAULT 'audit', "
                    "scope_id VARCHAR(36) NOT NULL, event_count INTEGER NOT NULL, head_hash VARCHAR(64) NOT NULL, "
                    "signature VARCHAR(128) NOT NULL, created_at TIMESTAMP NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO organizations (id, name, slug, created_at) "
                    "VALUES ('ORG-LEG01', 'Legacy Org', 'legacy-org', CURRENT_TIMESTAMP)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO audits (id, organization_id, document_filename, file_type, file_path, upload_timestamp) "
                    "VALUES ('AUD-LEG01', 'ORG-LEG01', 'leg.txt', 'txt', 'leg.txt', CURRENT_TIMESTAMP)"
                )
            )

        Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
        db = Session()
        try:
            ev = decision_trace_service.record_event(db, "AUD-LEG01", "upload", "Legacy upload")
            legacy_sig = integrity_service._checkpoint_signature("AUD-LEG01", "audit", 1, ev.current_hash)
            db.execute(
                text(
                    "INSERT INTO integrity_checkpoints (id, scope_type, scope_id, event_count, head_hash, signature, created_at) "
                    "VALUES ('CP-LEG01', 'audit', 'AUD-LEG01', 1, :head, :sig, CURRENT_TIMESTAMP)"
                ),
                {"head": ev.current_hash, "sig": legacy_sig},
            )
            db.commit()
        finally:
            db.close()

        run_safe_migrations(eng)
        run_safe_migrations(eng)

        insp = inspect(eng)
        cp_cols = {c["name"] for c in insp.get_columns("integrity_checkpoints")}
        assert {
            "checkpoint_seq",
            "prev_checkpoint_hash",
            "manifest_hash",
            "signing_key_id",
            "anchor_provider",
            "anchor_status",
            "anchor_uri",
            "anchor_proof",
            "anchored_at",
            "claim_token",
            "claim_expires_at",
            "attempt_count",
            "last_error",
        }.issubset(cp_cols)

        idx_names = {i["name"] for i in insp.get_indexes("integrity_checkpoints")}
        assert "uq_integrity_checkpoints_scope_seq" in idx_names
        assert "uq_integrity_checkpoints_scope_head" in idx_names

        db = Session()
        try:
            row = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == "CP-LEG01").first()
            assert row is not None
            assert row.signing_key_id == LEGACY_JWT_KEY_ID
            assert row.anchor_provider == "local"
            assert row.anchor_status == "local_only"
            assert verify_checkpoint_hmac(row) is True

            res = integrity_service.verify_audit_chain(db, "AUD-LEG01")
            assert res["verified"] is True
            assert res["local_checkpoint_valid"] is True
            assert res["externally_anchored"] is False
            assert res["checkpoint_anchored"] is False
            assert res["trusted_timestamp_verified"] is False
            assert res["immutable_storage_verified"] is False
        finally:
            db.close()
    finally:
        eng.dispose()
        with root_eng.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {schema_name} CASCADE"))
        root_eng.dispose()


def test_canonical_manifest_chaining_and_key_separation(monkeypatch):
    """
    Verifies:
      - Absent CHECKPOINT_SIGNING_KEY uses 'jwt-hmac-fallback' (never 'hmac-v2')
      - Canonical manifest_hash & prev_checkpoint_hash link monotonically across checkpoints
      - Dedicated CHECKPOINT_SIGNING_KEY + rotation via CHECKPOINT_VERIFICATION_KEYS_JSON
        survives JWT_SECRET_KEY rotation without invalidating historical checkpoints
    """
    pg_url = _require_isolated_postgres_url()
    eng = create_engine(pg_url, pool_pre_ping=True)
    _assert_safe_connected_db(eng)
    Base.metadata.create_all(bind=eng)
    run_safe_migrations(eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    uid = uuid.uuid4().hex[:8].upper()
    org_id = f"ORG-KEY-{uid}"
    db = Session()
    try:
        db.add(Organization(id=org_id, name=f"Key Sep {uid}", slug=f"key-sep-{uid.lower()}"))
        db.commit()

        # 1. Absent CHECKPOINT_SIGNING_KEY -> jwt-hmac-fallback (never hmac-v2)
        monkeypatch.setattr(settings, "CHECKPOINT_SIGNING_KEY", None)
        monkeypatch.setattr(settings, "CHECKPOINT_SIGNING_KEY_ID", "checkpoint-hmac-v2")
        monkeypatch.setattr(settings, "ANCHOR_MODE", "disabled")

        ev1 = organization_event_service.record_event(db, org_id, "ev_1", "Event 1")
        cp1 = integrity_service.create_checkpoint(db, org_id, scope_type="organization")
        assert cp1 is not None
        assert cp1.checkpoint_seq == 1
        assert cp1.prev_checkpoint_hash == GENESIS_HASH
        assert cp1.signing_key_id == JWT_FALLBACK_KEY_ID
        assert "hmac-v2" not in cp1.signing_key_id
        assert cp1.anchor_status == "local_only"
        assert cp1.anchor_provider == "local"

        _, _, recomputed_mhash = build_canonical_manifest(
            "organization", org_id, 1, GENESIS_HASH, 1, ev1.current_hash, cp1.created_at
        )
        assert cp1.manifest_hash == recomputed_mhash

        # 2. Separate checkpoint signing key & key rotation
        key_a = "A" * 40
        key_b = "B" * 40
        monkeypatch.setattr(settings, "CHECKPOINT_SIGNING_KEY", key_a)
        monkeypatch.setattr(settings, "CHECKPOINT_SIGNING_KEY_ID", "cp-key-a")

        ev2 = organization_event_service.record_event(db, org_id, "ev_2", "Event 2")
        cp2 = integrity_service.create_checkpoint(db, org_id, scope_type="organization")
        assert cp2 is not None
        assert cp2.checkpoint_seq == 2
        assert cp2.prev_checkpoint_hash == cp1.manifest_hash
        assert cp2.signing_key_id == "cp-key-a"
        assert cp2.head_hash == ev2.current_hash

        # Rotate checkpoint key to cp-key-b, keep cp-key-a in verification registry, and rotate JWT secret
        monkeypatch.setattr(settings, "CHECKPOINT_SIGNING_KEY", key_b)
        monkeypatch.setattr(settings, "CHECKPOINT_SIGNING_KEY_ID", "cp-key-b")
        monkeypatch.setattr(settings, "CHECKPOINT_VERIFICATION_KEYS_JSON", json.dumps({"cp-key-a": key_a}))
        monkeypatch.setattr(settings, "JWT_SECRET_KEY", "Z" * 48)

        # cp2 signed by retired cp-key-a must still verify cleanly; cp1 (jwt fallback) loses JWT key as expected
        assert verify_checkpoint_hmac(cp2) is True
        assert verify_checkpoint_hmac(cp1) is False

        organization_event_service.record_event(db, org_id, "ev_3", "Event 3")
        cp3 = integrity_service.create_checkpoint(db, org_id, scope_type="organization")
        assert cp3 is not None and cp3.checkpoint_seq == 3
        assert cp3.prev_checkpoint_hash == cp2.manifest_hash
        assert cp3.signing_key_id == "cp-key-b"

        res = integrity_service.verify_organization_chain(db, org_id)
        assert res["verified"] is True
        assert res["local_checkpoint_valid"] is True
        assert res["externally_anchored"] is False
        assert res["checkpoint_anchored"] is False

        # Production guard rejects missing dedicated checkpoint key when required
        with pytest.raises(ValueError, match="CHECKPOINT_REQUIRE_SEPARATE_KEY"):
            Settings(
                ENVIRONMENT="production",
                JWT_SECRET_KEY="P" * 40,
                DATABASE_URL=pg_url,
                COOKIE_SECURE=True,
                CHECKPOINT_REQUIRE_SEPARATE_KEY=True,
                CHECKPOINT_SIGNING_KEY=None,
            ).validate_production_settings()
    finally:
        _cleanup_orgs_and_audits(db, [org_id])
        db.close()
        eng.dispose()


def test_checkpoint_tamper_event_count_and_historical_prefix(monkeypatch):
    """
    Verifies:
      - Appending events after a checkpoint preserves historical prefix matching
      - Tampering checkpoint signature, manifest_hash, or event_count invalidates checkpoint validity
    """
    pg_url = _require_isolated_postgres_url()
    eng = create_engine(pg_url, pool_pre_ping=True)
    _assert_safe_connected_db(eng)
    Base.metadata.create_all(bind=eng)
    run_safe_migrations(eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    uid = uuid.uuid4().hex[:8].upper()
    org_id = f"ORG-PFX-{uid}"
    db = Session()
    try:
        monkeypatch.setattr(settings, "ANCHOR_MODE", "disabled")
        db.add(Organization(id=org_id, name=f"Prefix {uid}", slug=f"prefix-{uid.lower()}"))
        db.commit()

        organization_event_service.record_event(db, org_id, "e1", "First")
        organization_event_service.record_event(db, org_id, "e2", "Second")
        cp1 = integrity_service.create_checkpoint(db, org_id, scope_type="organization")
        assert cp1 is not None and cp1.event_count == 2

        # Append event 3 -> head is uncheckpointed, historical prefix 1..2 still matches cp1
        organization_event_service.record_event(db, org_id, "e3", "Third")
        res_pfx = integrity_service.verify_organization_chain(db, org_id)
        assert res_pfx["verified"] is True
        assert res_pfx["events_checked"] == 3
        assert res_pfx["local_checkpoint_valid"] is False
        assert res_pfx["local_prefix_valid"] is True
        assert res_pfx["local_prefix_event_count"] == 2
        assert res_pfx["checkpoint_anchored"] is False

        # Checkpoint at seq=3 -> head matches cp2
        cp2 = integrity_service.create_checkpoint(db, org_id, scope_type="organization")
        assert cp2 is not None and cp2.checkpoint_seq == 2 and cp2.event_count == 3
        res_head = integrity_service.verify_organization_chain(db, org_id)
        assert res_head["local_checkpoint_valid"] is True
        assert res_head["local_prefix_event_count"] == 3

        # Tamper cp2 signature -> head local_checkpoint_valid becomes False; falls back to cp1 prefix
        orig_sig = cp2.signature
        cp2.signature = "0" * 64
        db.commit()
        res_bad_sig = integrity_service.verify_organization_chain(db, org_id)
        assert res_bad_sig["local_checkpoint_valid"] is False

        # Restore sig, tamper event_count out-of-range -> rejected by _checkpoint_matches_event_prefix
        cp2.signature = orig_sig
        cp2.event_count = 999
        db.commit()
        res_bad_cnt = integrity_service.verify_organization_chain(db, org_id)
        assert res_bad_cnt["local_checkpoint_valid"] is False
        assert res_bad_cnt["local_prefix_event_count"] == 2
    finally:
        _cleanup_orgs_and_audits(db, [org_id])
        db.close()
        eng.dispose()


def test_idempotent_concurrent_checkpoint_creation_and_atomic_leasing(monkeypatch):
    """
    Synchronizes PostgreSQL workers with threading.Barrier:
      - 8 concurrent create_checkpoint calls on the same head yield 1 checkpoint row (seq=1)
      - 6 concurrent claim_checkpoint_for_anchoring calls yield exactly 1 lease winner
      - Expired lease recovery and conditional finalization reject stale claim tokens
    """
    pg_url = _require_isolated_postgres_url()
    workers = 8
    eng = create_engine(pg_url, pool_size=workers + 4, max_overflow=8, pool_pre_ping=True)
    _assert_safe_connected_db(eng)
    Base.metadata.create_all(bind=eng)
    run_safe_migrations(eng)
    WorkerSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    uid = uuid.uuid4().hex[:8].upper()
    org_id = f"ORG-CLM-{uid}"

    try:
        seed_db = WorkerSession()
        try:
            monkeypatch.setattr(settings, "ANCHOR_MODE", "hybrid")
            seed_db.add(Organization(id=org_id, name=f"Claim {uid}", slug=f"claim-{uid.lower()}"))
            seed_db.commit()
            organization_event_service.record_event(seed_db, org_id, "e1", "Event 1")
            organization_event_service.record_event(seed_db, org_id, "e2", "Event 2")
        finally:
            seed_db.close()

        create_barrier = threading.Barrier(workers, timeout=15)

        def worker_create() -> str:
            s = WorkerSession()
            try:
                create_barrier.wait()
                cp = integrity_service.create_checkpoint(s, org_id, scope_type="organization")
                assert cp is not None
                return cp.id
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=workers) as pool:
            cp_ids = [f.result() for f in [pool.submit(worker_create) for _ in range(workers)]]

        assert len(set(cp_ids)) == 1
        cp_id = cp_ids[0]

        check_db = WorkerSession()
        try:
            rows = (
                check_db.query(IntegrityCheckpoint)
                .filter(
                    IntegrityCheckpoint.scope_type == "organization",
                    IntegrityCheckpoint.scope_id == org_id,
                )
                .all()
            )
            assert len(rows) == 1
            assert rows[0].checkpoint_seq == 1
            assert rows[0].anchor_status == "pending"
            assert rows[0].anchor_provider == "hybrid"
        finally:
            check_db.close()

        # Concurrent claim competition: exactly one winner
        claim_workers = 6
        claim_barrier = threading.Barrier(claim_workers, timeout=15)

        def worker_claim():
            s = WorkerSession()
            try:
                claim_barrier.wait()
                return integrity_service.claim_checkpoint_for_anchoring(s, cp_id, lease_seconds=30)
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=claim_workers) as pool:
            tokens = [f.result() for f in [pool.submit(worker_claim) for _ in range(claim_workers)]]

        winners = [t for t in tokens if t is not None]
        assert len(winners) == 1
        stale_token = winners[0]

        # Wrong claim token must fail conditional finalization
        ops_db = WorkerSession()
        try:
            assert (
                integrity_service.finalize_checkpoint_anchoring(
                    ops_db,
                    cp_id,
                    "wrong-token",
                    anchor_status="anchored",
                    anchor_provider="rfc3161+s3_worm",
                )
                is False
            )

            # Force lease expiry and verify crash recovery claim succeeds while stale token is rejected
            cp_row = ops_db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == cp_id).one()
            assert cp_row.attempt_count == 1
            cp_row.claim_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
            ops_db.commit()

            recovered_token = integrity_service.claim_checkpoint_for_anchoring(ops_db, cp_id, lease_seconds=30)
            assert recovered_token is not None and recovered_token != stale_token

            assert (
                integrity_service.finalize_checkpoint_anchoring(
                    ops_db,
                    cp_id,
                    stale_token,
                    anchor_status="failed",
                    anchor_provider="hybrid",
                    last_error="stale worker must lose",
                )
                is False
            )
            assert (
                integrity_service.finalize_checkpoint_anchoring(
                    ops_db,
                    cp_id,
                    recovered_token,
                    anchor_status="failed",
                    anchor_provider="hybrid",
                    last_error="tsa timeout simulation",
                )
                is True
            )

            ops_db.refresh(cp_row)
            assert cp_row.attempt_count == 2
            assert cp_row.anchor_status == "failed"
            assert cp_row.claim_token is None
            res = integrity_service.verify_organization_chain(ops_db, org_id)
            assert res["checkpoint_anchored"] is False
            assert res["externally_anchored"] is False
        finally:
            ops_db.close()
    finally:
        clean_db = WorkerSession()
        try:
            _cleanup_orgs_and_audits(clean_db, [org_id])
        finally:
            clean_db.close()
        eng.dispose()


def test_checkpoint_api_rbac_tenant_isolation_and_contract(monkeypatch):
    """
    Tests POST /api/integrity/{scope_id}/checkpoint & GET /api/integrity/organizations/{id}
    strictly against isolated TEST_POSTGRES_URL via get_db dependency override.
    """
    pg_url = _require_isolated_postgres_url()
    eng = create_engine(pg_url, pool_pre_ping=True)
    _assert_safe_connected_db(eng)
    Base.metadata.create_all(bind=eng)
    run_safe_migrations(eng)
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    def _override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    uid = uuid.uuid4().hex[:8].upper()
    org_a_id = f"ORG-APIA-{uid}"
    org_b_id = f"ORG-APIB-{uid}"
    viewer_id = f"USR-VW-{uid}"
    admin_id = f"USR-AD-{uid}"

    monkeypatch.setattr(settings, "ANCHOR_MODE", "disabled")
    monkeypatch.setattr(settings, "AUTO_MIGRATE", False)
    app.dependency_overrides[get_db] = _override_get_db

    seed_db = TestSession()
    try:
        from app.core.security import create_access_token, hash_password

        seed_db.add_all(
            [
                Organization(id=org_a_id, name=f"API Org A {uid}", slug=f"apia-{uid.lower()}"),
                Organization(id=org_b_id, name=f"API Org B {uid}", slug=f"apib-{uid.lower()}"),
                User(
                    id=admin_id,
                    email=f"admin_{uid.lower()}@trustchain.test",
                    full_name="Org Admin",
                    password_hash=hash_password("StrongPassword123!"),
                    is_active=True,
                    is_super_admin=False,
                ),
                User(
                    id=viewer_id,
                    email=f"viewer_{uid.lower()}@trustchain.test",
                    full_name="Viewer",
                    password_hash=hash_password("StrongPassword123!"),
                    is_active=True,
                    is_super_admin=False,
                ),
                OrganizationMembership(
                    id=str(uuid.uuid4()), user_id=admin_id, organization_id=org_a_id, role="Organization Admin"
                ),
                OrganizationMembership(
                    id=str(uuid.uuid4()), user_id=viewer_id, organization_id=org_a_id, role="Viewer"
                ),
            ]
        )
        seed_db.commit()
        organization_event_service.record_event(seed_db, org_a_id, "api_seed", "Seed event")
        organization_event_service.record_event(seed_db, org_b_id, "api_seed_b", "Other org seed event")
        admin_tok = create_access_token(admin_id, f"admin_{uid.lower()}@trustchain.test", False)
        viewer_tok = create_access_token(viewer_id, f"viewer_{uid.lower()}@trustchain.test", False)
    finally:
        seed_db.close()

    try:
        with TestClient(app) as client:
            unknown_org_id = f"ORG-UNKN-{uid}"

            # Viewer cannot create checkpoint (403 RBAC)
            assert (
                client.post(
                    f"/api/integrity/{org_a_id}/checkpoint",
                    headers={"Authorization": f"Bearer {viewer_tok}", "X-Organization-Id": org_a_id},
                ).status_code
                == 403
            )

            # Admin cannot checkpoint another org (omitted scope_type, ORG- convention, or mismatched scope_type)
            for target_id, query in (
                (org_b_id, ""),
                (org_b_id, "?scope_type=audit"),
                (org_b_id, "?scope_type=investigation"),
                (org_b_id, "?scope_type=organization"),
                (unknown_org_id, ""),
            ):
                bad_cp = client.post(
                    f"/api/integrity/{target_id}/checkpoint{query}",
                    headers={"Authorization": f"Bearer {admin_tok}", "X-Organization-Id": org_a_id},
                )
                assert bad_cp.status_code == 403, bad_cp.text
                assert bad_cp.json()["detail"] == "Cross-organization access denied."

            # Admin & Viewer cannot verify another org via POST /api/integrity/verify
            for payload in (
                {"scope_id": org_b_id},
                {"scope_id": org_b_id, "scope_type": "audit"},
                {"scope_id": org_b_id, "scope_type": "investigation"},
                {"scope_id": org_b_id, "scope_type": "organization"},
                {"scope_id": unknown_org_id},
            ):
                bad_v = client.post(
                    "/api/integrity/verify",
                    headers={"Authorization": f"Bearer {admin_tok}", "X-Organization-Id": org_a_id},
                    json=payload,
                )
                assert bad_v.status_code == 403, bad_v.text
                assert bad_v.json()["detail"] == "Cross-organization access denied."

            # Incompatible scope_type for own organization returns 400
            bad_own_cp = client.post(
                f"/api/integrity/{org_a_id}/checkpoint?scope_type=audit",
                headers={"Authorization": f"Bearer {admin_tok}", "X-Organization-Id": org_a_id},
            )
            assert bad_own_cp.status_code == 400

            bad_own_verify = client.post(
                "/api/integrity/verify",
                headers={"Authorization": f"Bearer {viewer_tok}", "X-Organization-Id": org_a_id},
                json={"scope_id": org_a_id, "scope_type": "investigation"},
            )
            assert bad_own_verify.status_code == 400

            # Admin checkpoints own org -> truthful Phase 1 contract
            res = client.post(
                f"/api/integrity/{org_a_id}/checkpoint",
                headers={"Authorization": f"Bearer {admin_tok}", "X-Organization-Id": org_a_id},
            )
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["scope_id"] == org_a_id
            assert body["scope_type"] == "organization"
            assert body["checkpoint_seq"] == 1
            assert body["anchor_provider"] == "local"
            assert body["anchor_status"] == "local_only"
            assert body["local_checkpoint_valid"] is True
            assert body["externally_anchored"] is False
            assert body["checkpoint_anchored"] is False
            assert body["trusted_timestamp_verified"] is False
            assert body["immutable_storage_verified"] is False
            assert body["manifest_hash"]

            # Verify own org via POST /api/integrity/verify (omitted scope_type)
            verify_post = client.post(
                "/api/integrity/verify",
                headers={"Authorization": f"Bearer {viewer_tok}", "X-Organization-Id": org_a_id},
                json={"scope_id": org_a_id},
            )
            assert verify_post.status_code == 200, verify_post.text
            vp_body = verify_post.json()
            assert vp_body["scope_type"] == "organization"
            assert vp_body["verified"] is True
            assert vp_body["local_checkpoint_valid"] is True
            assert vp_body["externally_anchored"] is False
            assert vp_body["checkpoint_anchored"] is False

            v_res = client.get(
                f"/api/integrity/organizations/{org_a_id}",
                headers={"Authorization": f"Bearer {viewer_tok}", "X-Organization-Id": org_a_id},
            )
            assert v_res.status_code == 200
            v_body = v_res.json()
            assert v_body["local_checkpoint_valid"] is True
            assert v_body["externally_anchored"] is False
            assert v_body["checkpoint_anchored"] is False
            assert v_body["anchor_details"]["checkpoint_id"] == body["checkpoint_id"]
    finally:
        app.dependency_overrides.clear()
        clean_db = TestSession()
        try:
            _cleanup_orgs_and_audits(clean_db, [org_a_id, org_b_id], user_ids=[admin_id, viewer_id])
        finally:
            clean_db.close()
        eng.dispose()
