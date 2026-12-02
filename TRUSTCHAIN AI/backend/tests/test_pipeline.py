import time
import uuid
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import app


def _auth_headers(client: TestClient) -> dict[str, str]:
    email = f"auditor_{uuid.uuid4().hex[:6]}@trustchain.test"
    r = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Test Auditor",
            "password": "StrongPassword123!",
            "organization_name": f"Test Org {uuid.uuid4().hex[:4]}",
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    org_id = data["user"]["organizations"][0]["organization_id"]
    return {
        "Authorization": f"Bearer {data['access_token']}",
        "X-Organization-Id": org_id,
    }


def test_health_and_provider_status():
    with TestClient(app) as client:
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

        p = client.get("/api/settings/provider")
        assert p.status_code == 200
        assert "active_mode" in p.json()


def test_upload_and_full_audit_pipeline():
    sample_path = Path(__file__).resolve().parents[2] / "samples" / "q4_operations_cost_audit_sample.txt"
    assert sample_path.exists()

    with TestClient(app) as client:
        headers = _auth_headers(client)
        with open(sample_path, "rb") as f:
            up = client.post(
                "/api/audits/upload",
                headers=headers,
                files={"file": ("q4_operations_cost_audit_sample.txt", f, "text/plain")},
            )
        assert up.status_code == 200, up.text
        audit_id = up.json()["id"]
        assert up.json()["processing_status"] == "queued"

        start = client.post(f"/api/audits/{audit_id}/start", headers=headers)
        assert start.status_code == 200

        # Poll until completed
        status = "processing"
        for _ in range(40):
            detail = client.get(f"/api/audits/{audit_id}", headers=headers)
            assert detail.status_code == 200
            status = detail.json()["processing_status"]
            if status in ("completed", "failed"):
                break
            time.sleep(0.25)

        assert status == "completed"

        results = client.get(f"/api/audits/{audit_id}/results", headers=headers)
        assert results.status_code == 200
        body = results.json()
        assert body["audit"]["page_count"] == 5
        assert len(body["claims"]) >= 4
        assert len(body["evidence"]) >= 1
        assert len(body["issues"]) >= 1  # Should catch ₹18 lakh vs ₹12 lakh
        assert len(body["missing_information"]) >= 1
        assert body["audit"]["assessment"] in ("Review required", "Significant concerns", "Evidence-supported")

        # --- PHASE 2 TESTS ---
        graph = client.get(f"/api/audits/{audit_id}/graph", headers=headers)
        assert graph.status_code == 200
        g_data = graph.json()
        node_types = {n["node_type"] for n in g_data["nodes"]}
        assert "report" in node_types
        assert "claim" in node_types
        assert "source" in node_types
        assert "assessment" in node_types
        assert len(g_data["edges"]) >= 4

        prov = client.get(f"/api/audits/{audit_id}/provenance", headers=headers)
        assert prov.status_code == 200
        p_data = prov.json()
        assert len(p_data["sources"]) >= 1
        assert p_data["sources"][0]["verification_status"] == "Not independently verified"
        assert len(p_data["claim_provenance"]) == len(body["claims"])

        page_res = client.get(f"/api/audits/{audit_id}/pages/2", headers=headers)
        assert page_res.status_code == 200
        assert len(page_res.json()["chunks"]) >= 1

        trace = client.get(f"/api/audits/{audit_id}/trace", headers=headers)
        assert trace.status_code == 200
        t_data = trace.json()
        assert t_data["audit_id"] == audit_id
        assert t_data["document_hash"]
        assert len(t_data["events"]) >= 2

        first_claim = body["claims"][0]
        fb_create = client.post(
            f"/api/audits/{audit_id}/feedback",
            headers=headers,
            json={
                "finding_id": first_claim["id"],
                "finding_code": first_claim["claim_code"],
                "finding_type": "claim",
                "feedback_category": "Finding confirmed",
                "reviewer_comment": "Verified against Q4 ledger.",
                "reviewer_identifier": "QA Auditor",
                "verification_status": "Verified",
            },
        )
        assert fb_create.status_code == 200
        fb_list = client.get(f"/api/audits/{audit_id}/feedback", headers=headers)
        assert fb_list.status_code == 200
        assert len(fb_list.json()) >= 1

        analytics = client.get("/api/feedback/analytics", headers=headers)
        assert analytics.status_code == 200
        a_data = analytics.json()
        assert a_data["total_findings_reviewed"] >= 1
        assert a_data["confirmed_findings"] >= 1
        assert a_data["precision"] is not None

        pdf_res = client.get(f"/api/audits/{audit_id}/export/pdf", headers=headers)
        assert pdf_res.status_code == 200
        assert pdf_res.headers["content-type"] == "application/pdf"
        assert pdf_res.content[:4] == b"%PDF"

        # --- PHASE 3 TESTS ---
        sem_ev = client.get(f"/api/audits/{audit_id}/semantic-evidence", headers=headers)
        assert sem_ev.status_code == 200
        ev_items = sem_ev.json()
        assert len(ev_items) >= 1
        assert ev_items[0]["hybrid_score"] is not None
        assert ev_items[0]["nli_label"] in ("Entailment", "Contradiction", "Neutral")

        ver_summary = client.get(f"/api/audits/{audit_id}/verification", headers=headers)
        assert ver_summary.status_code == 200
        assert ver_summary.json()["total_pairs"] == len(ev_items)

        eq_res = client.get(f"/api/audits/{audit_id}/extraction-quality", headers=headers)
        assert eq_res.status_code == 200
        assert "ocr_used" in eq_res.json()

        v_src = client.post(f"/api/audits/{audit_id}/verify-sources", headers=headers)
        assert v_src.status_code == 200
        assert len(v_src.json()) >= 1

        reg = client.get("/api/models", headers=headers)
        assert reg.status_code == 200
        assert "embedding_backend" in reg.json()
        assert "nli_backend" in reg.json()

        ev1 = client.post("/api/models/evaluate", headers=headers)
        ev2 = client.post("/api/models/evaluate", headers=headers)
        assert ev1.status_code == 200 and ev2.status_code == 200

        cal = client.get("/api/models/calibration", headers=headers)
        assert cal.status_code == 200
        assert cal.json()["sample_size"] >= 1
        assert cal.json()["brier_score"] is not None

        comp = client.get("/api/models/compare", headers=headers)
        assert comp.status_code == 200
        assert comp.json()["comparable"] is True


def test_semantic_retrieval_differently_worded_evidence():
    from app.services.document_service import ExtractedChunk
    from app.services.semantic_retrieval_service import semantic_retrieval_service

    chunks = [
        ExtractedChunk(
            chunk_index=1,
            page_number=2,
            section_title="Energy",
            text="The proposed solar installation is expected to lower the institution's yearly power bills substantially.",
            char_count=100,
        ),
        ExtractedChunk(
            chunk_index=2,
            page_number=3,
            section_title="Parking",
            text="Campus parking permits will be digitized using license plate recognition cameras.",
            char_count=85,
        ),
    ]
    results = semantic_retrieval_service.retrieve_for_claims(
        claim_texts=["The project will reduce annual electricity expenditure by 60%."],
        chunks=chunks,
        top_k=1,
    )
    assert len(results[0]) == 1
    assert results[0][0].chunk.chunk_index == 1
    assert results[0][0].semantic_score > 0.1
    assert results[0][0].hybrid_score > 0.08


def test_phase4_multi_doc_assistant_version_risk_and_approval():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        # 1. Create Investigation Workspace
        inv_res = client.post(
            "/api/investigations",
            headers=headers,
            json={"name": "Solar Campus Multi-Doc Audit", "description": "Phase 4 integration test"},
        )
        assert inv_res.status_code == 200
        inv_id = inv_res.json()["id"]

        doc_a = b"[Page 1]\nProject Proposal V1\nTotal project cost is Rs. 40 lakh for the solar campus installation.\nAnnual savings = Rs. 12 lakh per year."
        doc_b = b"[Page 1]\nVendor Quotation\nTotal project cost is Rs. 45 lakh for the solar campus installation.\nEquipment warranty is 10 years."

        up_a = client.post(
            f"/api/investigations/{inv_id}/documents",
            headers=headers,
            files={"file": ("proposal_v1.txt", doc_a, "text/plain")},
            data={"document_role": "Project Proposal"},
        )
        up_b = client.post(
            f"/api/investigations/{inv_id}/documents",
            headers=headers,
            files={"file": ("vendor_quote.txt", doc_b, "text/plain")},
            data={"document_role": "Vendor Quotation"},
        )
        assert up_a.status_code == 200 and up_b.status_code == 200
        audit_a_id = up_a.json()["audit_id"]
        audit_b_id = up_b.json()["audit_id"]

        # 2. Run Multi-Doc Analysis
        an = client.post(f"/api/investigations/{inv_id}/analyze", headers=headers)
        assert an.status_code == 200

        status = "processing"
        for _ in range(40):
            st_res = client.get(f"/api/investigations/{inv_id}", headers=headers)
            assert st_res.status_code == 200
            status = st_res.json()["processing_status"]
            if status in ("completed", "failed"):
                break
            time.sleep(0.25)
        assert status == "completed"

        # 3. Verify Cross-Document Findings & Graph
        res = client.get(f"/api/investigations/{inv_id}/results", headers=headers)
        assert res.status_code == 200
        findings = res.json()["findings"]
        assert len(findings) >= 1

        graph = client.get(f"/api/investigations/{inv_id}/graph", headers=headers)
        assert graph.status_code == 200
        assert len(graph.json()["nodes"]) >= 3

        # 4. Conversational AI Audit Assistant
        chat = client.post(
            f"/api/investigations/{inv_id}/chat",
            headers=headers,
            json={"question": "What are the biggest issues and project cost conflicts?"},
        )
        assert chat.status_code == 200
        msgs = chat.json()["messages"]
        assert len(msgs) == 2
        assert msgs[1]["role"] == "assistant"
        assert len(msgs[1]["citations"]) >= 1

        # 5. Document Version Comparison
        ver = client.post(
            f"/api/documents/{audit_a_id}/versions",
            headers=headers,
            json={"version_label": "V1", "notes": "Initial proposal"},
        )
        assert ver.status_code == 200

        cmp_res = client.post(
            "/api/documents/compare",
            headers=headers,
            json={"source_audit_id": audit_a_id, "target_audit_id": audit_b_id},
        )
        assert cmp_res.status_code == 200
        assert len(cmp_res.json()["claim_changes"]) >= 1

        # 6. Risk Intelligence, Override, Human Review & Approval
        risks = client.get(f"/api/investigations/{inv_id}/risks", headers=headers)
        assert risks.status_code == 200
        assert len(risks.json()["prioritized_findings"]) >= 1

        first_finding_id = findings[0]["id"]
        ov = client.post(
            f"/api/findings/{first_finding_id}/risk-override",
            headers=headers,
            json={"risk_category": "Critical", "reason": "Material cost variance"},
        )
        assert ov.status_code == 200
        assert ov.json()["risk_category"] == "Critical"

        rev = client.post(
            f"/api/findings/{first_finding_id}/review",
            headers=headers,
            json={"review_status": "Under review", "assigned_reviewer": "Finance Lead"},
        )
        assert rev.status_code == 200
        assert rev.json()["review_status"] == "Under review"

        app_res = client.post(
            f"/api/investigations/{inv_id}/approval",
            headers=headers,
            json={"approval_status": "Approval with conditions", "comment": "Clarify ₹40L vs ₹45L"},
        )
        assert app_res.status_code == 200
        assert app_res.json()["new_status"] == "Approval with conditions"

        trace = client.get(f"/api/audits/{inv_id}/trace", headers=headers)
        assert trace.status_code == 200
        assert len(trace.json()["events"]) >= 4
