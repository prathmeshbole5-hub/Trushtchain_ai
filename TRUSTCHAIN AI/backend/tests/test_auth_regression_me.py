import uuid
import jwt
from fastapi.testclient import TestClient

from starlette.requests import Request as StarletteRequest

from app.core.config import settings
from app.core.security import create_access_token, get_current_user, hash_password, rate_limiter
from app.database.session import Base, SessionLocal, engine
from app.main import app
from app.models.security import Organization, OrganizationMembership, RefreshTokenRecord, User


def _create_isolated_user(
    *,
    email_prefix: str = "auth_reg",
    password: str = "ValidPassword#2026!",
    org_name: str | None = "Auth Regression Org",
    role: str = "Organization Admin",
    with_membership: bool = True,
) -> dict:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        uid = f"USR-{uuid.uuid4().hex[:8].upper()}"
        email = f"{email_prefix}_{uuid.uuid4().hex[:8]}@auth-reg.test"
        user = User(
            id=uid,
            email=email,
            full_name="Auth Regression User",
            password_hash=hash_password(password),
            is_active=True,
            is_super_admin=False,
        )
        db.add(user)
        org_id = None
        if with_membership:
            org_id = f"ORG-{uuid.uuid4().hex[:8].upper()}"
            org = Organization(
                id=org_id,
                name=org_name or f"Org {org_id}",
                slug=org_id.lower(),
                retention_days=365,
            )
            db.add(org)
            db.add(
                OrganizationMembership(
                    id=str(uuid.uuid4()),
                    user_id=uid,
                    organization_id=org_id,
                    role=role,
                )
            )
        db.commit()
        return {
            "user_id": uid,
            "email": email,
            "password": password,
            "org_id": org_id,
            "role": role,
        }
    finally:
        db.close()


def test_auth_login_me_refresh_logout_and_role_membership():
    rate_limiter.reset()
    seeded = _create_isolated_user(org_name="Primary Audit Org", role="Organization Admin")

    with TestClient(app) as client:
        # 1. Invalid password rejected cleanly with 401 (never 500)
        bad_pw = client.post(
            "/api/auth/login",
            json={"email": seeded["email"], "password": "WrongPassword999!"},
        )
        assert bad_pw.status_code == 401, bad_pw.text

        # 2. Existing valid user logs in successfully
        login_res = client.post(
            "/api/auth/login",
            json={"email": seeded["email"], "password": seeded["password"]},
        )
        assert login_res.status_code == 200, login_res.text
        login_data = login_res.json()
        assert login_data["access_token"]
        assert login_data["csrf_token"]
        assert login_data["user"]["email"] == seeded["email"]
        assert len(login_data["user"]["organizations"]) == 1

        # 3 & 4. /api/auth/me returns profile + exact organization membership and role
        me_bearer = client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {login_data['access_token']}"},
        )
        assert me_bearer.status_code == 200, me_bearer.text
        me_json = me_bearer.json()
        assert me_json["id"] == seeded["user_id"]
        assert me_json["email"] == seeded["email"]
        assert me_json["full_name"] == "Auth Regression User"
        assert me_json["organizations"] == [
            {
                "organization_id": seeded["org_id"],
                "name": "Primary Audit Org",
                "slug": seeded["org_id"].lower(),
                "role": "Organization Admin",
                "retention_days": 365,
            }
        ]

        # 5. Browser refresh restores authenticated session via HttpOnly cookie + /api/auth/refresh
        me_cookie = client.get("/api/auth/me")
        assert me_cookie.status_code == 200, me_cookie.text
        assert me_cookie.json()["id"] == seeded["user_id"]

        refresh_res = client.post("/api/auth/refresh")
        assert refresh_res.status_code == 200, refresh_res.text
        refreshed = refresh_res.json()
        assert refreshed["access_token"]
        me_after_refresh = client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {refreshed['access_token']}"},
        )
        assert me_after_refresh.status_code == 200, me_after_refresh.text

        # 9 & 10. Logout revokes refresh token, clears cookies, and blocks protected endpoints
        logout_res = client.post("/api/auth/logout")
        assert logout_res.status_code == 200, logout_res.text
        assert logout_res.json()["logged_out"] is True

        # Cookie cleared: subsequent /me and protected /api/dashboard fail with 401
        assert client.get("/api/auth/me").status_code == 401
        assert client.get("/api/dashboard").status_code == 401
        assert client.post("/api/auth/refresh").status_code == 401


def test_auth_me_rejects_missing_expired_and_malformed_tokens_without_500():
    with TestClient(app) as client:
        # 6. Missing credentials rejected cleanly with 401
        assert client.get("/api/auth/me").status_code == 401
        assert client.get("/api/dashboard").status_code == 401

        # 7a. Expired token -> 401
        expired = create_access_token("USR-EXPIRED", "exp@auth-reg.test", expires_minutes=-5)
        r_exp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"})
        assert r_exp.status_code == 401

        # 7b. Wrong token type / missing sub -> 401
        wrong_type = jwt.encode(
            {"sub": "USR-WRONG", "type": "refresh"},
            settings.JWT_SECRET_KEY,
            algorithm=settings.JWT_ALGORITHM,
        )
        assert (
            client.get("/api/auth/me", headers={"Authorization": f"Bearer {wrong_type}"}).status_code
            == 401
        )

        # 7c. Malformed token -> 401 (never 500)
        assert (
            client.get("/api/auth/me", headers={"Authorization": "Bearer not.a.jwt"}).status_code
            == 401
        )

        # 7d. Empty bearer header -> 401
        assert (
            client.get("/api/auth/me", headers={"Authorization": "Bearer   "}).status_code == 401
        )


def test_auth_csrf_non_ascii_and_user_without_org_and_cross_org_isolation():
    rate_limiter.reset()
    no_org_user = _create_isolated_user(email_prefix="no_org", with_membership=False)
    org_a = _create_isolated_user(email_prefix="org_a", org_name="Isolation Org A")
    org_b = _create_isolated_user(email_prefix="org_b", org_name="Isolation Org B")

    with TestClient(app) as client:
        # 8. User without organization membership: /me succeeds (empty orgs), org routes return 403
        login_no_org = client.post(
            "/api/auth/login",
            json={"email": no_org_user["email"], "password": no_org_user["password"]},
        )
        assert login_no_org.status_code == 200, login_no_org.text
        tok_no_org = login_no_org.json()["access_token"]
        me_no_org = client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {tok_no_org}"},
        )
        assert me_no_org.status_code == 200
        assert me_no_org.json()["organizations"] == []

        dash_no_org = client.get(
            "/api/dashboard",
            headers={"Authorization": f"Bearer {tok_no_org}"},
        )
        assert dash_no_org.status_code == 403

        # Mismatched CSRF header must return 403, not 500
        client.cookies.set("tc_access_token", tok_no_org)
        client.cookies.set("tc_csrf_token", "valid-ascii-csrf")
        csrf_res = client.post(
            "/api/organizations",
            json={"name": "Bad CSRF Org"},
            headers={"X-CSRF-Token": "mismatched-csrf"},
        )
        assert csrf_res.status_code == 403

        # Direct non-ASCII CSRF header guard check returns 403 HTTPException (never TypeError 500)
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/organizations",
            "headers": [
                (b"cookie", f"tc_access_token={tok_no_org}; tc_csrf_token=valid-ascii-csrf".encode("ascii")),
                (b"x-csrf-token", "invalid-\u00e9-csrf".encode("latin-1")),
            ],
        }
        fake_req = StarletteRequest(scope)
        db = SessionLocal()
        try:
            try:
                get_current_user(fake_req, db=db)
                raise AssertionError("Expected 403 HTTPException for non-ASCII CSRF token mismatch")
            except Exception as exc:
                assert getattr(exc, "status_code", None) == 403
        finally:
            db.close()

    # 11. Cross-organization isolation remains intact
    with TestClient(app) as client:
        login_a = client.post(
            "/api/auth/login",
            json={"email": org_a["email"], "password": org_a["password"]},
        ).json()
        login_b = client.post(
            "/api/auth/login",
            json={"email": org_b["email"], "password": org_b["password"]},
        ).json()

        cross = client.get(
            "/api/dashboard",
            headers={
                "Authorization": f"Bearer {login_b['access_token']}",
                "X-Organization-Id": org_a["org_id"],
            },
        )
        assert cross.status_code == 403

        own_a = client.get(
            "/api/dashboard",
            headers={
                "Authorization": f"Bearer {login_a['access_token']}",
                "X-Organization-Id": org_a["org_id"],
            },
        )
        assert own_a.status_code == 200
