import asyncio
import io
import uuid
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from starlette.requests import Request

from app.core.security import create_access_token, get_current_user
from app.main import app
from app.services.audit_pipeline_service import audit_pipeline_service


def _reg_headers(client: TestClient) -> dict[str, str]:
    email = f"p2_hardening_{uuid.uuid4().hex[:6]}@trustchain.test"
    r = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Phase 2 Perf",
            "password": "StrongPassword123!",
            "organization_name": f"Perf Org {uuid.uuid4().hex[:4]}",
        },
    )
    assert r.status_code == 200, r.text
    j = r.json()
    return {
        "Authorization": f"Bearer {j['access_token']}",
        "X-Organization-Id": j["user"]["organizations"][0]["organization_id"],
    }


def test_get_current_user_recovers_from_single_stale_db_connection():
    token = create_access_token("USR-TEST", "stale@trustchain.test", False)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/auth/me",
        "headers": [(b"authorization", f"Bearer {token}".encode("latin-1"))],
    }
    req = Request(scope)

    mock_user = MagicMock(id="USR-TEST", is_active=True)
    call_count = {"n": 0}

    class _QueryStub:
        def options(self, *args, **kwargs):
            return self

        def filter(self, *args, **kwargs):
            return self

        def first(self):
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise OperationalError("SELECT 1", {}, Exception("server closed the connection unexpectedly"))
            return mock_user

    db = MagicMock()
    db.query.return_value = _QueryStub()

    resolved = get_current_user(req, db)
    assert resolved is mock_user
    assert call_count["n"] == 2
    db.rollback.assert_called_once()
    db.invalidate.assert_called_once()


def test_concurrent_audits_isolated_sessions_and_pdf_exports():
    sample_txt = (
        b"Page 1 - Executive Financial Summary\n"
        b"Total Revenue: $10,000,000. Total Expenses: $7,500,000. Net Profit: $3,000,000.\n"
        b"Page 2 - Schedule\n"
        b"Net Profit: $2,500,000.\n"
    )
    with TestClient(app) as client:
        headers = _reg_headers(client)
        audit_ids = []
        for idx in range(2):
            up = client.post(
                "/api/audits/upload",
                headers=headers,
                files={"file": (f"concurrent_{idx}.txt", io.BytesIO(sample_txt), "text/plain")},
            )
            assert up.status_code == 200, up.text
            audit_ids.append(up.json()["id"])

        async def _run_both():
            await asyncio.gather(*(audit_pipeline_service.run_pipeline(aid) for aid in audit_ids))

        asyncio.run(_run_both())

        for aid in audit_ids:
            res = client.get(f"/api/audits/{aid}/results", headers=headers)
            assert res.status_code == 200
            body = res.json()
            assert body["audit"]["processing_status"] == "completed"
            assert len(body["claims"]) >= 2

            pdf = client.get(f"/api/audits/{aid}/export/pdf", headers=headers)
            assert pdf.status_code == 200
            assert pdf.content.startswith(b"%PDF-")


def test_onboarding_state_in_profile_and_persists_skip():
    with TestClient(app) as client:
        headers = _reg_headers(client)
        me1 = client.get("/api/auth/me", headers=headers)
        assert me1.status_code == 200
        assert me1.json()["onboarding_skipped"] is False
        assert me1.json()["onboarding_completed"] is False

        prog = client.post(
            "/api/onboarding/progress",
            headers=headers,
            json={"step": 0, "completed": False, "skipped": True},
        )
        assert prog.status_code == 200
        assert prog.json()["should_show"] is False
        assert prog.json()["onboarding_skipped"] is True

        me2 = client.get("/api/auth/me", headers=headers)
        assert me2.status_code == 200
        assert me2.json()["onboarding_skipped"] is True


def test_transaction_isolation_and_rollback_safety():
    from app.database.session import SessionLocal
    from app.models.audit import Audit

    with TestClient(app) as client:
        headers_a = _reg_headers(client)
        headers_b = _reg_headers(client)

        up_a = client.post(
            "/api/audits/upload",
            headers=headers_a,
            files={"file": ("tx_iso_a.txt", io.BytesIO(b"Total Revenue: $1,000,000."), "text/plain")},
        )
        assert up_a.status_code == 200
        aid_a = up_a.json()["id"]

        # Uncommitted change followed by rollback leaves persisted DB row untouched
        db = SessionLocal()
        try:
            row = db.query(Audit).filter(Audit.id == aid_a).first()
            assert row is not None
            original_name = row.document_filename
            row.document_filename = "SHOULD_ROLL_BACK.txt"
            db.flush()
            db.rollback()
        finally:
            db.close()

        res_a = client.get(f"/api/audits/{aid_a}", headers=headers_a)
        assert res_a.status_code == 200
        assert res_a.json()["document_filename"] == original_name

        # Tenant B cannot read Tenant A's audit
        forbidden_b = client.get(f"/api/audits/{aid_a}", headers=headers_b)
        assert forbidden_b.status_code in (403, 404)

