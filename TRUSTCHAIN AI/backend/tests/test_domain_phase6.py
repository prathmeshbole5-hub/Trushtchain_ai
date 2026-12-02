import time
import uuid
from fastapi.testclient import TestClient
from app.main import app


def _auth(client: TestClient):
    email = f"dom_{uuid.uuid4().hex[:6]}@phase6.test"
    r = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Domain Auditor",
            "password": "StrongPassword123!",
            "organization_name": f"Domain Org {uuid.uuid4().hex[:4]}",
        },
    )
    assert r.status_code == 200
    d = r.json()
    return {
        "Authorization": f"Bearer {d['access_token']}",
        "X-Organization-Id": d["user"]["organizations"][0]["organization_id"],
    }


def test_phase6_domain_engines_kg_external_and_benchmarks():
    with TestClient(app) as client:
        headers = _auth(client)
        other_headers = _auth(client)

        # 1. Domain registry
        doms = client.get("/api/domains", headers=headers)
        assert doms.status_code == 200
        assert len(doms.json()) == 5

        # 2. Create investigation with Financial + Legal + Research content
        inv = client.post(
            "/api/investigations",
            headers=headers,
            json={"name": "Universal Multi-Domain Audit", "description": "Phase 6 test"},
        ).json()
        inv_id = inv["id"]

        combined_doc = (
            b"[Page 1]\n"
            b"Financial Statement: Subtotal is $1000, Tax is $180, Grand Total is $1180. "
            b"Budget is $5000, Actual is $6000.\n"
            b"Revenue is $10000, Expenses is $4000, Profit is $6000.\n"
            b"[Page 2]\n"
            b"Service Agreement between Acme Corp. and Beta Inc.\n"
            b"Effective Date: January 1, 2026. Governed by the laws of California.\n"
            b"The Vendor shall deliver monthly uptime reports within 5 business days.\n"
            b"Confidentiality and data protection obligations apply.\n"
            b"[Page 3]\n"
            b"Research Study: We hypothesize that automated auditing reduces errors.\n"
            b"Methodology: sample size n = 50. 45 out of 50 (90%) trials succeeded.\n"
            b"Reference DOI: 10.1038/s41586-020-2649-2.\n"
        )
        up = client.post(
            f"/api/investigations/{inv_id}/documents",
            headers=headers,
            files={"file": ("multi_domain_report.txt", combined_doc, "text/plain")},
            data={"document_role": "Comprehensive Report"},
        )
        assert up.status_code == 200
        audit_id = up.json()["audit_id"]

        # Run base analysis so chunks & claims exist
        client.post(f"/api/investigations/{inv_id}/analyze", headers=headers)
        for _ in range(40):
            st = client.get(f"/api/investigations/{inv_id}", headers=headers).json()["processing_status"]
            if st in ("completed", "failed"):
                break
            time.sleep(0.25)
        assert st == "completed"

        # 3. Domain classification (multi-domain)
        dc = client.post(
            f"/api/documents/{audit_id}/classify-domain",
            headers=headers,
            json={"confirmed_by_user": True},
        )
        assert dc.status_code == 200
        detected = dc.json()["detected_domains"]
        assert "financial" in detected
        assert "legal_compliance" in detected

        # 4. Run Financial, Contract & Research domain engines + build Knowledge Graph
        run_res = client.post(
            f"/api/investigations/{inv_id}/run-domain-engines",
            headers=headers,
            json={"domains": ["financial", "legal_compliance", "scientific_research"]},
        )
        assert run_res.status_code == 200
        assert run_res.json()["knowledge_graph"]["entities_count"] >= 3

        # 5. Verify Financial arithmetic & budget variance
        fin = client.get(f"/api/investigations/{inv_id}/financial-analysis", headers=headers)
        assert fin.status_code == 200
        fin_items = fin.json()
        assert any("Budget Variance" in f["financial_item"] for f in fin_items)
        assert any("Grand Total" in f["financial_item"] for f in fin_items)

        # 6. Verify Contract clauses & obligations
        con = client.get(f"/api/investigations/{inv_id}/contract-analysis", headers=headers)
        assert con.status_code == 200
        assert len(con.json()["clauses"]) >= 1
        assert len(con.json()["obligations"]) >= 1

        # 7. Verify Research claims & statistical check
        res_an = client.get(f"/api/investigations/{inv_id}/research-analysis", headers=headers)
        assert res_an.status_code == 200
        assert len(res_an.json()["research_claims"]) >= 1
        assert any("Verified" in (rc.get("statistical_check_status") or "") for rc in res_an.json()["research_claims"])

        # 8. Knowledge Graph & Tenant Isolation
        kg = client.get(f"/api/knowledge-graph/investigations/{inv_id}", headers=headers)
        assert kg.status_code == 200
        assert len(kg.json()["entities"]) >= 3

        # Cross-org isolation on domain results -> 403
        cross_dom = client.get(f"/api/investigations/{inv_id}/domain-results", headers=other_headers)
        assert cross_dom.status_code == 403

        # 9. External Evidence Verification on a claim
        claims = client.get(f"/api/audits/{audit_id}/claims", headers=headers).json()
        ext_ver = client.post(
            f"/api/claims/{claims[0]['id']}/external-verify",
            headers=headers,
            json={"source_category": "Academic publications"},
        )
        assert ext_ver.status_code == 200
        assert "freshness_status" in ext_ver.json()

        # 10. Benchmark Lab
        ds = client.get("/api/benchmarks/datasets", headers=headers)
        assert ds.status_code == 200 and len(ds.json()) == 3
        b1 = client.post("/api/benchmarks/run-domain", headers=headers, json={"dataset_key": "financial_audit_v1"})
        b2 = client.post("/api/benchmarks/run-domain", headers=headers, json={"dataset_key": "research_stats_v1"})
        assert b1.status_code == 200 and b1.json()["metrics"]["accuracy"] == 1.0
        assert b2.status_code == 200 and b2.json()["metrics"]["accuracy"] == 1.0
        cmp_b = client.get("/api/benchmarks/compare", headers=headers)
        assert cmp_b.status_code == 200 and cmp_b.json()["comparable"] is True
