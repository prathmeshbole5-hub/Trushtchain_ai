import asyncio
import hashlib
import io
import os
import sys
import types
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable
from app.core.config import settings
from app.core.llm_provider import llm_provider
from app.core.observability import redact_sensitive_text
from app.database.migrations import run_safe_migrations
from app.database.session import Base, SessionLocal, engine
from app.main import app
from app.models.maturity import AgentWorkerLease, InvestigationCostRecord
from app.models.security import BackgroundTaskRecord
from app.services.cost_routing_service import cost_routing_service
from app.services.storage_service import storage_service
from app.services.task_queue_service import task_queue_service


def _reg(client: TestClient, org_name: str):
    email = f"s14_{uuid.uuid4().hex[:6]}@staging.test"
    r = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Staging Verifier",
            "password": "StagingPassword123!",
            "organization_name": org_name,
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    org_id = d["user"]["organizations"][0]["organization_id"]
    return {
        "email": email,
        "token": d["access_token"],
        "csrf": d["csrf_token"],
        "org_id": org_id,
        "headers": {
            "Authorization": f"Bearer {d['access_token']}",
            "X-Organization-Id": org_id,
        },
    }


def test_phase9_14_postgres_ddl_compatibility_and_transactions():
    pg_dialect = postgresql.dialect()
    compiled_tables = []
    for tbl in Base.metadata.sorted_tables:
        ddl = str(CreateTable(tbl).compile(dialect=pg_dialect))
        assert f"CREATE TABLE {tbl.name}" in ddl
        compiled_tables.append(tbl.name)
    assert len(compiled_tables) >= 25

    # Ensure schema exists before querying when this test runs first against an empty DB
    Base.metadata.create_all(bind=engine)
    run_safe_migrations(engine)

    # Verify transaction rollback leaves no dirty row
    db = SessionLocal()
    fake_task_id = f"TSK-ROLLBACK-{uuid.uuid4().hex[:6]}"
    try:
        db.add(
            BackgroundTaskRecord(
                id=fake_task_id,
                organization_id="ORG-DEFAULT",
                resource_id="AUD-TEST",
                task_type="rollback_test",
                status="Queued",
            )
        )
        db.flush()
        db.rollback()
        assert db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.id == fake_task_id).first() is None
    finally:
        db.close()


@pytest.mark.skipif(not os.environ.get("TEST_POSTGRES_URL"), reason="Live PostgreSQL server unavailable (TEST_POSTGRES_URL unset)")
def test_phase9_14_live_postgresql_workflow():
    from sqlalchemy import create_engine, text
    from app.database.migrations import run_safe_migrations

    pg_engine = create_engine(os.environ["TEST_POSTGRES_URL"], pool_pre_ping=True)
    Base.metadata.create_all(bind=pg_engine)
    run_safe_migrations(pg_engine)
    with pg_engine.connect() as conn:
        assert conn.execute(text("SELECT 1")).scalar() == 1


def test_phase9_14_worker_lease_recovery_idempotency_and_exhaustion():
    db = SessionLocal()
    try:
        # 1. Idempotency deduplicates queued/running tasks with same key
        idem_key = f"idem:{uuid.uuid4().hex[:8]}"
        async def _noop():
            return None

        # Enqueue with dispatch_local=False so it stays Queued deterministically
        t1 = task_queue_service.enqueue(db, "ORG-DEFAULT", "AUD-IDEM", "single_document_audit", _noop, idempotency_key=idem_key, dispatch_local=False)
        t2 = task_queue_service.enqueue(db, "ORG-DEFAULT", "AUD-IDEM", "single_document_audit", _noop, idempotency_key=idem_key, dispatch_local=False)
        assert t1.id == t2.id

        # 2. Stale Running task with expired lease recovers to Queued (retry_count=1)
        stale_id = f"TSK-STALE-{uuid.uuid4().hex[:6]}"
        stale_task = BackgroundTaskRecord(
            id=stale_id,
            organization_id="ORG-DEFAULT",
            resource_id="AUD-STALE",
            task_type="single_document_audit",
            status="Running",
            retry_count=0,
            max_retries=2,
        )
        db.add(stale_task)
        db.add(
            AgentWorkerLease(
                id=f"LSE-{uuid.uuid4().hex[:8]}",
                organization_id="ORG-DEFAULT",
                investigation_id="AUD-STALE",
                task_id=stale_id,
                worker_id="dead-worker-1",
                status="active",
                lease_expires_at=datetime.now(timezone.utc) - timedelta(minutes=10),
            )
        )
        db.commit()

        rec = task_queue_service.recover_stale_tasks(db)
        assert stale_id in rec["recovered_task_ids"]
        db.refresh(stale_task)
        assert stale_task.status == "Queued" and stale_task.retry_count == 1

        # 3. Retry exhaustion marks Failed
        ex_id = f"TSK-EXH-{uuid.uuid4().hex[:6]}"
        ex_task = BackgroundTaskRecord(
            id=ex_id,
            organization_id="ORG-DEFAULT",
            resource_id="AUD-EXH",
            task_type="single_document_audit",
            status="Running",
            retry_count=2,
            max_retries=2,
        )
        db.add(ex_task)
        db.commit()
        rec2 = task_queue_service.recover_stale_tasks(db)
        assert ex_id in rec2["exhausted_task_ids"]
        db.refresh(ex_task)
        assert ex_task.status == "Failed"
    finally:
        db.close()


def test_phase9_14_s3_storage_abstraction_with_mocked_boto3():
    objects: dict[tuple[str, str], dict] = {}
    attempts = {"put": 0}

    class FakeS3Client:
        def head_bucket(self, Bucket: str):
            return {"ResponseMetadata": {"HTTPStatusCode": 200}}

        def put_object(self, Bucket: str, Key: str, Body: bytes, ACL: str, ServerSideEncryption: str, Metadata: dict):
            attempts["put"] += 1
            if attempts["put"] == 1:
                raise RuntimeError("Transient S3 timeout")
            assert ACL == "private"
            assert ServerSideEncryption == "AES256"
            objects[(Bucket, Key)] = {"body": Body, "metadata": Metadata}

        def get_object(self, Bucket: str, Key: str):
            return {"Body": io.BytesIO(objects[(Bucket, Key)]["body"])}

        def delete_object(self, Bucket: str, Key: str):
            objects.pop((Bucket, Key), None)

        def generate_presigned_url(self, ClientMethod: str, Params: dict, ExpiresIn: int):
            assert ExpiresIn <= 900
            return f"https://minio.local/{Params['Bucket']}/{Params['Key']}?expires={ExpiresIn}"

    fake_boto3 = types.ModuleType("boto3")
    fake_boto3.client = lambda service, **kwargs: FakeS3Client()

    orig_backend = settings.STORAGE_BACKEND
    orig_bucket = settings.S3_BUCKET
    try:
        settings.STORAGE_BACKEND = "s3"
        settings.S3_BUCKET = "trustchain-staging-test"
        with patch.dict(sys.modules, {"boto3": fake_boto3}):
            payload = b"%PDF-1.4\nSynthetic staging test document"
            ref = storage_service.save_document("ORG-ALPHA", "pdf", payload)
            assert ref.startswith("s3://trustchain-staging-test/documents/ORG-ALPHA/")
            assert attempts["put"] == 2  # verified transient retry

            # Same-org read, hash verify & presigned URL succeed
            assert storage_service.read_document(ref, "ORG-ALPHA") == payload
            sha = hashlib.sha256(payload).hexdigest()
            assert storage_service.verify_document_hash(ref, sha, "ORG-ALPHA") is True
            url = storage_service.generate_presigned_url(ref, "ORG-ALPHA", expiry_seconds=120)
            assert "expires=120" in url
            assert storage_service.storage_health()["status"] == "healthy"

            # Cross-org access rejected (403)
            with pytest.raises(HTTPException) as exc_info:
                storage_service.read_document(ref, "ORG-BETA")
            assert exc_info.value.status_code == 403

            with pytest.raises(HTTPException):
                storage_service.generate_presigned_url(ref, "ORG-BETA")

            assert storage_service.delete_document(ref, "ORG-ALPHA") is True
    finally:
        settings.STORAGE_BACKEND = orig_backend
        settings.S3_BUCKET = orig_bucket


def test_phase9_14_llm_provider_retries_fallback_usage_and_redaction():
    # Secret redaction check
    redacted = redact_sensitive_text('Authorization: Bearer eyJabc.def.ghi api_key="sk-secretkey123456789"')
    assert "eyJabc" not in redacted and "sk-secretkey123456789" not in redacted

    orig_pref = settings.LLM_PROVIDER
    orig_oa = settings.OPENAI_API_KEY
    orig_gem = settings.GEMINI_API_KEY
    try:
        settings.LLM_PROVIDER = "auto"
        settings.OPENAI_API_KEY = "sk-test-openai-key"
        settings.GEMINI_API_KEY = "AIzaTestGeminiKey12345"

        calls: list[str] = []

        async def _fake_dispatch(provider: str, model: str, sys_p: str, usr_p: str):
            calls.append(provider)
            if provider == "openai":
                req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
                resp = httpx.Response(429, request=req)
                raise httpx.HTTPStatusError("rate limited", request=req, response=resp)
            return ({"ok": True}, 120, 45, True)

        with patch.object(llm_provider, "_dispatch_provider", side_effect=_fake_dispatch):
            res = asyncio.run(
                llm_provider.generate_json("sys", "usr", organization_id="ORG-DEFAULT", task_type="staging_llm_test")
            )
            assert res == {"ok": True}
            # OpenAI retried (1 + LLM_MAX_RETRIES) then fell back to Gemini
            assert "openai" in calls and "gemini" in calls
            tel = llm_provider.get_recent_telemetry()
            assert any(t["provider"] == "gemini" and t["fallback_used"] is True and t["input_tokens"] == 120 for t in tel)
            assert any(t["provider"] == "openai" and t["failure_type"] == "rate_limit" for t in tel)
    finally:
        settings.LLM_PROVIDER = orig_pref
        settings.OPENAI_API_KEY = orig_oa
        settings.GEMINI_API_KEY = orig_gem


def test_phase9_14_comprehensive_security_token_rotation_and_cross_tenant():
    with TestClient(app) as client:
        # 1. Cookie login -> refresh token rotation -> reuse detection -> logout revocation
        email = f"rot_{uuid.uuid4().hex[:6]}@sec14.test"
        client.post(
            "/api/auth/register",
            json={"email": email, "full_name": "Rot User", "password": "StrongPassword123!", "organization_name": "Sec14 Org A"},
        )
        old_refresh = client.cookies.get("tc_refresh_token")
        assert old_refresh

        rot = client.post("/api/auth/refresh")
        assert rot.status_code == 200
        new_refresh = client.cookies.get("tc_refresh_token")
        assert new_refresh and new_refresh != old_refresh

        # Replaying old rotated refresh token must fail (401)
        client.cookies.set("tc_refresh_token", old_refresh)
        replay = client.post("/api/auth/refresh")
        assert replay.status_code == 401

        # Logout revokes current refresh token
        client.cookies.set("tc_refresh_token", new_refresh)
        lo = client.post("/api/auth/logout")
        assert lo.status_code == 200
        client.cookies.set("tc_refresh_token", new_refresh)
        after_lo = client.post("/api/auth/refresh")
        assert after_lo.status_code == 401

    # 2. Cross-tenant isolation across all major resource types
    with TestClient(app) as client_a, TestClient(app) as client_b:
        org_a = _reg(client_a, "Tenant Alpha 14")
        org_b = _reg(client_b, "Tenant Beta 14")

        up = client_a.post(
            "/api/audits/upload",
            headers=org_a["headers"],
            files={"file": ("secret_alpha.txt", b"Q4 net profit is $100,000.", "text/plain")},
        )
        assert up.status_code == 200
        aid = up.json()["id"]

        inv = client_a.post("/api/investigations", headers=org_a["headers"], json={"name": "Alpha Inv"}).json()
        inv_id = inv["id"]

        # Cache isolation check
        db = SessionLocal()
        try:
            cost_routing_service.set_cached(db, org_a["org_id"], "ns14", "alpha payload", {"secret": "alpha"})
            assert cost_routing_service.get_cached(db, org_b["org_id"], "ns14", "alpha payload") is None
        finally:
            db.close()

        # Cross-tenant endpoints return 403 / 404 (or empty list for org-filtered list endpoints)
        assert client_b.get(f"/api/audits/{aid}", headers=org_b["headers"]).status_code == 403
        assert client_b.get(f"/api/audits/{aid}/claims", headers=org_b["headers"]).status_code == 403
        assert client_b.get(f"/api/audits/{aid}/evidence", headers=org_b["headers"]).status_code == 403
        assert client_b.get(f"/api/audits/{aid}/export/pdf", headers=org_b["headers"]).status_code == 403
        assert client_b.get(f"/api/audits/{aid}/export/csv", headers=org_b["headers"]).status_code == 403
        assert client_b.get(f"/api/audits/{aid}/stream", headers=org_b["headers"]).status_code == 403
        assert client_b.get(f"/api/investigations/{inv_id}/results", headers=org_b["headers"]).status_code == 403
        assert client_b.get(f"/api/investigations/{inv_id}/export/pdf", headers=org_b["headers"]).status_code == 403
        assert client_b.get(f"/api/investigations/{inv_id}/risks", headers=org_b["headers"]).status_code == 403
        assert client_b.post(f"/api/investigations/{inv_id}/budget", headers=org_b["headers"], json={"max_tokens": 1000}).status_code == 403
        assert all(t["resource_id"] != aid for t in client_b.get("/api/tasks", headers=org_b["headers"]).json())


def test_phase9_14_load_suite_and_readiness_center():
    with TestClient(app) as client:
        org = _reg(client, "Load & Readiness Org 14")

        # Run real multi-user load test (1 & 5 concurrent users inside unit suite)
        lt = client.post(
            "/api/ops/load-test",
            headers=org["headers"],
            json={"concurrency_levels": [1, 5]},
        )
        assert lt.status_code == 200, lt.text
        lt_data = lt.json()
        assert len(lt_data["levels"]) == 2
        assert lt_data["all_passed"] is True
        assert lt_data["levels"][0]["p50_latency_ms"] >= 0

        # Probe AI returns honest blocked_no_credentials when no API key set
        probe = client.post("/api/ops/probe-ai", headers=org["headers"], json={})
        assert probe.status_code == 200
        assert probe.json()["status"] == "blocked_no_credentials"

        # Readiness center reports 38 items and accurately reflects active Postgres/Redis/S3/Live-AI state
        rd = client.get("/api/readiness/summary", headers=org["headers"])
        assert rd.status_code == 200
        items = {i["item_key"]: i for i in rd.json()["items"]}
        assert len(items) == 38
        expected_pg = "Passed" if engine.dialect.name == "postgresql" else "Blocked"
        expected_redis = "Passed" if task_queue_service.ping_redis().get("connected") else "Blocked"
        expected_s3 = (
            "Passed"
            if (settings.STORAGE_BACKEND == "s3" and storage_service.storage_health().get("status") == "healthy")
            else "Blocked"
        )
        expected_ai = "Passed" if llm_provider.is_ai_available else "Blocked"
        assert items["stg_postgres"]["status"] == expected_pg
        assert items["stg_redis"]["status"] == expected_redis
        assert items["stg_s3"]["status"] == expected_s3
        assert items["stg_live_ai"]["status"] == expected_ai
        assert items["stg_load_test"]["status"] == "Passed"
