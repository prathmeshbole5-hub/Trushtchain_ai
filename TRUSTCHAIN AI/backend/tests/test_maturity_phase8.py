import asyncio
import uuid
from datetime import datetime, timedelta, timezone
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from app.database.session import SessionLocal
from app.main import app
from app.models.maturity import AgentWorkerLease
from app.models.orchestrator import InvestigationPlan, InvestigationPlanTask
from app.services.cost_routing_service import cost_routing_service
from app.services.durable_recovery_service import durable_recovery_service
from app.services.streaming_service import streaming_service


def _auth(client: TestClient):
    email = f"p8_{uuid.uuid4().hex[:6]}@phase8.test"
    r = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Phase 8 Architect",
            "password": "StrongPassword123!",
            "organization_name": f"Maturity Org {uuid.uuid4().hex[:4]}",
        },
    )
    assert r.status_code == 200
    d = r.json()
    return {
        "Authorization": f"Bearer {d['access_token']}",
        "X-Organization-Id": d["user"]["organizations"][0]["organization_id"],
        "org_id": d["user"]["organizations"][0]["organization_id"],
    }


def test_phase8_evaluation_red_team_and_executive():
    with TestClient(app) as client:
        h = _auth(client)
        headers = {"Authorization": h["Authorization"], "X-Organization-Id": h["org_id"]}
        other = _auth(client)
        other_headers = {"Authorization": other["Authorization"], "X-Organization-Id": other["org_id"]}

        # 1. Evaluation Lab: Dataset versioning, annotation, baseline comparison
        ds = client.post(
            "/api/evaluation/datasets",
            headers=headers,
            json={"dataset_key": "maturity_v1", "name": "Maturity Suite", "domain": "general", "version": "1.0"},
        )
        assert ds.status_code == 200
        ds_id = ds.json()["id"]

        listed = client.get("/api/evaluation/datasets", headers=headers).json()
        sample_id = listed[0]["samples"][0]["id"]

        ann = client.post(
            f"/api/evaluation/datasets/{ds_id}/annotations",
            headers=headers,
            json={"sample_id": sample_id, "ground_truth_label": "Entailment", "comment": "Verified"},
        )
        assert ann.status_code == 200

        r1 = client.post(
            "/api/evaluation/runs",
            headers=headers,
            json={"dataset_id": ds_id, "workflow_name": "phase6_single_engine"},
        )
        r2 = client.post(
            "/api/evaluation/runs",
            headers=headers,
            json={"dataset_id": ds_id, "workflow_name": "phase8_verified"},
        )
        assert r1.status_code == 200 and r2.status_code == 200
        assert r2.json()["metrics"]["accuracy"] >= r1.json()["metrics"]["accuracy"]

        cmp = client.get("/api/evaluation/compare", headers=headers)
        assert cmp.status_code == 200 and cmp.json()["comparable"] is True

        # 2. Red Team Security Suite
        rt = client.post("/api/security/red-team/run", headers=headers)
        assert rt.status_code == 200
        assert all(item["passed"] for item in rt.json())

        # 3. Executive Intelligence & Scheduled Reports + Isolation
        ov = client.get("/api/executive/overview", headers=headers)
        assert ov.status_code == 200
        rep = client.post(
            "/api/executive/reports",
            headers=headers,
            json={"title": "Q4 Exec Report", "date_range_label": "Q4"},
        )
        assert rep.status_code == 200
        sched = client.post(
            "/api/executive/schedules",
            headers=headers,
            json={"frequency": "weekly"},
        )
        assert sched.status_code == 200

        # Cross-tenant executive reports must not leak
        other_reps = client.get("/api/executive/reports", headers=other_headers).json()
        assert all(r["id"] != rep.json()["id"] for r in other_reps)


def test_phase8_cost_budget_caching_and_crash_recovery():
    with TestClient(app) as client:
        h = _auth(client)
        headers = {"Authorization": h["Authorization"], "X-Organization-Id": h["org_id"]}

        inv = client.post(
            "/api/investigations",
            headers=headers,
            json={"name": "Durable Recovery Test"},
        ).json()
        inv_id = inv["id"]

        # 1. Cost routing, usage recording & budget enforcement
        route = cost_routing_service.route_task("arithmetic")
        assert route["route"] == "deterministic_engine"

        b_res = client.post(
            f"/api/investigations/{inv_id}/budget",
            headers=headers,
            json={"max_tokens": 500, "max_model_calls": 2, "max_cost_usd": 1.0},
        )
        assert b_res.status_code == 200

        db = SessionLocal()
        try:
            cost_routing_service.record_usage(db, h["org_id"], inv_id, "synthesis", "openai", "gpt-4o-mini", 300, 300, 120.0)
            with pytest.raises(HTTPException) as exc_info:
                cost_routing_service.check_budget(db, h["org_id"], inv_id)
            assert exc_info.value.status_code == 429

            # Tenant-safe caching
            cost_routing_service.set_cached(db, h["org_id"], "claims", "sample text", {"ok": True})
            assert cost_routing_service.get_cached(db, h["org_id"], "claims", "sample text") == {"ok": True}
            assert cost_routing_service.get_cached(db, "ORG-OTHER", "claims", "sample text") is None

            # 2. Worker lease expiration & crash recovery (preserving completed tasks)
            plan_id = f"PLN-{uuid.uuid4().hex[:6]}"
            db.add(InvestigationPlan(id=plan_id, organization_id=h["org_id"], investigation_id=inv_id, mode="assisted", status="running"))
            t_done = InvestigationPlanTask(
                id=f"TSK-{uuid.uuid4().hex[:6]}", organization_id=h["org_id"], plan_id=plan_id,
                investigation_id=inv_id, task_order=1, stage_group=1, agent_id="financial_agent",
                task_name="Done Task", status="completed",
            )
            t_crashed = InvestigationPlanTask(
                id=f"TSK-{uuid.uuid4().hex[:6]}", organization_id=h["org_id"], plan_id=plan_id,
                investigation_id=inv_id, task_order=2, stage_group=2, agent_id="evidence_agent",
                task_name="Crashed Task", status="running",
            )
            db.add_all([t_done, t_crashed])
            db.add(
                AgentWorkerLease(
                    id=f"LSE-{uuid.uuid4().hex[:6]}",
                    organization_id=h["org_id"],
                    investigation_id=inv_id,
                    task_id=t_crashed.id,
                    worker_id="worker-1",
                    status="active",
                    lease_expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
                )
            )
            db.commit()
        finally:
            db.close()

        rec_res = client.post(f"/api/orchestrator/{inv_id}/recover", headers=headers)
        assert rec_res.status_code == 200
        body = rec_res.json()
        assert body["recovered"] is True
        assert body["expired_leases_cleared"] == 1
        assert len(body["preserved_completed_task_ids"]) == 1
        assert len(body["reset_task_ids"]) == 1


def test_phase8_sse_last_event_id_replay():
    async def _run():
        scope = f"SSE-{uuid.uuid4().hex[:6]}"
        streaming_service.reset_audit_stream(scope)
        await streaming_service.emit(scope, "agent_task_started", {"step": 1})
        await streaming_service.emit(scope, "agent_task_completed", {"step": 2})
        await streaming_service.emit(scope, "investigation_completed", {"step": 3})

        frames = []
        async for chunk in streaming_service.subscribe(scope, last_event_id=1):
            frames.append(chunk)
        assert len(frames) == 2
        assert "id: 2" in frames[0]
        assert "id: 3" in frames[1]

    asyncio.run(_run())
