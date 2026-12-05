import asyncio
import io
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import app
from app.services.streaming_service import StreamingService, streaming_service


def _register_and_two_orgs(client: TestClient):
    # Ensure a prior user exists so our test user is non-super-admin and org isolation applies strictly
    client.post(
        "/api/auth/register",
        json={
            "email": f"seed_admin_{uuid.uuid4().hex[:6]}@trustchain.test",
            "full_name": "Seed Admin",
            "password": "StrongPassword123!",
            "organization_name": f"Seed Org {uuid.uuid4().hex[:4]}",
        },
    )
    client.cookies.clear()

    email = f"sse_sec_{uuid.uuid4().hex[:6]}@trustchain.test"
    reg = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "SSE Security Tester",
            "password": "StrongPassword123!",
            "organization_name": f"SSE Org One {uuid.uuid4().hex[:4]}",
        },
    )
    assert reg.status_code == 200, reg.text
    rj = reg.json()
    token = rj["access_token"]
    csrf = rj["csrf_token"]
    org1_id = rj["user"]["organizations"][0]["organization_id"]

    org2_res = client.post(
        "/api/organizations",
        headers={"Authorization": f"Bearer {token}", "X-CSRF-Token": csrf},
        json={"name": f"SSE Org Two {uuid.uuid4().hex[:4]}"},
    )
    assert org2_res.status_code == 200, org2_res.text
    org2_json = org2_res.json()
    org2_id = org2_json.get("organization_id") or org2_json["id"]
    return token, csrf, org1_id, org2_id


def test_sse_auth_organization_selection_and_last_event_id_replay():
    with TestClient(app) as client, TestClient(app) as unauth_client:
        token, csrf, org1_id, org2_id = _register_and_two_orgs(client)

        up2 = client.post(
            "/api/audits/upload",
            headers={
                "Authorization": f"Bearer {token}",
                "X-Organization-Id": org2_id,
                "X-CSRF-Token": csrf,
            },
            files={"file": ("org2_sse.txt", io.BytesIO(b"Total Revenue: $5,000,000."), "text/plain")},
        )
        assert up2.status_code == 200, up2.text
        audit2_id = up2.json()["id"]

        async def _seed_stream():
            streaming_service.reset_audit_stream(audit2_id)
            await streaming_service.emit(
                audit2_id,
                "stage_started",
                {"stage_key": "document_received", "message": "Ingesting in Org 2"},
            )
            await streaming_service.emit(
                audit2_id,
                "audit_completed",
                {"assessment": "Evidence-supported"},
            )

        asyncio.run(_seed_stream())

        # 1. Truly unauthenticated SSE stream (no cookies, no Bearer) must fail with 401
        unauth = unauth_client.get(f"/api/audits/{audit2_id}/stream")
        assert unauth.status_code == 401

        # 2. Wrong active organization context (Org 1 default) cannot subscribe to Org 2 audit stream
        wrong_org = client.get(
            f"/api/audits/{audit2_id}/stream",
            headers={"Authorization": f"Bearer {token}", "X-Organization-Id": org1_id},
        )
        assert wrong_org.status_code in (403, 404)

        # 3. Authenticated Bearer + X-Organization-Id=org2_id receives full SSE stream + X-Accel-Buffering: no
        ok_stream = client.get(
            f"/api/audits/{audit2_id}/stream",
            headers={"Authorization": f"Bearer {token}", "X-Organization-Id": org2_id},
        )
        assert ok_stream.status_code == 200
        assert ok_stream.headers.get("content-type", "").startswith("text/event-stream")
        assert ok_stream.headers.get("x-accel-buffering") == "no"
        body = ok_stream.text
        assert "id: 1\nevent: stage_started\n" in body
        assert "id: 2\nevent: audit_completed\n" in body

        # 4. Cookie-based authentication (no Bearer) + Last-Event-ID: 1 skips event 1 and replays event 2 only
        replay = client.get(
            f"/api/audits/{audit2_id}/stream",
            headers={"X-Organization-Id": org2_id, "Last-Event-ID": "1"},
        )
        assert replay.status_code == 200
        assert "stage_started" not in replay.text
        assert "id: 2\nevent: audit_completed\n" in replay.text


def test_sse_keepalive_and_disconnect_cleanup(monkeypatch):
    svc = StreamingService()
    original_wait_for = asyncio.wait_for

    async def _fast_timeout_wait_for(awaitable, timeout):
        return await original_wait_for(awaitable, timeout=0.02)

    monkeypatch.setattr(asyncio, "wait_for", _fast_timeout_wait_for)

    async def _run():
        gen = svc.subscribe("AUD-KEEPALIVE")
        first_chunk = await gen.__anext__()
        assert first_chunk == ": keep-alive\n\n"
        assert len(svc._subscribers.get("AUD-KEEPALIVE", [])) == 1
        await gen.aclose()
        assert len(svc._subscribers.get("AUD-KEEPALIVE", [])) == 0

    asyncio.run(_run())


def test_production_settings_security_guards_and_docs_flag():
    base_kwargs = {
        "ENVIRONMENT": "production",
        "AUTO_MIGRATE": False,
        "DATABASE_URL": "postgresql+psycopg2://user:pass@db.example.co:5432/postgres?sslmode=require",
        "JWT_SECRET_KEY": "A" * 40,
        "CHECKPOINT_REQUIRE_SEPARATE_KEY": True,
        "CHECKPOINT_SIGNING_KEY": "B" * 40,
        "COOKIE_SECURE": True,
        "COOKIE_SAMESITE": "none",
        "STORAGE_PROVIDER": "supabase_s3",
        "S3_ENDPOINT_URL": "https://proj.storage.supabase.co/storage/v1/s3",
        "S3_REGION": "ap-southeast-2",
        "S3_BUCKET_NAME": "trustchain-documents",
        "S3_ACCESS_KEY_ID": "ak_test",
        "S3_SECRET_ACCESS_KEY": "sk_test",
        "CORS_ORIGINS": ["https://trustchain-app.vercel.app"],
    }
    valid = Settings(**base_kwargs)
    valid.validate_production_settings()
    assert valid.docs_enabled is False
    assert valid.STORAGE_BACKEND == "s3"

    # Reject identical JWT and checkpoint signing keys
    with pytest.raises(ValueError, match="distinct from JWT_SECRET_KEY"):
        Settings(**{**base_kwargs, "CHECKPOINT_SIGNING_KEY": "A" * 40}).validate_production_settings()

    # Reject sslmode=disable in production
    with pytest.raises(ValueError, match="sslmode=disable"):
        Settings(
            **{
                **base_kwargs,
                "DATABASE_URL": "postgresql+psycopg2://user:pass@db.example.co:5432/postgres?sslmode=disable",
            }
        ).validate_production_settings()

    # Reject wildcard CORS_ORIGINS in production
    with pytest.raises(ValueError, match="wildcard '\\*'"):
        Settings(**{**base_kwargs, "CORS_ORIGINS": ["*"]}).validate_production_settings()
