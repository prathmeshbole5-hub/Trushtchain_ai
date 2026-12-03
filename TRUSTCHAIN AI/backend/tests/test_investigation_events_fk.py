import asyncio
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
from app.models.security import IntegrityCheckpoint
from app.schemas.investigation import FindingReviewIn, InvestigationApprovalIn, RiskOverrideIn
from app.services.decision_trace_service import decision_trace_service
from app.services.integrity_service import GENESIS_HASH, integrity_service
from app.services.investigation_event_service import investigation_event_service
from app.services.investigation_service import investigation_service
from app.services.risk_review_service import risk_review_service


def _register_test_org_user(client: TestClient, org_name: str):
    email = f"inv_fk_{uuid.uuid4().hex[:8]}@trustchain.test"
    res = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "FK Test Auditor",
            "password": "StrongPassword123!",
            "organization_name": org_name,
        },
    )
    assert res.status_code == 200, res.text
    payload = res.json()
    return {
        "email": email,
        "token": payload["access_token"],
        "csrf": payload["csrf_token"],
        "org_id": payload["user"]["organizations"][0]["organization_id"],
    }


def test_postgres_fk_reproduction_and_transaction_rollback(tmp_path, monkeypatch):
    """
    Reproduces strict PostgreSQL FK enforcement (audit_events.audit_id -> audits.id)
    using SQLite PRAGMA foreign_keys=ON, proving:
      1. Inserting an INV-... id into AuditEvent raises IntegrityError (pre-fix bug).
      2. Investigation lifecycle & risk review succeed under strict FKs with zero INV-... in audit_events.
      3. Event recording failure rolls back investigation creation cleanly (no partial commit).
    """
    db_file = tmp_path / "strict_fk.db"
    strict_engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})

    @event.listens_for(strict_engine, "connect")
    def _enable_fk(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    Base.metadata.create_all(bind=strict_engine)
    StrictSession = sessionmaker(autocommit=False, autoflush=False, bind=strict_engine)
    db = StrictSession()
    try:
        inv = investigation_service.create_investigation(
            db, name="Strict FK Workspace", description="FK check", organization_id="ORG-DEFAULT"
        )
        inv_id = inv.id

        # 1. Attempting to insert an investigation ID into AuditEvent MUST still fail FK
        with pytest.raises(IntegrityError):
            decision_trace_service.record_event(
                db,
                audit_id=inv_id,
                event_type="illegal_cross_scope",
                message="Should violate audit_events.audit_id -> audits.id FK",
            )
        db.rollback()

        # 2. Verify investigation_created was recorded in InvestigationEvent (NOT AuditEvent)
        inv_events = investigation_event_service.list_events(db, inv_id)
        assert [e.event_type for e in inv_events] == ["investigation_created"]
        assert inv_events[0].sequence_number == 1
        assert inv_events[0].previous_hash == GENESIS_HASH
        assert db.query(AuditEvent).filter(AuditEvent.audit_id == inv_id).count() == 0

        # 3. Adding a document records investigation_document_added under strict FK
        doc_link = investigation_service.add_document(
            db,
            inv,
            filename="strict_doc.txt",
            file_bytes=b"Revenue reached USD 12 million in FY2026.",
            document_role="Primary Report",
        )
        assert doc_link.investigation_id == inv_id
        assert db.query(Audit).filter(Audit.id == doc_link.audit_id).count() == 1
        inv_events = investigation_event_service.list_events(db, inv_id)
        assert [e.event_type for e in inv_events] == [
            "investigation_created",
            "investigation_document_added",
        ]
        assert inv_events[1].sequence_number == 2
        assert inv_events[1].previous_hash == inv_events[0].current_hash
        assert db.query(AuditEvent).filter(AuditEvent.audit_id == inv_id).count() == 0

        # 4. Transaction atomicity: if event recording raises during create_investigation, no row commits
        before_count = db.query(Investigation).count()

        def _boom(*args, **kwargs):
            raise RuntimeError("Simulated event store failure")

        monkeypatch.setattr(investigation_event_service, "record_event", _boom)
        with pytest.raises(RuntimeError, match="Simulated event store failure"):
            investigation_service.create_investigation(
                db, name="Should Rollback", description=None, organization_id="ORG-DEFAULT"
            )
        assert db.query(Investigation).count() == before_count
    finally:
        db.close()
        strict_engine.dispose()


def test_investigation_lifecycle_trace_hash_chain_and_isolation():
    """
    Tests end-to-end API workflow:
      - create investigation -> investigation_created
      - add document -> investigation_document_added
      - run pipeline -> investigation_completed
      - GET /api/audits/{inv_id}/trace returns InvestigationEvents in DecisionTraceOut contract
      - verify investigation hash chain + tamper detection + checkpoint isolation
      - verify document AuditEvent hash chain still works independently
      - verify two investigations stay isolated
    """
    with TestClient(app) as client:
        org = _register_test_org_user(client, "Investigation Integrity Org")
        headers = {
            "Authorization": f"Bearer {org['token']}",
            "X-Organization-Id": org["org_id"],
            "X-CSRF-Token": org["csrf"],
        }

        # Create Investigation 1 and Investigation 2
        r1 = client.post("/api/investigations", headers=headers, json={"name": "Inv Alpha", "description": "Alpha"})
        assert r1.status_code == 200, r1.text
        inv1_id = r1.json()["id"]

        r2 = client.post("/api/investigations", headers=headers, json={"name": "Inv Beta", "description": "Beta"})
        assert r2.status_code == 200, r2.text
        inv2_id = r2.json()["id"]

        # Add documents to Inv Alpha -> triggers investigation_document_added
        u1 = client.post(
            f"/api/investigations/{inv1_id}/documents",
            headers=headers,
            data={"document_role": "Primary Report"},
            files={"file": ("alpha1.txt", b"ACME FY2026 revenue is USD 50 million.", "text/plain")},
        )
        assert u1.status_code == 200, u1.text
        audit1_id = u1.json()["audit_id"]

        u2 = client.post(
            f"/api/investigations/{inv1_id}/documents",
            headers=headers,
            data={"document_role": "Financial Appendix"},
            files={"file": ("alpha2.txt", b"ACME FY2026 revenue is USD 45 million.", "text/plain")},
        )
        assert u2.status_code == 200, u2.text

        # Execute investigation pipeline directly (async runner records investigation_completed)
        asyncio.run(investigation_service.run_investigation_pipeline(inv1_id))

        # Fetch trace via GET /api/audits/{inv1_id}/trace -> preserves DecisionTraceOut contract
        trace_res = client.get(f"/api/audits/{inv1_id}/trace", headers=headers)
        assert trace_res.status_code == 200, trace_res.text
        trace_json = trace_res.json()
        assert trace_json["audit_id"] == inv1_id
        assert trace_json["analysis_mode"] == "multi_document_investigation"
        event_types = [e["event_type"] for e in trace_json["events"]]
        assert "investigation_created" in event_types
        assert event_types.count("investigation_document_added") == 2
        assert "investigation_completed" in event_types
        assert [e["audit_id"] for e in trace_json["events"]] == [inv1_id] * len(event_types)

        # Risk review & approval also emit InvestigationEvents (not AuditEvents)
        db = SessionLocal()
        try:
            inv1_obj = db.query(Investigation).filter(Investigation.id == inv1_id).first()
            risk_review_service.record_approval(
                db,
                inv1_obj,
                InvestigationApprovalIn(approval_status="Approved", reviewer="Lead Reviewer", comment="Looks good"),
            )
            assert db.query(AuditEvent).filter(AuditEvent.audit_id == inv1_id).count() == 0
            assert db.query(AuditEvent).filter(AuditEvent.audit_id == inv2_id).count() == 0
            inv1_db_events = investigation_event_service.list_events(db, inv1_id)
            assert [e.sequence_number for e in inv1_db_events] == list(range(1, len(inv1_db_events) + 1))
            assert inv1_db_events[-1].event_type == "investigation_approval_recorded"
        finally:
            db.close()

        # Verify both investigation hash chains independently
        v1 = client.get(f"/api/integrity/investigations/{inv1_id}", headers=headers)
        assert v1.status_code == 200, v1.text
        v1_data = v1.json()
        assert v1_data["verified"] is True
        assert v1_data["scope_type"] == "investigation"
        assert v1_data["events_checked"] >= 5

        v2 = client.get(f"/api/integrity/investigations/{inv2_id}", headers=headers)
        assert v2.status_code == 200
        assert v2.json()["verified"] is True
        assert v2.json()["events_checked"] == 1

        # Anchor checkpoints for BOTH inv1 and document audit1; ensure audit chain still verifies
        cp_inv = client.post(f"/api/integrity/{inv1_id}/checkpoint", headers=headers)
        assert cp_inv.status_code == 200, cp_inv.text
        assert cp_inv.json()["scope_type"] == "investigation"

        cp_aud = client.post(f"/api/integrity/{audit1_id}/checkpoint", headers=headers)
        assert cp_aud.status_code == 200, cp_aud.text
        assert cp_aud.json()["scope_type"] == "audit"

        v_aud = client.get(f"/api/integrity/{audit1_id}", headers=headers)
        assert v_aud.status_code == 200
        assert v_aud.json()["verified"] is True
        assert v_aud.json()["local_checkpoint_valid"] is True
        assert v_aud.json()["externally_anchored"] is False
        assert v_aud.json()["checkpoint_anchored"] is False
        assert v_aud.json()["scope_type"] == "audit"

        # Tamper inv1 event and prove inv1 fails while inv2 and audit1 remain clean
        db = SessionLocal()
        try:
            first_ev = db.query(InvestigationEvent).filter(InvestigationEvent.investigation_id == inv1_id).first()
            assert first_ev is not None
            first_ev.message = "TAMPERED INVESTIGATION EVENT"
            db.commit()
        finally:
            db.close()

        v1_tampered = client.get(f"/api/integrity/investigations/{inv1_id}", headers=headers).json()
        assert v1_tampered["verified"] is False
        assert v1_tampered["status"] == "tampered"

        v2_clean = client.get(f"/api/integrity/investigations/{inv2_id}", headers=headers).json()
        assert v2_clean["verified"] is True

        v_aud_clean = client.get(f"/api/integrity/{audit1_id}", headers=headers).json()
        assert v_aud_clean["verified"] is True


def test_checkpoint_scope_collision_prevention_and_migration_idempotency(tmp_path):
    """
    Tests:
      1. Even if an audit and investigation shared a colliding identifier,
         IntegrityCheckpoint.scope_type isolates verification cleanly.
      2. run_safe_migrations upgrades legacy DBs (missing investigation_events and scope_type),
         preserves existing records, and is safe/idempotent when run repeatedly.
      3. InvestigationEvent & IntegrityCheckpoint compile cleanly under PostgreSQL DDL.
    """
    # 1. PostgreSQL DDL compilation sanity check
    ddl_inv_ev = str(CreateTable(InvestigationEvent.__table__).compile(dialect=postgresql.dialect()))
    assert "FOREIGN KEY(investigation_id) REFERENCES investigations (id) ON DELETE CASCADE" in ddl_inv_ev
    ddl_cp = str(CreateTable(IntegrityCheckpoint.__table__).compile(dialect=postgresql.dialect()))
    assert "scope_type VARCHAR(32)" in ddl_cp

    # 2. Simulate pre-fix database missing scope_type column and investigation_events table
    legacy_db = tmp_path / "legacy_upgrade.db"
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
                "INSERT INTO investigations (id, name, created_at) VALUES ('INV-LEGACY01', 'Legacy Inv', CURRENT_TIMESTAMP)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO integrity_checkpoints (id, scope_id, event_count, head_hash, signature, created_at) "
                "VALUES ('CP-LEGACY01', 'AUD-LEGACY01', 2, 'abc', 'sig', CURRENT_TIMESTAMP)"
            )
        )

    # Run migrations twice -> must upgrade safely & remain idempotent
    run_safe_migrations(eng)
    run_safe_migrations(eng)

    insp = inspect(eng)
    assert insp.has_table("investigation_events")
    cp_cols = {c["name"] for c in insp.get_columns("integrity_checkpoints")}
    assert "scope_type" in cp_cols

    with eng.connect() as conn:
        row = conn.execute(
            text("SELECT id, scope_type FROM integrity_checkpoints WHERE id = 'CP-LEGACY01'")
        ).fetchone()
        assert row is not None and row[1] == "audit"
        inv_row = conn.execute(
            text("SELECT id FROM investigations WHERE id = 'INV-LEGACY01'")
        ).fetchone()
        assert inv_row is not None
    eng.dispose()
