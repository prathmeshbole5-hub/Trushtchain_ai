from concurrent.futures import ThreadPoolExecutor
import os
import threading
import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateTable

from app.core.config import settings
from app.database.migrations import run_safe_migrations
from app.database.session import Base, SessionLocal, engine as app_engine
from app.main import app
from app.models.audit import Audit, AuditEvent
from app.models.investigation import Investigation, InvestigationDocument, InvestigationEvent
from app.models.orchestrator import AgentDisagreement
from app.models.phase9 import ConnectorConfig
from app.models.security import IntegrityCheckpoint, Organization, OrganizationEvent
from app.services.connector_service import CONNECTOR_REGISTRY, connector_service
from app.services.decision_trace_service import decision_trace_service
from app.services.demo_service import demo_service
from app.services.integrity_service import GENESIS_HASH, integrity_service
from app.services.investigation_event_service import investigation_event_service
from app.services.investigation_service import investigation_service
from app.services.organization_event_service import organization_event_service


def _resolve_pg_url() -> str | None:
    pg_env = os.environ.get("TEST_POSTGRES_URL")
    if pg_env:
        return pg_env
    if settings.DATABASE_URL.startswith("postgresql"):
        return settings.DATABASE_URL
    if app_engine.dialect.name == "postgresql":
        return str(app_engine.url)
    return None


def _require_disposable_test_postgres_url() -> str:
    """
    Strictly resolves TEST_POSTGRES_URL without ever falling back to DATABASE_URL
    or SQLite, and validates the target database name to prevent accidental execution
    against trustchain_staging or production databases.
    """
    pg_url = os.environ.get("TEST_POSTGRES_URL", "").strip()
    if not pg_url:
        pytest.skip(
            "TEST_POSTGRES_URL is not set; refusing to fall back to DATABASE_URL or SQLite."
        )

    parsed = make_url(pg_url)
    backend_name = parsed.get_backend_name()
    if backend_name != "postgresql":
        raise RuntimeError(
            f"TEST_POSTGRES_URL must use PostgreSQL backend, got '{backend_name}'."
        )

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
            f"Refusing to run PostgreSQL concurrency test against unapproved database '{db_name}'. "
            "TEST_POSTGRES_URL must point strictly to 'trustchain_test_iso'."
        )
    return pg_url


def _make_test_engine(tmp_path, sqlite_name: str):
    """
    Returns (engine, is_postgres). Uses live PostgreSQL when configured via
    TEST_POSTGRES_URL or postgresql DATABASE_URL; falls back to isolated SQLite
    with PRAGMA foreign_keys=ON when running locally without PostgreSQL.
    """
    pg_url = _resolve_pg_url()
    if pg_url:
        eng = create_engine(pg_url, pool_size=15, max_overflow=20, pool_pre_ping=True)
        Base.metadata.create_all(bind=eng)
        run_safe_migrations(eng)
        return eng, True

    db_file = tmp_path / sqlite_name
    eng = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(eng, "connect")
    def _enable_fk(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    Base.metadata.create_all(bind=eng)
    return eng, False


def _register_org(client: TestClient, org_name: str):
    email = f"orgev_{uuid.uuid4().hex[:8]}@trustchain.test"
    res = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Org Events Admin",
            "password": "StrongPassword123!",
            "organization_name": org_name,
        },
    )
    assert res.status_code == 200, res.text
    d = res.json()
    return {
        "email": email,
        "token": d["access_token"],
        "csrf": d["csrf_token"],
        "org_id": d["user"]["organizations"][0]["organization_id"],
    }


def _cleanup_scope_entities(
    db,
    org_ids: list[str] | None = None,
    inv_ids: list[str] | None = None,
    audit_ids: list[str] | None = None,
):
    scope_ids = (org_ids or []) + (inv_ids or []) + (audit_ids or [])
    if scope_ids:
        db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.scope_id.in_(scope_ids)).delete(
            synchronize_session=False
        )
    if inv_ids:
        db.query(Investigation).filter(Investigation.id.in_(inv_ids)).delete(synchronize_session=False)
    if audit_ids:
        db.query(Audit).filter(Audit.id.in_(audit_ids)).delete(synchronize_session=False)
    if org_ids:
        db.query(ConnectorConfig).filter(ConnectorConfig.organization_id.in_(org_ids)).delete(
            synchronize_session=False
        )
        db.query(Organization).filter(Organization.id.in_(org_ids)).delete(synchronize_session=False)
    db.commit()


def test_strict_fk_enforcement_across_all_three_event_scopes(tmp_path):
    """
    Verifies under strict FK enforcement (PostgreSQL 16 or SQLite PRAGMA foreign_keys=ON) that:
      - AuditEvent.audit_id rejects ORG-... and INV-... IDs
      - InvestigationEvent.investigation_id rejects AUD-... and ORG-... IDs
      - OrganizationEvent.organization_id rejects AUD-... and INV-... IDs
      - Unique sequence constraint rejects duplicate (scope_id, sequence_number)
    """
    eng, is_pg = _make_test_engine(tmp_path, "strict_3scopes.db")
    StrictSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    uid = uuid.uuid4().hex[:8].upper()
    org_id = f"ORG-STRICT-{uid}"
    audit_id = f"AUD-STRICT-{uid}"
    inv_id = f"INV-STRICT-{uid}"

    db = StrictSession()
    try:
        org = Organization(id=org_id, name=f"Strict Org {uid}", slug=f"strict-{uid.lower()}")
        audit = Audit(
            id=audit_id,
            organization_id=org.id,
            document_filename="strict.txt",
            file_type="txt",
            file_size=12,
            file_path="strict.txt",
        )
        inv = Investigation(
            id=inv_id,
            organization_id=org.id,
            name=f"Strict Investigation {uid}",
        )
        db.add_all([org, audit, inv])
        db.commit()

        # Cross-scope FK checks
        with pytest.raises(IntegrityError):
            decision_trace_service.record_event(db, org.id, "bad_org_in_audit", "Must fail")
        db.rollback()
        with pytest.raises(IntegrityError):
            decision_trace_service.record_event(db, inv.id, "bad_inv_in_audit", "Must fail")
        db.rollback()

        with pytest.raises(IntegrityError):
            investigation_event_service.record_event(db, audit.id, "bad_aud_in_inv", "Must fail")
        db.rollback()
        with pytest.raises(IntegrityError):
            investigation_event_service.record_event(db, org.id, "bad_org_in_inv", "Must fail")
        db.rollback()

        with pytest.raises(IntegrityError):
            organization_event_service.record_event(db, audit.id, "bad_aud_in_org", "Must fail")
        db.rollback()
        with pytest.raises(IntegrityError):
            organization_event_service.record_event(db, inv.id, "bad_inv_in_org", "Must fail")
        db.rollback()

        # Valid events succeed cleanly in each scope
        ae = decision_trace_service.record_event(db, audit.id, "audit_ok", "Valid audit event")
        ie = investigation_event_service.record_event(db, inv.id, "inv_ok", "Valid inv event")
        oe = organization_event_service.record_event(db, org.id, "org_ok", "Valid org event")
        assert ae.sequence_number == 1 and ae.previous_hash == GENESIS_HASH
        assert ie.sequence_number == 1 and ie.previous_hash == GENESIS_HASH
        assert oe.sequence_number == 1 and oe.previous_hash == GENESIS_HASH

        # Unique (scope_id, sequence_number) enforces no duplicate seq=1
        with pytest.raises(IntegrityError):
            db.add(
                OrganizationEvent(
                    id=str(uuid.uuid4()),
                    organization_id=org.id,
                    event_type="dup_seq",
                    actor="system",
                    message="Duplicate seq",
                    details={},
                    sequence_number=1,
                    payload_hash="a" * 64,
                    previous_hash=GENESIS_HASH,
                    current_hash="b" * 64,
                )
            )
            db.commit()
        db.rollback()
    finally:
        if is_pg:
            _cleanup_scope_entities(db, org_ids=[org_id], inv_ids=[inv_id], audit_ids=[audit_id])
        db.close()
        eng.dispose()


def test_org_workflows_connectors_audit_delete_demo_reset_and_checkpoint_isolation():
    """
    Tests end-to-end APIs:
      - Connector configure & disconnect -> OrganizationEvent (not AuditEvent)
      - DELETE /api/audits/{id} -> OrganizationEvent (document_deleted_retention)
      - Demo reset -> OrganizationEvent (demo_data_reset)
      - GET /api/organizations/{id}/events & /api/integrity/organizations/{id}
      - Cross-tenant 403 isolation & tamper/checkpoint isolation across real domain parents
    """
    with TestClient(app) as client:
        org_a = _register_org(client, f"Org Events A {uuid.uuid4().hex[:6]}")
        org_b = _register_org(client, f"Org Events B {uuid.uuid4().hex[:6]}")
        headers_a = {
            "Authorization": f"Bearer {org_a['token']}",
            "X-Organization-Id": org_a["org_id"],
            "X-CSRF-Token": org_a["csrf"],
        }
        headers_b = {
            "Authorization": f"Bearer {org_b['token']}",
            "X-Organization-Id": org_b["org_id"],
            "X-CSRF-Token": org_b["csrf"],
        }

        # 1. Configure & disconnect connector -> OrganizationEvents
        cfg_res = client.post(
            "/api/connectors/configure",
            headers=headers_a,
            json={
                "connector_type": "enterprise_repo",
                "credentials": {"access_token": "tok-org-test"},
                "scopes": ["repository:read"],
            },
        )
        assert cfg_res.status_code == 200, cfg_res.text
        conn_id = cfg_res.json()["id"]

        disc_res = client.post(f"/api/connectors/{conn_id}/disconnect", headers=headers_a)
        assert disc_res.status_code == 200, disc_res.text

        # 2. Upload audit & delete via DELETE /api/audits/{id} -> OrganizationEvent
        up = client.post(
            "/api/audits/upload",
            headers=headers_a,
            files={"file": ("retire_me.txt", b"Annual compliance control checked.", "text/plain")},
        )
        assert up.status_code == 200, up.text
        audit_id = up.json()["id"]

        del_res = client.delete(f"/api/audits/{audit_id}", headers=headers_a)
        assert del_res.status_code == 200, del_res.text

        # 3. Demo reset -> OrganizationEvent
        db = SessionLocal()
        try:
            reset_res = demo_service.reset_demo_data(db, org_a["org_id"], org_a["email"])
            assert reset_res["reset"] is True
            assert db.query(AuditEvent).filter(AuditEvent.audit_id == org_a["org_id"]).count() == 0
        finally:
            db.close()

        # 4. List org events & verify org integrity chain
        ev_res = client.get(f"/api/organizations/{org_a['org_id']}/events", headers=headers_a)
        assert ev_res.status_code == 200, ev_res.text
        ev_types = [e["event_type"] for e in ev_res.json()]
        assert ev_types == [
            "connector_configured",
            "connector_revoked",
            "document_deleted_retention",
            "demo_data_reset",
        ]

        # Cross-tenant org events denied
        assert client.get(f"/api/organizations/{org_a['org_id']}/events", headers=headers_b).status_code == 403
        assert client.get(f"/api/integrity/organizations/{org_a['org_id']}", headers=headers_b).status_code == 403

        # Verify org chain & anchor organization checkpoint
        v_org = client.get(f"/api/integrity/organizations/{org_a['org_id']}", headers=headers_a)
        assert v_org.status_code == 200
        assert v_org.json()["verified"] is True
        assert v_org.json()["scope_type"] == "organization"
        assert v_org.json()["events_checked"] == 4

        cp_org = client.post(f"/api/integrity/{org_a['org_id']}/checkpoint", headers=headers_a)
        assert cp_org.status_code == 200, cp_org.text
        assert cp_org.json()["scope_type"] == "organization"

        v_org_anchored = client.get(f"/api/integrity/organizations/{org_a['org_id']}", headers=headers_a)
        assert v_org_anchored.json()["local_checkpoint_valid"] is True
        assert v_org_anchored.json()["externally_anchored"] is False
        assert v_org_anchored.json()["checkpoint_anchored"] is False

        # 5. Cross-scope checkpoint & chain isolation using real parent Audit, Investigation, and Organization
        up_iso = client.post(
            "/api/audits/upload",
            headers=headers_a,
            files={"file": ("iso_scope_audit.txt", b"ISO cross-scope verification audit.", "text/plain")},
        )
        assert up_iso.status_code == 200, up_iso.text
        iso_audit_id = up_iso.json()["id"]

        inv_iso = client.post(
            "/api/investigations",
            headers=headers_a,
            json={"name": f"ISO Scope Inv {uuid.uuid4().hex[:6]}", "description": "Scope isolation check"},
        )
        assert inv_iso.status_code == 200, inv_iso.text
        iso_inv_id = inv_iso.json()["id"]

        cp_aud_res = client.post(f"/api/integrity/{iso_audit_id}/checkpoint", headers=headers_a)
        assert cp_aud_res.status_code == 200, cp_aud_res.text
        assert cp_aud_res.json()["scope_type"] == "audit"

        cp_inv_res = client.post(f"/api/integrity/{iso_inv_id}/checkpoint", headers=headers_a)
        assert cp_inv_res.status_code == 200, cp_inv_res.text
        assert cp_inv_res.json()["scope_type"] == "investigation"

        db = SessionLocal()
        try:
            # Each real entity verifies & anchors strictly under its own scope
            aud_chk = integrity_service.verify_audit_chain(db, iso_audit_id)
            inv_chk = integrity_service.verify_investigation_chain(db, iso_inv_id)
            org_chk = integrity_service.verify_organization_chain(db, org_a["org_id"])
            assert aud_chk["verified"] is True and aud_chk["local_checkpoint_valid"] is True and aud_chk["checkpoint_anchored"] is False
            assert inv_chk["verified"] is True and inv_chk["local_checkpoint_valid"] is True and inv_chk["checkpoint_anchored"] is False
            assert org_chk["verified"] is True and org_chk["local_checkpoint_valid"] is True and org_chk["checkpoint_anchored"] is False

            # Verify zero cross-scope leakage when querying other scopes with an entity's ID
            assert integrity_service.verify_investigation_chain(db, iso_audit_id)["events_checked"] == 0
            assert integrity_service.verify_organization_chain(db, iso_audit_id)["events_checked"] == 0
            assert integrity_service.verify_audit_chain(db, iso_inv_id)["events_checked"] == 0
            assert integrity_service.verify_organization_chain(db, iso_inv_id)["events_checked"] == 0
            assert integrity_service.verify_audit_chain(db, org_a["org_id"])["events_checked"] == 0
            assert integrity_service.verify_investigation_chain(db, org_a["org_id"])["events_checked"] == 0

            # Verify checkpoint HMAC signatures are domain-separated across all 3 scope_types
            sig_a = integrity_service._checkpoint_signature("id-check", "audit", 1, GENESIS_HASH)
            sig_i = integrity_service._checkpoint_signature("id-check", "investigation", 1, GENESIS_HASH)
            sig_o = integrity_service._checkpoint_signature("id-check", "organization", 1, GENESIS_HASH)
            assert len({sig_a, sig_i, sig_o}) == 3

            # Verify persisted checkpoints have distinct scope_type values for real entities
            cp_rows = (
                db.query(IntegrityCheckpoint)
                .filter(IntegrityCheckpoint.scope_id.in_([iso_audit_id, iso_inv_id, org_a["org_id"]]))
                .all()
            )
            assert {(c.scope_id, c.scope_type) for c in cp_rows} >= {
                (iso_audit_id, "audit"),
                (iso_inv_id, "investigation"),
                (org_a["org_id"], "organization"),
            }
        finally:
            db.close()


def test_concurrent_same_scope_and_multi_scope_event_writes(tmp_path):
    """
    Tests against live PostgreSQL (SELECT FOR UPDATE + UniqueConstraint) or SQLite:
      1. Concurrent threads writing to the SAME audit, SAME investigation, and SAME org
         never produce duplicate sequence numbers or corrupt hash chains.
      2. Concurrent threads writing across DIFFERENT scopes execute cleanly without deadlocks.
    """
    eng, is_pg = _make_test_engine(tmp_path, "concurrent_events.db")
    PoolSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    uid = uuid.uuid4().hex[:8].upper()
    org1_id, org2_id = f"ORG-C1-{uid}", f"ORG-C2-{uid}"
    aud1_id, aud2_id = f"AUD-C1-{uid}", f"AUD-C2-{uid}"
    inv1_id, inv2_id = f"INV-C1-{uid}", f"INV-C2-{uid}"

    db = PoolSession()
    try:
        org1 = Organization(id=org1_id, name=f"Conc 1 {uid}", slug=f"conc-1-{uid.lower()}")
        org2 = Organization(id=org2_id, name=f"Conc 2 {uid}", slug=f"conc-2-{uid.lower()}")
        aud1 = Audit(id=aud1_id, organization_id=org1.id, document_filename="a1.txt", file_type="txt", file_size=5, file_path="a1.txt")
        aud2 = Audit(id=aud2_id, organization_id=org2.id, document_filename="a2.txt", file_type="txt", file_size=5, file_path="a2.txt")
        inv1 = Investigation(id=inv1_id, organization_id=org1.id, name=f"Inv 1 {uid}")
        inv2 = Investigation(id=inv2_id, organization_id=org2.id, name=f"Inv 2 {uid}")
        db.add_all([org1, org2, aud1, aud2, inv1, inv2])
        db.commit()
    finally:
        db.close()

    def write_audit(aid: str, idx: int):
        s = PoolSession()
        try:
            decision_trace_service.record_event(s, aid, "tick", f"audit tick {idx}")
        finally:
            s.close()

    def write_inv(iid: str, idx: int):
        s = PoolSession()
        try:
            investigation_event_service.record_event(s, iid, "tick", f"inv tick {idx}")
        finally:
            s.close()

    def write_org(oid: str, idx: int):
        s = PoolSession()
        try:
            organization_event_service.record_event(s, oid, "tick", f"org tick {idx}")
        finally:
            s.close()

    try:
        with ThreadPoolExecutor(max_workers=12) as pool:
            futures = []
            for i in range(10):
                futures.append(pool.submit(write_audit, aud1_id, i))
                futures.append(pool.submit(write_inv, inv1_id, i))
                futures.append(pool.submit(write_org, org1_id, i))
            for j in range(4):
                futures.append(pool.submit(write_audit, aud2_id, j))
                futures.append(pool.submit(write_inv, inv2_id, j))
                futures.append(pool.submit(write_org, org2_id, j))
            for f in futures:
                f.result()

        verify_db = PoolSession()
        try:
            for sid, expected_cnt, fn in [
                (aud1_id, 10, integrity_service.verify_audit_chain),
                (aud2_id, 4, integrity_service.verify_audit_chain),
                (inv1_id, 10, integrity_service.verify_investigation_chain),
                (inv2_id, 4, integrity_service.verify_investigation_chain),
                (org1_id, 10, integrity_service.verify_organization_chain),
                (org2_id, 4, integrity_service.verify_organization_chain),
            ]:
                res = fn(verify_db, sid)
                assert res["verified"] is True, f"{sid} failed: {res}"
                assert res["events_checked"] == expected_cnt
        finally:
            verify_db.close()
    finally:
        if is_pg:
            clean_db = PoolSession()
            try:
                _cleanup_scope_entities(
                    clean_db,
                    org_ids=[org1_id, org2_id],
                    inv_ids=[inv1_id, inv2_id],
                    audit_ids=[aud1_id, aud2_id],
                )
            finally:
                clean_db.close()
        eng.dispose()


def test_barrier_synchronized_org_event_and_connector_concurrency():
    """
    Deterministic PostgreSQL concurrency regression test using threading.Barrier:
      - Requires TEST_POSTGRES_URL targeting a disposable test DB (never DATABASE_URL/staging).
      - Synchronizes 12 real PostgreSQL worker sessions simultaneously at a barrier:
          * 5 ConnectorService.configure_connector calls (commit=False inside lock_scope_for_events),
            each using a distinct connector_type from CONNECTOR_REGISTRY to avoid non-unique upsert races.
          * 7 OrganizationEventService.record_event calls (commit=True).
      - Verifies zero exceptions, contiguous sequences 1..12, zero duplicates, unbroken prev->curr
        hash links from GENESIS_HASH, and complete verify_organization_chain verification.
    """
    pg_url = _require_disposable_test_postgres_url()
    connector_types = list(CONNECTOR_REGISTRY.keys())
    direct_worker_count = 7
    total_workers = len(connector_types) + direct_worker_count

    eng = create_engine(
        pg_url,
        pool_size=total_workers + 4,
        max_overflow=8,
        pool_pre_ping=True,
    )
    assert eng.dialect.name == "postgresql"

    uid = uuid.uuid4().hex[:8].upper()
    org_id = f"ORG-BARR-{uid}"
    seed_created = False

    try:
        with eng.connect() as conn:
            current_db = conn.execute(text("SELECT current_database()")).scalar_one()
            lower_curr = (current_db or "").lower()
            assert current_db and "staging" not in lower_curr and "prod" not in lower_curr
            assert lower_curr not in {"trustchain", "postgres", "template0", "template1"}
            assert lower_curr == "trustchain_test_iso"

        Base.metadata.create_all(bind=eng)
        run_safe_migrations(eng)

        WorkerSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)

        seed_db = WorkerSession()
        try:
            seed_db.add(
                Organization(
                    id=org_id,
                    name=f"Barrier Concurrency Org {uid}",
                    slug=f"barrier-org-{uid.lower()}",
                )
            )
            seed_db.commit()
            seed_created = True
        finally:
            seed_db.close()

        barrier = threading.Barrier(total_workers, timeout=15)

        def run_connector_worker(ctype: str, idx: int) -> str:
            s = WorkerSession()
            try:
                barrier.wait()
                cfg = connector_service.configure_connector(
                    db=s,
                    organization_id=org_id,
                    connector_type=ctype,
                    actor_email=f"conn-worker-{idx}@trustchain.test",
                    scopes=["read"],
                    credentials_payload=None,
                    config_json={"barrier_worker": idx, "connector_type": ctype},
                )
                return cfg.id
            finally:
                s.close()

        def run_direct_event_worker(idx: int) -> str:
            s = WorkerSession()
            try:
                barrier.wait()
                ev = organization_event_service.record_event(
                    db=s,
                    organization_id=org_id,
                    event_type="barrier_direct_event",
                    message=f"Deterministic barrier write {idx}",
                    actor=f"direct-worker-{idx}@trustchain.test",
                    details={"worker_index": idx},
                    commit=True,
                )
                return ev.id
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=total_workers) as pool:
            futures = []
            for idx, ctype in enumerate(connector_types):
                futures.append(pool.submit(run_connector_worker, ctype, idx))
            for idx in range(direct_worker_count):
                futures.append(pool.submit(run_direct_event_worker, idx))

            results = [f.result() for f in futures]
            assert len(results) == total_workers

        verify_db = WorkerSession()
        try:
            events = (
                verify_db.query(OrganizationEvent)
                .filter(OrganizationEvent.organization_id == org_id)
                .order_by(OrganizationEvent.sequence_number.asc())
                .all()
            )
            assert len(events) == total_workers

            seqs = [e.sequence_number for e in events]
            assert len(seqs) == len(set(seqs)), f"Duplicate sequences found: {seqs}"
            assert seqs == list(range(1, total_workers + 1))

            expected_prev = GENESIS_HASH
            for ev in events:
                assert ev.previous_hash == expected_prev
                expected_prev = ev.current_hash

            assert sum(1 for e in events if e.event_type == "connector_configured") == len(connector_types)
            assert sum(1 for e in events if e.event_type == "barrier_direct_event") == direct_worker_count

            connectors = (
                verify_db.query(ConnectorConfig)
                .filter(ConnectorConfig.organization_id == org_id)
                .all()
            )
            assert len(connectors) == len(connector_types)
            assert {c.connector_type for c in connectors} == set(connector_types)

            chain_res = integrity_service.verify_organization_chain(verify_db, org_id)
            assert chain_res["verified"] is True, chain_res
            assert chain_res["status"] == "verified"
            assert chain_res["events_checked"] == total_workers
            assert chain_res["head_hash"] == events[-1].current_hash
        finally:
            verify_db.close()
    finally:
        if seed_created:
            clean_db = sessionmaker(autocommit=False, autoflush=False, bind=eng)()
            try:
                _cleanup_scope_entities(clean_db, org_ids=[org_id])
            finally:
                clean_db.close()
        eng.dispose()


def test_atomic_rollback_across_org_and_investigation_workflows(tmp_path, monkeypatch):
    """
    Ensures failing event recording rolls back business-state mutations cleanly in:
      - connector_service.configure_connector
      - demo_service.reset_demo_data
      - investigation_service.add_document (also cleans written file)
    """
    eng, is_pg = _make_test_engine(tmp_path, "rollback.db")
    StrictSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    uid = uuid.uuid4().hex[:8].upper()
    org_id = f"ORG-RB-{uid}"
    inv_id = f"INV-RB-{uid}"
    demo_audit_id = f"AUD-DEMO-{uid}"

    settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    demo_keep_path = tmp_path / f"demo_keep_{uid}.txt"
    demo_keep_path.write_text("demo")

    db = StrictSession()
    try:
        org = Organization(id=org_id, name=f"RB Org {uid}", slug=f"rb-org-{uid.lower()}")
        inv = Investigation(id=inv_id, organization_id=org.id, name=f"RB Inv {uid}")
        demo_audit = Audit(
            id=demo_audit_id,
            organization_id=org.id,
            document_filename=f"SYNTHETIC_DEMO_doc_{uid}.txt",
            file_type="txt",
            file_size=4,
            file_path=str(demo_keep_path),
        )
        db.add_all([org, inv, demo_audit])
        db.commit()

        def _fail_org(*args, **kwargs):
            raise RuntimeError("Org event write boom")

        monkeypatch.setattr(organization_event_service, "record_event", _fail_org)

        with pytest.raises(RuntimeError, match="Org event write boom"):
            connector_service.configure_connector(
                db=db,
                organization_id=org.id,
                connector_type="enterprise_repo",
                actor_email="a@b.c",
                scopes=["repository:read"],
                credentials_payload={"access_token": "tok"},
            )
        assert db.query(ConnectorConfig).filter(ConnectorConfig.organization_id == org.id).count() == 0

        with pytest.raises(RuntimeError, match="Org event write boom"):
            demo_service.reset_demo_data(db, org.id, "a@b.c")
        assert db.query(Audit).filter(Audit.id == demo_audit_id).count() == 1
        assert demo_keep_path.exists()

        def _fail_inv(*args, **kwargs):
            raise RuntimeError("Inv event write boom")

        monkeypatch.setattr(investigation_event_service, "record_event", _fail_inv)
        audits_before = db.query(Audit).count()
        with pytest.raises(RuntimeError, match="Inv event write boom"):
            investigation_service.add_document(db, inv, "rb.txt", b"hello rollback")
        assert db.query(InvestigationDocument).filter(InvestigationDocument.investigation_id == inv.id).count() == 0
        assert db.query(Audit).count() == audits_before
    finally:
        if is_pg:
            db.rollback()
            _cleanup_scope_entities(db, org_ids=[org_id], inv_ids=[inv_id], audit_ids=[demo_audit_id])
        db.close()
        eng.dispose()


def test_organization_events_migration_idempotency_and_postgres_ddl(tmp_path):
    """
    Tests PostgreSQL DDL compilation (including unique constraints) and idempotent
    migration on a legacy schema missing organization_events & unique seq indexes.
    Runs inside an isolated temporary PostgreSQL schema when PostgreSQL is active,
    or isolated temporary SQLite DB locally.
    """
    ddl_org = str(CreateTable(OrganizationEvent.__table__).compile(dialect=postgresql.dialect()))
    assert "FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE" in ddl_org
    assert "CONSTRAINT uq_org_events_org_seq UNIQUE (organization_id, sequence_number)" in ddl_org

    ddl_aud = str(CreateTable(AuditEvent.__table__).compile(dialect=postgresql.dialect()))
    assert "CONSTRAINT uq_audit_events_audit_seq UNIQUE (audit_id, sequence_number)" in ddl_aud

    ddl_inv = str(CreateTable(InvestigationEvent.__table__).compile(dialect=postgresql.dialect()))
    assert "CONSTRAINT uq_investigation_events_inv_seq UNIQUE (investigation_id, sequence_number)" in ddl_inv

    pg_url = _resolve_pg_url()
    if pg_url:
        schema_name = f"mig_test_{uuid.uuid4().hex[:8]}"
        root_eng = create_engine(pg_url, pool_pre_ping=True)
        with root_eng.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {schema_name}"))

        eng = create_engine(pg_url, pool_pre_ping=True)

        @event.listens_for(eng, "connect")
        def _set_schema(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute(f"SET search_path TO {schema_name}")
            cur.close()
            dbapi_conn.commit()
    else:
        schema_name = None
        root_eng = None
        legacy_db = tmp_path / "legacy_org_mig.db"
        eng = create_engine(f"sqlite:///{legacy_db}", connect_args={"check_same_thread": False})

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
                    "CREATE TABLE audits (id VARCHAR(36) PRIMARY KEY, document_filename VARCHAR(512) NOT NULL, "
                    "file_type VARCHAR(32) NOT NULL, file_size INTEGER NOT NULL DEFAULT 0, "
                    "file_path VARCHAR(1024) NOT NULL, upload_timestamp TIMESTAMP NOT NULL, "
                    "processing_status VARCHAR(32) NOT NULL DEFAULT 'queued', "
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
                    "details JSON, timestamp TIMESTAMP NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE integrity_checkpoints (id VARCHAR(64) PRIMARY KEY, scope_id VARCHAR(36) NOT NULL, "
                    "event_count INTEGER NOT NULL, head_hash VARCHAR(64) NOT NULL, signature VARCHAR(128) NOT NULL, "
                    "created_at TIMESTAMP NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO organizations (id, name, slug, created_at) "
                    "VALUES ('ORG-KEEP01', 'Keep Org', 'keep-org', CURRENT_TIMESTAMP)"
                )
            )

        run_safe_migrations(eng)
        run_safe_migrations(eng)

        insp = inspect(eng)
        assert insp.has_table("organization_events")
        assert insp.has_table("investigation_events")
        aud_idxs = {i["name"] for i in insp.get_indexes("audit_events")}
        assert "uq_audit_events_audit_seq" in aud_idxs

        with eng.connect() as conn:
            kept = conn.execute(text("SELECT id FROM organizations WHERE id = 'ORG-KEEP01'")).fetchone()
            assert kept is not None
    finally:
        eng.dispose()
        if root_eng is not None and schema_name is not None:
            with root_eng.begin() as conn:
                conn.execute(text(f"DROP SCHEMA IF EXISTS {schema_name} CASCADE"))
            root_eng.dispose()
