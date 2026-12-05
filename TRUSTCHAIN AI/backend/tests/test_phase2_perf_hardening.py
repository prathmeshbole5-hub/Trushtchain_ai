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
