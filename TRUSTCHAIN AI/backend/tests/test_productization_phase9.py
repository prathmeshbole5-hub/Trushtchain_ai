import json
import uuid
from fastapi.testclient import TestClient
from app.database.session import SessionLocal
from app.main import app
from app.models.phase9 import ConnectorConfig
from app.services.connector_service import decrypt_credentials
from app.services.streaming_service import streaming_service


def _register_user(client: TestClient, org_name: str):
    email = f"p9_{uuid.uuid4().hex[:6]}@phase9.test"
    r = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Phase 9 Lead",
            "password": "StrongPassword123!",
            "organization_name": org_name,
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    return {
        "email": email,
        "token": d["access_token"],
        "org_id": d["user"]["organizations"][0]["organization_id"],
        "headers": {
            "Authorization": f"Bearer {d['access_token']}",
            "X-Organization-Id": d["user"]["organizations"][0]["organization_id"],
        },
    }


def _create_role_user(client: TestClient, admin_headers: dict, org_id: str, role: str):
    email = f"{role.lower().replace(' ', '_')}_{uuid.uuid4().hex[:6]}@phase9.test"
    inv = client.post(
        f"/api/organizations/{org_id}/members",
        headers=admin_headers,
        json={"email": email, "role": role},
    )
    assert inv.status_code == 200, inv.text
    reset_req = client.post("/api/auth/password-reset-request", json={"email": email})
    tok = reset_req.json()["dev_reset_token"]
    client.post("/api/auth/password-reset-confirm", json={"reset_token": tok, "new_password": "RolePassword123!"})
    login = client.post("/api/auth/login", json={"email": email, "password": "RolePassword123!"}).json()
    return {
        "email": email,
        "headers": {
            "Authorization": f"Bearer {login['access_token']}",
            "X-Organization-Id": org_id,
        },
    }


def test_phase9_validation_datasets_import_export_annotations_and_regression():
    with TestClient(app) as client:
        org_a = _register_user(client, "P9 Eval Org A")
        org_b = _register_user(client, "P9 Eval Org B")
        viewer = _create_role_user(client, org_a["headers"], org_a["org_id"], "Viewer")
        auditor = _create_role_user(client, org_a["headers"], org_a["org_id"], "Auditor")

        # 1. Seed 5-domain real-world validation datasets
        seeded = client.post("/api/evaluation/datasets/seed-real-world", headers=org_a["headers"], json={})
        assert seeded.status_code == 200, seeded.text
        seeded_list = seeded.json()
        assert len(seeded_list) == 5
        assert {d["domain"] for d in seeded_list} == {
            "financial",
            "legal_compliance",
            "scientific_research",
            "business_operations",
            "technical_engineering",
        }
        fin_ds_id = next(d["id"] for d in seeded_list if d["domain"] == "financial")

        # 2. Export JSON & CSV and verify cross-tenant isolation
        exp_json = client.get(f"/api/evaluation/datasets/{fin_ds_id}/export/json", headers=org_a["headers"])
        assert exp_json.status_code == 200
        assert len(exp_json.json()["samples"]) >= 4

        exp_csv = client.get(f"/api/evaluation/datasets/{fin_ds_id}/export/csv", headers=org_a["headers"])
        assert exp_csv.status_code == 200
        assert "sample_code,domain" in exp_csv.text

        cross_exp = client.get(f"/api/evaluation/datasets/{fin_ds_id}/export/json", headers=org_b["headers"])
        assert cross_exp.status_code == 404

        # 3. Safe CSV Import validation (reject bad CSV, accept valid CSV)
        bad_csv = client.post(
            "/api/evaluation/datasets/import",
            headers=org_a["headers"],
            files={"file": ("bad.csv", b"col1,col2\n1,2\n", "text/csv")},
            data={"dataset_key": "bad_ds", "name": "Bad", "domain": "financial", "version": "1.0"},
        )
        assert bad_csv.status_code == 400

        csv_bytes = (
            b"sample_code,domain,source_document,page_number,input_text,evidence_passage,expected_label,severity,citation_expected\n"
            b"IMP-01,financial,imp.txt,1,\"Subtotal $100, Tax $10, Total $110\",\"Subtotal $100 + Tax $10 = $110\",Supported claim,Low,imp.txt p.1\n"
        )
        imp = client.post(
            "/api/evaluation/datasets/import",
            headers=org_a["headers"],
            files={"file": ("valid.csv", csv_bytes, "text/csv")},
            data={"dataset_key": "imp_fin_v1", "name": "Imported Fin", "domain": "financial", "version": "1.0", "split": "test"},
        )
        assert imp.status_code == 200, imp.text

        # 4. Annotation permission & non-overwriting approval history
        ds_list = client.get("/api/evaluation/datasets", headers=org_a["headers"]).json()
        fin_ds = next(d for d in ds_list if d["id"] == fin_ds_id)
        sample_id = fin_ds["samples"][0]["id"]

        # Viewer cannot annotate (403)
        v_ann = client.post(
            f"/api/evaluation/datasets/{fin_ds_id}/annotations",
            headers=viewer["headers"],
            json={"sample_id": sample_id, "ground_truth_label": "Supported claim", "status": "Annotated"},
        )
        assert v_ann.status_code == 403

        # Auditor cannot mark Approved (403, lacks approve_investigation)
        a_ann = client.post(
            f"/api/evaluation/datasets/{fin_ds_id}/annotations",
            headers=auditor["headers"],
            json={"sample_id": sample_id, "ground_truth_label": "Supported claim", "status": "Approved"},
        )
        assert a_ann.status_code == 403

        # Org Admin approves annotation, then submits a superseding revision -> historical preserved
        ann1 = client.post(
            f"/api/evaluation/datasets/{fin_ds_id}/annotations",
            headers=org_a["headers"],
            json={
                "sample_id": sample_id,
                "ground_truth_label": "Supported claim",
                "status": "Approved",
                "citation_correct": True,
                "claim_correct": True,
                "reviewer_notes": "Initial approval",
            },
        )
        assert ann1.status_code == 200
        ann1_id = ann1.json()["id"]

        ann2 = client.post(
            f"/api/evaluation/datasets/{fin_ds_id}/annotations",
            headers=org_a["headers"],
            json={
                "sample_id": sample_id,
                "ground_truth_label": "Correct claim",
                "status": "Annotated",
                "reviewer_notes": "Refined label",
            },
        )
        assert ann2.status_code == 200
        assert ann2.json()["supersedes_annotation_id"] == ann1_id

        # 5. Run evaluations & regression comparison
        r1 = client.post("/api/evaluation/runs", headers=org_a["headers"], json={"dataset_id": fin_ds_id, "workflow_name": "phase6_single_engine"})
        r2 = client.post("/api/evaluation/runs", headers=org_a["headers"], json={"dataset_id": fin_ds_id, "workflow_name": "phase8_verified"})
        assert r1.status_code == 200 and r2.status_code == 200
        m2 = r2.json()["metrics"]
        assert "precision" in m2 and "recall" in m2 and "f1" in m2
        assert "evidence_retrieval_precision" in m2 and "citation_accuracy" in m2
        assert "calibration" in m2 and "brier_score" in m2["calibration"]
        assert m2["insufficient_sample_size"] is True  # n=5 < 10

        cmp = client.get("/api/evaluation/compare", headers=org_a["headers"])
        assert cmp.status_code == 200
        assert cmp.json()["comparable"] is True
        assert cmp.json()["auto_promote_allowed"] is False  # blocked because n < 20


def test_phase9_connectors_security_cross_tenant_and_backup():
    with TestClient(app) as client:
        org_a = _register_user(client, "P9 Sec Org A")
        org_b = _register_user(client, "P9 Sec Org B")
        viewer = _create_role_user(client, org_a["headers"], org_a["org_id"], "Viewer")

        # 1. Connectors registry, encryption & RBAC
        con_list = client.get("/api/connectors", headers=org_a["headers"])
        assert con_list.status_code == 200
        assert len(con_list.json()) == 5
        assert all(c["status"] in ("Not Connected", "Planned") for c in con_list.json())

        # Viewer cannot configure connector
        v_cfg = client.post(
            "/api/connectors/configure",
            headers=viewer["headers"],
            json={"connector_type": "enterprise_repo", "credentials": {"api_key": "secret-123"}},
        )
        assert v_cfg.status_code == 403

        # Unconfigured OAuth provider must not simulate success
        oauth_fail = client.post(
            "/api/connectors/configure",
            headers=org_a["headers"],
            json={"connector_type": "google_drive", "credentials": {"access_token": "fake"}},
        )
        assert oauth_fail.status_code == 400

        # Configure enterprise_repo with encrypted credentials -> verify DB stores ciphertext only
        ent = client.post(
            "/api/connectors/configure",
            headers=org_a["headers"],
            json={"connector_type": "enterprise_repo", "credentials": {"access_key": "AKIA-SECRET-99"}},
        )
        assert ent.status_code == 200
        con_id = ent.json()["id"]
        assert ent.json()["has_encrypted_credentials"] is True

        db = SessionLocal()
        try:
            row = db.query(ConnectorConfig).filter(ConnectorConfig.id == con_id).first()
            assert row is not None and row.encrypted_credentials is not None
            assert "AKIA-SECRET-99" not in row.encrypted_credentials
            assert decrypt_credentials(row.encrypted_credentials)["access_key"] == "AKIA-SECRET-99"
        finally:
            db.close()

        # Cross-tenant disconnect must fail (404 in org_b scope)
        cross_dis = client.post(f"/api/connectors/{con_id}/disconnect", headers=org_b["headers"])
        assert cross_dis.status_code == 404

        dis = client.post(f"/api/connectors/{con_id}/disconnect", headers=org_a["headers"])
        assert dis.status_code == 200 and dis.json()["status"] == "Revoked"

        # 2. Cross-tenant checks on newly secured Phase 1-4 routes
        up = client.post(
            "/api/audits/upload",
            headers=org_a["headers"],
            files={"file": ("tenant_a.txt", b"Q4 Revenue is $500,000.", "text/plain")},
        )
        assert up.status_code == 200
        audit_id = up.json()["id"]

        assert client.get(f"/api/audits/{audit_id}/feedback", headers=org_b["headers"]).status_code == 403
        assert client.get(f"/api/audits/{audit_id}/extraction-quality", headers=org_b["headers"]).status_code == 403
        assert client.get(f"/api/audits/{audit_id}/quality-summary", headers=org_b["headers"]).status_code == 403
        assert client.get(f"/api/audits/{audit_id}/export/csv", headers=org_b["headers"]).status_code == 403
        assert client.get(f"/api/documents/{audit_id}/versions", headers=org_b["headers"]).status_code == 403

        # 3. Backup & checksummed restore verification + tamper detection
        bkp = client.post("/api/ops/backup", headers=org_a["headers"])
        assert bkp.status_code == 200
        bkp_data = bkp.json()

        ver_ok = client.post(
            "/api/ops/backup/verify",
            headers=org_a["headers"],
            json={"backup_filename": bkp_data["path"], "expected_sha256": bkp_data["sha256"]},
        )
        assert ver_ok.status_code == 200 and ver_ok.json()["verified"] is True

        ver_bad = client.post(
            "/api/ops/backup/verify",
            headers=org_a["headers"],
            json={"backup_filename": bkp_data["path"], "expected_sha256": "0" * 64},
        )
        assert ver_bad.status_code == 200 and ver_bad.json()["verified"] is False


def test_phase9_onboarding_demo_reset_security_perf_and_readiness():
    with TestClient(app) as client:
        org_a = _register_user(client, "P9 Demo & Readiness Org")

        # 1. Onboarding per-user state
        ob1 = client.get("/api/onboarding/status", headers=org_a["headers"])
        assert ob1.status_code == 200 and ob1.json()["should_show"] is True
        ob2 = client.post("/api/onboarding/progress", headers=org_a["headers"], json={"step": 6, "completed": True})
        assert ob2.status_code == 200 and ob2.json()["should_show"] is False

        # 2. Upload a real user audit first (must survive demo reset)
        real_up = client.post(
            "/api/audits/upload",
            headers=org_a["headers"],
            files={"file": ("real_customer_report.txt", b"Real customer audit content.", "text/plain")},
        )
        assert real_up.status_code == 200
        real_audit_id = real_up.json()["id"]

        # 3. End-to-End Synthetic Demo + 15-section PDF & CSV export
        demo = client.post("/api/demo/run", headers=org_a["headers"])
        assert demo.status_code == 200, demo.text
        d_data = demo.json()
        assert d_data["label"] == "SYNTHETIC DEMONSTRATION DATA"
        assert d_data["claims_count"] >= 4
        assert d_data["issues_count"] >= 1
        assert d_data["pdf_report_bytes"] > 1000

        # Quality summary & exports for demo audit and demo investigation
        qs = client.get(f"/api/audits/{d_data['audit_id']}/quality-summary", headers=org_a["headers"])
        assert qs.status_code == 200
        assert "finding_provenance" in qs.json()

        inv_pdf = client.get(f"/api/investigations/{d_data['investigation_id']}/export/pdf", headers=org_a["headers"])
        assert inv_pdf.status_code == 200 and inv_pdf.content[:4] == b"%PDF"
        inv_csv = client.get(f"/api/investigations/{d_data['investigation_id']}/export/csv", headers=org_a["headers"])
        assert inv_csv.status_code == 200 and "investigation_id,finding_code" in inv_csv.text

        # Demo reset removes synthetic demo only, preserving real user audit
        rst = client.post("/api/demo/reset", headers=org_a["headers"])
        assert rst.status_code == 200 and rst.json()["deleted_demo_audits"] >= 1
        assert client.get(f"/api/audits/{real_audit_id}", headers=org_a["headers"]).status_code == 200

        # 4. Security validation, Performance benchmark & Launch Readiness
        sec = client.post("/api/security/validate", headers=org_a["headers"])
        assert sec.status_code == 200 and sec.json()["all_passed"] is True

        perf = client.post("/api/performance/run", headers=org_a["headers"], json={})
        assert perf.status_code == 200 and "measured_summary" in perf.json()

        rd = client.get("/api/readiness/summary", headers=org_a["headers"])
        assert rd.status_code == 200
        rd_json = rd.json()
        assert len(rd_json["items"]) == 38
        assert any(b for b in rd_json["blockers"])  # dev environment blocker honestly reported

        # 5. Audit SSE replay test
        sse_id = f"AUD-SSE-{uuid.uuid4().hex[:6]}"
        import asyncio

        async def _emit():
            streaming_service.reset_audit_stream(sse_id)
            await streaming_service.emit(sse_id, "stage_started", {"stage_key": "s1"})
            await streaming_service.emit(sse_id, "audit_completed", {"assessment": "Review required"})

        asyncio.run(_emit())

        async def _collect():
            chunks = []
            async for item in streaming_service.subscribe(sse_id, last_event_id=1):
                chunks.append(item)
            return chunks

        replayed = asyncio.run(_collect())
        assert len(replayed) == 1 and "audit_completed" in replayed[0]
