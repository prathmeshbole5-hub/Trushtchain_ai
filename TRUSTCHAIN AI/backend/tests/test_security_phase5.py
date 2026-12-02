import uuid
import pytest
from fastapi.testclient import TestClient
from app.core.config import Settings
from app.core.security import create_access_token, rate_limiter
from app.database.session import SessionLocal
from app.main import app
from app.models.audit import AuditEvent


def _register_org_user(client: TestClient, org_name: str):
    email = f"u_{uuid.uuid4().hex[:6]}@sec.test"
    r = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Sec User",
            "password": "StrongPassword123!",
            "organization_name": org_name,
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    return {
        "email": email,
        "token": d["access_token"],
        "csrf": d["csrf_token"],
        "org_id": d["user"]["organizations"][0]["organization_id"],
        "user_id": d["user"]["id"],
    }


def test_unauthenticated_invalid_and_expired_tokens():
    with TestClient(app) as client:
        # 1. Unauthenticated access -> 401
        r = client.get("/api/dashboard")
        assert r.status_code == 401

        # 2. Invalid credentials -> 401
        bad = client.post("/api/auth/login", json={"email": "nonexistent@sec.test", "password": "wrong"})
        assert bad.status_code == 401

        # 3. Expired token -> 401
        expired = create_access_token("USR-TEST", "a@b.com", expires_minutes=-5)
        r_exp = client.get("/api/dashboard", headers={"Authorization": f"Bearer {expired}"})
        assert r_exp.status_code == 401


def test_rbac_and_tenant_isolation():
    with TestClient(app) as client:
        org_a = _register_org_user(client, "Org Alpha")
        org_b = _register_org_user(client, "Org Beta")

        headers_a = {"Authorization": f"Bearer {org_a['token']}", "X-Organization-Id": org_a["org_id"]}
        headers_b = {"Authorization": f"Bearer {org_b['token']}", "X-Organization-Id": org_b["org_id"]}

        # Upload in Org A
        up = client.post(
            "/api/audits/upload",
            headers=headers_a,
            files={"file": ("alpha_report.txt", b"Annual savings = Rs. 10 lakh.", "text/plain")},
        )
        assert up.status_code == 200
        audit_a_id = up.json()["id"]

        # Cross-organization access from Org B -> 403
        cross_get = client.get(f"/api/audits/{audit_a_id}/results", headers=headers_b)
        assert cross_get.status_code == 403

        cross_export = client.get(f"/api/audits/{audit_a_id}/export/pdf", headers=headers_b)
        assert cross_export.status_code == 403

        # Forged X-Organization-Id header -> 403
        forged = client.get(
            "/api/dashboard",
            headers={"Authorization": f"Bearer {org_b['token']}", "X-Organization-Id": org_a["org_id"]},
        )
        assert forged.status_code == 403

        # Role enforcement: register a separate user, invite as Viewer in Org A, verify Viewer cannot upload (403)
        viewer_email = f"viewer_{uuid.uuid4().hex[:6]}@sec.test"
        v_reg = client.post(
            "/api/auth/register",
            json={
                "email": viewer_email,
                "full_name": "Viewer User",
                "password": "ViewerPassword123!",
                "organization_name": f"Viewer Own Org {uuid.uuid4().hex[:4]}",
            },
        )
        assert v_reg.status_code == 200, v_reg.text
        inv = client.post(
            f"/api/organizations/{org_a['org_id']}/members",
            headers=headers_a,
            json={"email": viewer_email, "role": "Viewer"},
        )
        assert inv.status_code == 200, inv.text

        v_login_res = client.post(
            "/api/auth/login",
            json={"email": viewer_email, "password": "ViewerPassword123!"},
        )
        assert v_login_res.status_code == 200, v_login_res.text
        v_login = v_login_res.json()
        viewer_headers = {
            "Authorization": f"Bearer {v_login['access_token']}",
            "X-Organization-Id": org_a["org_id"],
        }
        v_upload = client.post(
            "/api/audits/upload",
            headers=viewer_headers,
            files={"file": ("test.txt", b"hello", "text/plain")},
        )
        assert v_upload.status_code == 403


def test_upload_security_path_traversal_and_signatures():
    with TestClient(app) as client:
        org = _register_org_user(client, "Upload Sec Org")
        headers = {"Authorization": f"Bearer {org['token']}", "X-Organization-Id": org["org_id"]}

        # Path traversal filename -> 400
        bad_path = client.post(
            "/api/audits/upload",
            headers=headers,
            files={"file": ("../../etc/passwd.txt", b"root:x:0:0", "text/plain")},
        )
        assert bad_path.status_code == 400

        # Invalid PDF signature -> 400
        bad_sig = client.post(
            "/api/audits/upload",
            headers=headers,
            files={"file": ("fake.pdf", b"NOT_A_REAL_PDF_PAYLOAD", "application/pdf")},
        )
        assert bad_sig.status_code == 400


def test_rate_limiting_and_csrf():
    rate_limiter.reset()
    with TestClient(app) as client:
        for _ in range(10):
            client.post("/api/auth/login", json={"email": "nobody@sec.test", "password": "bad"})
        limited = client.post("/api/auth/login", json={"email": "nobody@sec.test", "password": "bad"})
        assert limited.status_code == 429
    rate_limiter.reset()

    with TestClient(app) as client:
        org = _register_org_user(client, "CSRF Org")
        # Cookie-based POST without X-CSRF-Token -> 403
        client.cookies.set("tc_access_token", org["token"])
        client.cookies.set("tc_csrf_token", org["csrf"])
        no_csrf = client.post("/api/organizations", json={"name": "Blocked Org"})
        assert no_csrf.status_code == 403


def test_integrity_hash_chain_and_tamper_detection():
    with TestClient(app) as client:
        org = _register_org_user(client, "Integrity Org")
        headers = {"Authorization": f"Bearer {org['token']}", "X-Organization-Id": org["org_id"]}

        up = client.post(
            "/api/audits/upload",
            headers=headers,
            files={"file": ("chain.txt", b"Total savings = Rs. 15 lakh.", "text/plain")},
        )
        assert up.status_code == 200
        audit_id = up.json()["id"]

        verify_ok = client.get(f"/api/integrity/{audit_id}", headers=headers)
        assert verify_ok.status_code == 200
        assert verify_ok.json()["verified"] is True

        cp = client.post(f"/api/integrity/{audit_id}/checkpoint", headers=headers)
        assert cp.status_code == 200

        # Simulate DB tampering on the AuditEvent message
        db = SessionLocal()
        try:
            ev = db.query(AuditEvent).filter(AuditEvent.audit_id == audit_id).first()
            assert ev is not None
            ev.message = "TAMPERED MESSAGE"
            db.commit()
        finally:
            db.close()

        verify_tampered = client.get(f"/api/integrity/{audit_id}", headers=headers)
        assert verify_tampered.status_code == 200
        assert verify_tampered.json()["verified"] is False
        assert verify_tampered.json()["status"] == "tampered"


def test_production_config_validation_and_ops_endpoints():
    with pytest.raises(ValueError):
        Settings(ENVIRONMENT="production", JWT_SECRET_KEY="short").validate_production_settings()

    with TestClient(app) as client:
        assert client.get("/ready").status_code == 200
        org = _register_org_user(client, "Ops Org")
        headers = {"Authorization": f"Bearer {org['token']}", "X-Organization-Id": org["org_id"]}
        m = client.get("/metrics", headers=headers)
        assert m.status_code == 200
        assert m.json()["database_status"] == "healthy"
        b = client.post("/api/benchmarks/run", headers=headers)
        assert b.status_code == 200
        assert b.json()["retrieval_recall_at_1"] >= 0.5
