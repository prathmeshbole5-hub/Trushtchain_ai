"""
End-to-End Domain Intelligence Pipeline Regression Tests:
- Procurement DOCX financial extraction with Document-level Currency (INR), connector phrases, PO/Invoice arithmetic & capacity checks
- Contract & Compliance endpoint returning compliance_checks + clauses + obligations independently
- Research Verification endpoint truthful 0 claims / 0 citations metadata
- Tenant isolation (403) and persistence across subsequent GET requests
"""

from __future__ import annotations

import io
import time
import uuid

from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.main import app


def _auth(client: TestClient) -> dict[str, str]:
    email = f"dom_e2e_{uuid.uuid4().hex[:6]}@stage1.test"
    r = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Domain E2E Auditor",
            "password": "StrongPassword123!",
            "organization_name": f"Domain E2E Org {uuid.uuid4().hex[:4]}",
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    return {
        "Authorization": f"Bearer {d['access_token']}",
        "X-Organization-Id": d["user"]["organizations"][0]["organization_id"],
    }


def _make_docx_bytes(paragraphs: list[str], tables: list[list[list[str]]] | None = None) -> bytes:
    doc = DocxDocument()
    for p in paragraphs:
        doc.add_paragraph(p)
    for table_rows in tables or []:
        cols = max(len(r) for r in table_rows)
        tbl = doc.add_table(rows=len(table_rows), cols=cols)
        for r_idx, row in enumerate(table_rows):
            for c_idx, val in enumerate(row):
                tbl.cell(r_idx, c_idx).text = val
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_edms_procurement_bundle_financial_contract_and_research_e2e():
    proposal_docx = _make_docx_bytes(
        paragraphs=[
            "PROCUREMENT & IMPLEMENTATION PROPOSAL",
            "All amounts are in Indian Rupees (INR), exclusive of applicable GST.",
            "The migration limit is 12,000 active documents.",
        ],
        tables=[
            [
                ["Cost component", "Amount"],
                ["Discovery and solution design", "₹3,00,000"],
                ["Platform configuration and workflows", "₹8,50,000"],
                ["TOTAL PROFESSIONAL FEES", "₹21,00,000"],
            ]
        ],
    )
    po_docx = _make_docx_bytes(
        paragraphs=[
            "Professional fee ceiling: ₹21,00,000 exclusive of applicable GST.",
            "Approved migration scope: up to 12,000 active documents.",
        ],
        tables=[
            [
                ["Purchase order number", "PO-MCL-2026-118"],
                ["Currency", "INR"],
            ],
            [
                ["Description", "Amount (INR)"],
                ["Professional services — EDMS implementation", "21,00,000"],
                ["GST (18%)", "3,78,000"],
                ["PO total including GST", "24,78,000"],
            ],
        ],
    )
    invoice_docx = _make_docx_bytes(
        paragraphs=[
            "Migration capacity stated on invoice: up to 15,000 active documents.",
            "Professional services fee stated on invoice: ₹22,50,000 exclusive of GST.",
        ],
        tables=[
            [
                ["Invoice number", "NDS-INV-2026-009"],
                ["Currency", "INR"],
            ],
            [
                ["Description", "Amount (INR)"],
                ["Professional services — EDMS implementation", "22,50,000"],
                ["GST (18%)", "4,05,000"],
                ["Invoice total including GST", "26,55,000"],
            ],
        ],
    )

    with TestClient(app) as client:
        headers = _auth(client)
        other_headers = _auth(client)

        inv = client.post(
            "/api/investigations",
            headers=headers,
            json={"name": "EDMS Procurement Review E2E", "description": "Three-doc procurement verification"},
        ).json()
        inv_id = inv["id"]

        for fname, blob in [
            ("TrustChain_Vendor_Implementation_Proposal _2_.docx", proposal_docx),
            ("TrustChain_Purchase_Order_Test _1_.docx", po_docx),
            ("TrustChain_Vendor_Invoice_Test.docx", invoice_docx),
        ]:
            up = client.post(
                f"/api/investigations/{inv_id}/documents",
                headers=headers,
                files={
                    "file": (
                        fname,
                        blob,
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    )
                },
                data={"document_role": "Project Proposal"},
            )
            assert up.status_code == 200, up.text

        client.post(f"/api/investigations/{inv_id}/analyze", headers=headers)
        for _ in range(50):
            st = client.get(f"/api/investigations/{inv_id}", headers=headers).json()["processing_status"]
            if st in ("completed", "failed"):
                break
            time.sleep(0.25)
        assert st == "completed"

        run_res = client.post(
            f"/api/investigations/{inv_id}/run-domain-engines",
            headers=headers,
            json={"domains": ["financial", "legal_compliance", "scientific_research"]},
        )
        assert run_res.status_code == 200, run_res.text
        run_payload = run_res.json()
        by_key = {e["domain_key"]: e for e in run_payload["engines_executed"]}

        # Financial engine assertions
        fin_summary = by_key["financial"]["summary"]
        assert by_key["financial"]["status"] == "completed"
        assert fin_summary["currencies_detected"] == ["INR"]
        assert len(fin_summary["arithmetic_checks"]) == 2
        assert all(c["status"] == "verified" for c in fin_summary["arithmetic_checks"])

        comparisons = fin_summary["cross_document_comparisons"]
        prop_po = next(
            c for c in comparisons
            if c["category"] == "Professional Fees / Contract Ceiling"
            and "Proposal" in c["doc_a"]
            and "Purchase_Order" in c["doc_b"]
        )
        assert prop_po["status"] == "matched"
        assert prop_po["difference"] == "0"

        po_inv = next(
            c for c in comparisons
            if c["category"] == "Professional Fees / Contract Ceiling"
            and "Purchase_Order" in c["doc_a"]
            and "Invoice" in c["doc_b"]
        )
        assert po_inv["status"] == "discrepancy"
        assert po_inv["difference"] == "INR 150,000"

        cap_diff = next(
            c for c in comparisons
            if c["category"] == "Migration Capacity (Non-Monetary)"
            and "Purchase_Order" in c["doc_a"]
            and "Invoice" in c["doc_b"]
        )
        assert cap_diff["status"] == "discrepancy"
        assert cap_diff["difference"] == "3,000 documents"

        # Persisted GET /financial-analysis (survives reload)
        fin_rows = client.get(f"/api/investigations/{inv_id}/financial-analysis", headers=headers).json()
        assert len(fin_rows) == 6
        assert any(f["finding_type"] == "cross_doc_financial" and f["difference"] == "INR 150,000" for f in fin_rows)
        assert any(f["finding_type"] == "cross_doc_capacity" and f["difference"] == "3,000 documents" for f in fin_rows)
        assert any(f["finding_type"] == "arithmetic_check" and f["difference"] == "0" for f in fin_rows)

        # Persisted GET /contract-analysis returns compliance_checks even when obligations == []
        con_json = client.get(f"/api/investigations/{inv_id}/contract-analysis", headers=headers).json()
        assert con_json["disclaimer"]
        assert con_json["obligations"] == []
        assert len(con_json["clauses"]) >= 1
        assert len(con_json["compliance_checks"]) == 12
        assert con_json["compliance_summary"]["total_checks"] == 12

        # Persisted GET /research-analysis returns truthful 0 counts & empty arrays
        res_json = client.get(f"/api/investigations/{inv_id}/research-analysis", headers=headers).json()
        assert res_json["research_claims_count"] == 0
        assert res_json["citations_checked"] == 0
        assert res_json["research_claims"] == []
        assert res_json["citations"] == []

        # Cross-organization isolation -> 403 on run/domain-results & zero cross-tenant leakage on domain GETs
        assert (
            client.get(f"/api/investigations/{inv_id}/domain-results", headers=other_headers).status_code == 403
        )
        assert (
            client.post(
                f"/api/investigations/{inv_id}/run-domain-engines",
                headers=other_headers,
                json={"domains": ["financial"]},
            ).status_code
            == 403
        )
        assert client.get(f"/api/investigations/{inv_id}/financial-analysis", headers=other_headers).json() == []
        con_other = client.get(f"/api/investigations/{inv_id}/contract-analysis", headers=other_headers).json()
        assert con_other["clauses"] == [] and con_other["compliance_checks"] == []
        res_other = client.get(f"/api/investigations/{inv_id}/research-analysis", headers=other_headers).json()
        assert res_other["research_claims"] == [] and res_other["citations"] == []
