from concurrent.futures import ThreadPoolExecutor
import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateTable

from app.database.migrations import run_safe_migrations
from app.database.session import Base, SessionLocal
from app.main import app
from app.models.audit import Audit, AuditEvent
from app.models.investigation import Investigation, InvestigationDocument, InvestigationEvent
from app.models.orchestrator import AgentDisagreement
from app.models.phase9 import ConnectorConfig
from app.models.security import IntegrityCheckpoint, Organization, OrganizationEvent
from app.services.connector_service import connector_service
from app.services.decision_trace_service import decision_trace_service
from app.services.demo_service import demo_service
from app.services.integrity_service import GENESIS_HASH, integrity_service
from app.services.investigation_event_service import investigation_event_service
from app.services.investigation_service import investigation_service
from app.services.organization_event_service import organization_event_service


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


def _make_strict_sqlite_engine(db_file):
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
    return eng


def test_strict_fk_enforcement_across_all_three_event_scopes(tmp_path):
    """
    Verifies under PRAGMA foreign_keys=ON that:
      - AuditEvent.audit_id rejects ORG-... and INV-... IDs
      - InvestigationEvent.investigation_id rejects AUD-... and ORG-... IDs
      - OrganizationEvent.organization_id rejects AUD-... and INV-... IDs
      - Unique sequence constraint rejects duplicate (scope_id, sequence_number)
    """
    eng = _make_strict_sqlite_engine(tmp_path / "strict_3scopes.db")
    StrictSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    db = StrictSession()
    try:
        org = Organization(id="ORG-STRICT01", name="Strict Org", slug=f"strict-{uuid.uuid4().hex[:6]}")
        audit = Audit(
            id="AUD-STRICT01",
            organization_id=org.id,
            document_filename="strict.txt",
            file_type="txt",
            file_size=12,
            file_path="strict.txt",
        )
        inv = Investigation(
            id="INV-STRICT01",
            organization_id=org.id,
            name="Strict Investigation",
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
        db.close()
        eng.dispose()


def test_org_workflows_connectors_audit_delete_demo_reset_and_checkpoint_isolation():
    """
    Tests end-to-end APIs:
      - Connector configure & disconnect -> OrganizationEvent (not AuditEvent)
      - DELETE /api/audits/{id} -> OrganizationEvent (document_deleted_retention)
      - Demo reset -> OrganizationEvent (demo_data_reset)
      - GET /api/organizations/{id}/events & /api/integrity/organizations/{id}
      - Cross-tenant 403 isolation & tamper isolation across scopes & checkpoints
    """
    with TestClient(app) as client:
        org_a = _register_org(client, "Org Events A")
        org_b = _register_org(client, "Org Events B")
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

        # Verify chain & anchor organization checkpoint
        v_org = client.get(f"/api/integrity/organizations/{org_a['org_id']}", headers=headers_a)
        assert v_org.status_code == 200
        assert v_org.json()["verified"] is True
        assert v_org.json()["scope_type"] == "organization"
        assert v_org.json()["events_checked"] == 4

        cp_org = client.post(f"/api/integrity/{org_a['org_id']}/checkpoint", headers=headers_a)
        assert cp_org.status_code == 200, cp_org.text
        assert cp_org.json()["scope_type"] == "organization"

        v_org_anchored = client.get(f"/api/integrity/organizations/{org_a['org_id']}", headers=headers_a)
        assert v_org_anchored.json()["checkpoint_anchored"] is True

        # Cross-scope checkpoint isolation with colliding synthetic identifier across all 3 scope_types
        db = SessionLocal()
        try:
            shared_id = f"SHARED-{uuid.uuid4().hex[:6]}"
            decision_trace_service.record_event(db, shared_id, "aud_ev", "audit")
            investigation_event_service.record_event(db, shared_id, "inv_ev", "inv")
            organization_event_service.record_event(db, shared_id, "org_ev", "org")

            cp_a = integrity_service.create_checkpoint(db, shared_id, scope_type="audit")
            cp_i = integrity_service.create_checkpoint(db, shared_id, scope_type="investigation")
            cp_o = integrity_service.create_checkpoint(db, shared_id, scope_type="organization")
            assert cp_a and cp_i and cp_o
            assert cp_a.scope_type == "audit"
            assert cp_i.scope_type == "investigation"
            assert cp_o.scope_type == "organization"
            assert len({cp_a.signature, cp_i.signature, cp_o.signature}) == 3

            assert integrity_service.verify_audit_chain(db, shared_id)["checkpoint_anchored"] is True
            assert integrity_service.verify_investigation_chain(db, shared_id)["checkpoint_anchored"] is True
            assert integrity_service.verify_organization_chain(db, shared_id)["checkpoint_anchored"] is True
        finally:
            db.close()


def test_concurrent_same_scope_and_multi_scope_event_writes(tmp_path):
    """
    Tests:
      1. Concurrent threads writing to the SAME audit, SAME investigation, and SAME org
         never produce duplicate sequence numbers or corrupt hash chains.
      2. Concurrent threads writing across DIFFERENT scopes execute cleanly without deadlocks.
    """
    eng = _make_strict_sqlite_engine(tmp_path / "concurrent_events.db")
    PoolSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    db = PoolSession()
    try:
        org1 = Organization(id="ORG-CONC01", name="Conc 1", slug="conc-1")
        org2 = Organization(id="ORG-CONC02", name="Conc 2", slug="conc-2")
        aud1 = Audit(id="AUD-CONC01", organization_id=org1.id, document_filename="a1.txt", file_type="txt", file_size=5, file_path="a1.txt")
        aud2 = Audit(id="AUD-CONC02", organization_id=org2.id, document_filename="a2.txt", file_type="txt", file_size=5, file_path="a2.txt")
        inv1 = Investigation(id="INV-CONC01", organization_id=org1.id, name="Inv 1")
        inv2 = Investigation(id="INV-CONC02", organization_id=org2.id, name="Inv 2")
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

    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = []
        for i in range(10):
            futures.append(pool.submit(write_audit, "AUD-CONC01", i))
            futures.append(pool.submit(write_inv, "INV-CONC01", i))
            futures.append(pool.submit(write_org, "ORG-CONC01", i))
        for j in range(4):
            futures.append(pool.submit(write_audit, "AUD-CONC02", j))
            futures.append(pool.submit(write_inv, "INV-CONC02", j))
            futures.append(pool.submit(write_org, "ORG-CONC02", j))
        for f in futures:
            f.result()

    verify_db = PoolSession()
    try:
        for sid, expected_cnt, fn in [
            ("AUD-CONC01", 10, integrity_service.verify_audit_chain),
            ("AUD-CONC02", 4, integrity_service.verify_audit_chain),
            ("INV-CONC01", 10, integrity_service.verify_investigation_chain),
            ("INV-CONC02", 4, integrity_service.verify_investigation_chain),
            ("ORG-CONC01", 10, integrity_service.verify_organization_chain),
            ("ORG-CONC02", 4, integrity_service.verify_organization_chain),
        ]:
            res = fn(verify_db, sid)
            assert res["verified"] is True, f"{sid} failed: {res}"
            assert res["events_checked"] == expected_cnt
    finally:
        verify_db.close()
        eng.dispose()


def test_atomic_rollback_across_org_and_investigation_workflows(tmp_path, monkeypatch):
    """
    Ensures failing event recording rolls back business-state mutations cleanly in:
      - connector_service.configure_connector
      - demo_service.reset_demo_data
      - investigation_service.add_document (also cleans written file)
    """
    eng = _make_strict_sqlite_engine(tmp_path / "rollback.db")
    StrictSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    db = StrictSession()
    try:
        org = Organization(id="ORG-RB01", name="RB Org", slug="rb-org")
        inv = Investigation(id="INV-RB01", organization_id=org.id, name="RB Inv")
        demo_audit = Audit(
            id="AUD-DEMO01",
            organization_id=org.id,
            document_filename="SYNTHETIC_DEMO_doc.txt",
            file_type="txt",
            file_size=5,
            file_path=str(tmp_path / "demo_keep.txt"),
        )
        (tmp_path / "demo_keep.txt").write_text("demo")
        db.add_all([org, inv, demo_audit])
        db.commit()

        # Simulate OrganizationEventService failure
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
        # Demo audit DB row & file must STILL exist because DB commit rolled back before storage delete
        assert db.query(Audit).filter(Audit.id == "AUD-DEMO01").count() == 1
        assert (tmp_path / "demo_keep.txt").exists()

        # Simulate InvestigationEventService failure on add_document
        def _fail_inv(*args, **kwargs):
            raise RuntimeError("Inv event write boom")

        monkeypatch.setattr(investigation_event_service, "record_event", _fail_inv)
        audits_before = db.query(Audit).count()
        with pytest.raises(RuntimeError, match="Inv event write boom"):
            investigation_service.add_document(db, inv, "rb.txt", b"hello rollback")
        assert db.query(InvestigationDocument).filter(InvestigationDocument.investigation_id == inv.id).count() == 0
        assert db.query(Audit).count() == audits_before
    finally:
        db.close()
        eng.dispose()


def test_organization_events_migration_idempotency_and_postgres_ddl(tmp_path):
    """
    Tests PostgreSQL DDL compilation (including unique constraints) and idempotent
    migration on a legacy SQLite DB missing organization_events & unique seq indexes.
    """
    ddl_org = str(CreateTable(OrganizationEvent.__table__).compile(dialect=postgresql.dialect()))
    assert "FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE" in ddl_org
    assert "CONSTRAINT uq_org_events_org_seq UNIQUE (organization_id, sequence_number)" in ddl_org

    ddl_aud = str(CreateTable(AuditEvent.__table__).compile(dialect=postgresql.dialect()))
    assert "CONSTRAINT uq_audit_events_audit_seq UNIQUE (audit_id, sequence_number)" in ddl_aud

    ddl_inv = str(CreateTable(InvestigationEvent.__table__).compile(dialect=postgresql.dialect()))
    assert "CONSTRAINT uq_investigation_events_inv_seq UNIQUE (investigation_id, sequence_number)" in ddl_inv

    legacy_db = tmp_path / "legacy_org_mig.db"
    eng = create_engine(f"sqlite:///{legacy_db}", connect_args={"check_same_thread": False})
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
    eng.dispose()
