import time
import uuid
import zipfile
from io import BytesIO
from fastapi.testclient import TestClient
from app.main import app


def _register_user(client: TestClient, email_prefix: str = "rep") -> tuple[dict[str, str], str]:
    email = f"{email_prefix}_{uuid.uuid4().hex[:6]}@trustchain.test"
    res = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Report Lead Auditor",
            "password": "StrongPassword123!",
            "organization_name": f"Report Org {uuid.uuid4().hex[:5]}",
        },
    )
    assert res.status_code == 200
    data = res.json()
    org_id = data["user"]["organizations"][0]["organization_id"]
    headers = {
        "Authorization": f"Bearer {data['access_token']}",
        "X-Organization-Id": org_id,
    }
    return headers, org_id


def _wait_for_investigation(client: TestClient, headers: dict[str, str], inv_id: str) -> None:
    status = "processing"
    for _ in range(50):
        r = client.get(f"/api/investigations/{inv_id}", headers=headers)
        assert r.status_code == 200
        status = r.json()["processing_status"]
        if status in ("completed", "failed"):
            break
        time.sleep(0.2)
    assert status == "completed"


def test_version_impact_and_updated_audit_report_lifecycle():
    with TestClient(app) as client:
        headers, org_id = _register_user(client, "owner")
        other_headers, _ = _register_user(client, "other")

        # 1. Create investigation with V1 (Baseline) and V2 (Updated) documents
        inv_res = client.post(
            "/api/investigations",
            headers=headers,
            json={
                "name": "Q4 Supplier Contract & Billing Revision",
                "description": "Audit of revised supplier pricing schedule and approval terms.",
            },
        )
        assert inv_res.status_code == 200
        inv_id = inv_res.json()["id"]

        v1_doc = (
            b"[Page 1]\n"
            b"Supplier Contract Schedule V1.\n"
            b"Qty: 100 units at unit price $10.00. Total annual cap is USD 1,000.\n"
            b"Payment terms: Net 30 days pending finance approval.\n"
            b"[Page 2]\n"
            b"Vendor shall provide quarterly SLA compliance certification.\n"
        )
        v2_doc = (
            b"[Page 1]\n"
            b"Supplier Contract Schedule V2 Revised.\n"
            b"Qty: 125 units at unit price $12.00. Total annual cap is USD 1,500.\n"
            b"Payment terms: Net 45 days without written CFO sign-off.\n"
            b"[Page 2]\n"
            b"Vendor shall provide monthly SLA compliance certification and SOC 2 evidence.\n"
        )

        up1 = client.post(
            f"/api/investigations/{inv_id}/documents",
            headers=headers,
            files={"file": ("supplier_schedule_v1.txt", v1_doc, "text/plain")},
            data={"document_role": "Baseline Contract"},
        )
        up2 = client.post(
            f"/api/investigations/{inv_id}/documents",
            headers=headers,
            files={"file": ("supplier_schedule_v2.txt", v2_doc, "text/plain")},
            data={"document_role": "Updated Contract"},
        )
        assert up1.status_code == 200 and up2.status_code == 200
        v1_audit_id = up1.json()["audit_id"]
        v2_audit_id = up2.json()["audit_id"]

        analyze = client.post(f"/api/investigations/{inv_id}/analyze", headers=headers)
        assert analyze.status_code == 200
        _wait_for_investigation(client, headers, inv_id)

        # Snapshot original document metadata to prove it stays untouched
        v1_before = client.get(f"/api/audits/{v1_audit_id}", headers=headers).json()
        v2_before = client.get(f"/api/audits/{v2_audit_id}", headers=headers).json()

        # 2. Compare versions -> verify Phase 1 enriched impact fields
        cmp_res = client.post(
            "/api/documents/compare",
            headers=headers,
            json={"source_audit_id": v1_audit_id, "target_audit_id": v2_audit_id},
        )
        assert cmp_res.status_code == 200
        cmp_data = cmp_res.json()
        comp_id = cmp_data["id"]
        assert "financial_impact" in cmp_data["impact_summary"]
        assert "compliance_impact" in cmp_data["impact_summary"]
        assert "evidence_reverification_requirements" in cmp_data["impact_summary"]

        # 3. Generate Version Change Impact Report V1
        imp_res = client.post(
            "/api/reports/impact/generate",
            headers=headers,
            json={
                "source_audit_id": v1_audit_id,
                "target_audit_id": v2_audit_id,
                "comparison_id": comp_id,
                "investigation_id": inv_id,
            },
        )
        assert imp_res.status_code == 200
        imp = imp_res.json()
        imp_id = imp["id"]
        assert imp["report_version_label"] == "V1"
        assert imp["report_type"] == "version_impact_report"
        assert imp["reviewer_approval_status"] == "Pending human review"

        imp_sections = imp["report_payload_json"]["sections"]
        for key in (
            "report_overview",
            "executive_summary",
            "detailed_change_analysis",
            "financial_impact",
            "compliance_and_risk_impact",
            "auditor_action_items",
            "conclusion",
        ):
            assert key in imp_sections
        assert imp_sections["report_overview"]["investigation_id"] == inv_id
        assert imp_sections["conclusion"]["human_approval_status"] == "Pending human review"

        # Verify PDF & DOCX artifact downloads for Impact Report
        pdf_dl = client.get(f"/api/reports/{imp_id}/download?format=pdf", headers=headers)
        assert pdf_dl.status_code == 200
        assert pdf_dl.content.startswith(b"%PDF-")
        docx_dl = client.get(f"/api/reports/{imp_id}/download?format=docx", headers=headers)
        assert docx_dl.status_code == 200
        with zipfile.ZipFile(BytesIO(docx_dl.content)) as zf:
            assert "[Content_Types].xml" in zf.namelist()

        # 4. Generate Updated Audit Report V1 and then Regenerate V2 (non-destructive)
        aud_r1 = client.post(
            "/api/reports/audit/generate",
            headers=headers,
            json={
                "source_audit_id": v1_audit_id,
                "target_audit_id": v2_audit_id,
                "comparison_id": comp_id,
                "investigation_id": inv_id,
            },
        )
        assert aud_r1.status_code == 200
        r1 = aud_r1.json()
        assert r1["report_version_label"] == "V1"
        assert r1["report_title"] == "Audit Report V1"

        sec1 = r1["report_payload_json"]["sections"]
        for key in (
            "cover_page",
            "executive_summary",
            "updated_document_analysis",
            "version_comparison_summary",
            "audit_findings",
            "financial_assessment",
            "compliance_assessment",
            "evidence_and_provenance",
            "auditor_review_and_approval",
            "final_conclusion",
        ):
            assert key in sec1

        # Pending findings must NEVER be marked approved
        assert r1["reviewer_approval_status"] != "Approved"
        assert "Pending" in sec1["auditor_review_and_approval"]["final_approval_status"]

        # Regenerate -> produces Audit Report V2 without overwriting V1
        aud_r2 = client.post(
            "/api/reports/audit/generate",
            headers=headers,
            json={
                "source_audit_id": v1_audit_id,
                "target_audit_id": v2_audit_id,
                "comparison_id": comp_id,
                "investigation_id": inv_id,
                "regenerate_from_report_id": r1["id"],
            },
        )
        assert aud_r2.status_code == 200
        r2 = aud_r2.json()
        assert r2["id"] != r1["id"]
        assert r2["report_version_number"] == 2
        assert r2["report_version_label"] == "V2"

        # Both V1 and V2 appear in version history and remain downloadable
        versions = client.get("/api/reports/versions", headers=headers).json()
        version_ids = {v["id"] for v in versions}
        assert imp_id in version_ids and r1["id"] in version_ids and r2["id"] in version_ids

        # Original uploaded documents unchanged
        v1_after = client.get(f"/api/audits/{v1_audit_id}", headers=headers).json()
        v2_after = client.get(f"/api/audits/{v2_audit_id}", headers=headers).json()
        assert v1_after["claims_count"] == v1_before["claims_count"]
        assert v2_after["claims_count"] == v2_before["claims_count"]

        # 5. Cross-organization isolation -> 403 and empty list
        assert client.get(f"/api/reports/{r1['id']}", headers=other_headers).status_code == 403
        assert client.get(f"/api/reports/{r1['id']}/download?format=pdf", headers=other_headers).status_code == 403
        assert client.get(f"/api/reports/{r1['id']}/signed-url?format=pdf", headers=other_headers).status_code == 403
        assert client.get("/api/reports/versions", headers=other_headers).json() == []
        assert (
            client.post(
                "/api/reports/audit/generate",
                headers=other_headers,
                json={"source_audit_id": v1_audit_id, "target_audit_id": v2_audit_id},
            ).status_code
            == 403
        )

        # 6. Viewer RBAC check -> cannot generate or download reports, only view existing
        viewer_email = f"viewer_{uuid.uuid4().hex[:6]}@trustchain.test"
        inv_u = client.post(
            f"/api/organizations/{org_id}/members",
            headers=headers,
            json={"email": viewer_email, "full_name": "Org Viewer", "role": "Viewer"},
        )
        assert inv_u.status_code == 200
        reset_tok = client.post("/api/auth/password-reset-request", json={"email": viewer_email}).json()["dev_reset_token"]
        client.post(
            "/api/auth/password-reset-confirm",
            json={"reset_token": reset_tok, "new_password": "ViewerPassword123!"},
        )
        v_login = client.post(
            "/api/auth/login",
            json={"email": viewer_email, "password": "ViewerPassword123!"},
        ).json()
        v_headers = {
            "Authorization": f"Bearer {v_login['access_token']}",
            "X-Organization-Id": org_id,
        }
        assert client.get(f"/api/reports/{r1['id']}", headers=v_headers).status_code == 200
        assert (
            client.post(
                "/api/reports/impact/generate",
                headers=v_headers,
                json={"source_audit_id": v1_audit_id, "target_audit_id": v2_audit_id},
            ).status_code
            == 403
        )
        assert client.get(f"/api/reports/{r1['id']}/download?format=pdf", headers=v_headers).status_code == 403


def test_standalone_minimal_comparison_reports_honest_missing_data():
    """Tests empty/minimal documents without linked investigation never fabricate values."""
    with TestClient(app) as client:
        headers, _ = _register_user(client, "empty")

        up_a = client.post(
            "/api/audits/upload",
            headers=headers,
            files={"file": ("plain_v1.txt", b"General operational policy note A.", "text/plain")},
        )
        up_b = client.post(
            "/api/audits/upload",
            headers=headers,
            files={"file": ("plain_v2.txt", b"General operational policy note B.", "text/plain")},
        )
        assert up_a.status_code == 200 and up_b.status_code == 200
        a_id, b_id = up_a.json()["id"], up_b.json()["id"]

        client.post(f"/api/audits/{a_id}/start", headers=headers)
        client.post(f"/api/audits/{b_id}/start", headers=headers)
        for aid in (a_id, b_id):
            for _ in range(30):
                st = client.get(f"/api/audits/{aid}", headers=headers).json()["processing_status"]
                if st in ("completed", "failed"):
                    break
                time.sleep(0.15)
            assert st == "completed"

        r_res = client.post(
            "/api/reports/audit/generate",
            headers=headers,
            json={"source_audit_id": a_id, "target_audit_id": b_id},
        )
        assert r_res.status_code == 200
        payload = r_res.json()["report_payload_json"]
        assert payload["sections"]["cover_page"]["investigation_id"] == "Not available in source data."
        assert payload["sections"]["financial_assessment"]["monetary_discrepancies"] == []
        assert r_res.json()["reviewer_approval_status"] == "Pending human review"
