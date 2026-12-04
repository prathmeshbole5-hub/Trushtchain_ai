"""
Stage 1 Regression Tests: Financial Intelligence Extraction, Normalization,
DOCX Table Parsing, Arithmetic Validation, Cross-Doc Reconciliation & Preconditions.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
import io
import os
import time
import uuid

from docx import Document as DocxDocument
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.database.migrations import run_safe_migrations
from app.database.session import Base
from app.main import app
from app.models.audit import Audit, DocumentChunk
from app.models.domain import FinancialFinding
from app.models.investigation import Investigation
from app.services.domains.financial_engine import (
    PRECONDITION_WARNING,
    FinancialIntelligenceEngine,
    format_decimal_value,
    parse_normalized_amount,
)


def _auth(client: TestClient) -> dict[str, str]:
    email = f"fin_s1_{uuid.uuid4().hex[:6]}@stage1.test"
    r = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Stage 1 Auditor",
            "password": "StrongPassword123!",
            "organization_name": f"Stage 1 Org {uuid.uuid4().hex[:4]}",
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    return {
        "Authorization": f"Bearer {d['access_token']}",
        "X-Organization-Id": d["user"]["organizations"][0]["organization_id"],
    }


def _make_docx_bytes(paragraphs: list[str], table_rows: list[list[str]] | None = None) -> bytes:
    doc = DocxDocument()
    for p in paragraphs:
        doc.add_paragraph(p)
    if table_rows:
        cols = max(len(r) for r in table_rows)
        tbl = doc.add_table(rows=len(table_rows), cols=cols)
        for r_idx, row in enumerate(table_rows):
            for c_idx, val in enumerate(row):
                tbl.cell(r_idx, c_idx).text = val
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _require_isolated_pg_url() -> str:
    pg_url = os.environ.get("TEST_POSTGRES_URL", "").strip()
    if not pg_url:
        pytest.skip("TEST_POSTGRES_URL not set; skipping isolated PostgreSQL test.")
    parsed = make_url(pg_url)
    db_name = (parsed.database or "").lower()
    if parsed.get_backend_name() != "postgresql" or db_name != "trustchain_test_iso":
        raise RuntimeError(f"Refusing non-isolated PostgreSQL database: {db_name}")
    return pg_url


def test_indian_and_western_number_normalization_unit():
    cases = [
        ("1,50,000", "₹", None, Decimal("150000"), "INR"),
        ("12,50,000", "₹", None, Decimal("1250000"), "INR"),
        ("22,50,000", "INR", None, Decimal("2250000"), "INR"),
        ("3,00,000", "Rs.", None, Decimal("300000"), "INR"),
        ("1,500,000", "$", None, Decimal("1500000"), "USD"),
        ("25,500.75", "USD", None, Decimal("25500.75"), "USD"),
        ("1,50,000.50", None, None, Decimal("150000.50"), None),
        ("40,000", "€", None, Decimal("40000"), "EUR"),
        ("12,000", "£", None, Decimal("12000"), "GBP"),
        ("21", "₹", "lakhs", Decimal("2100000"), "INR"),
    ]
    for raw_val, raw_cur, raw_unit, expected_dec, expected_cur in cases:
        dec, cur, _ = parse_normalized_amount(raw_val, raw_cur, raw_unit)
        assert dec == expected_dec, f"Failed for {raw_cur} {raw_val}: got {dec}"
        assert cur == expected_cur

    assert format_decimal_value(Decimal("2100000"), "INR") == "INR 2,100,000"
    assert format_decimal_value(Decimal("25500.75"), "USD") == "USD 25,500.75"


def test_extraction_formats_tables_parenthetical_dates_and_overlap_dedup():
    engine = FinancialIntelligenceEngine()
    audit = Audit(
        id="AUD-UNIT-1",
        organization_id="ORG-UNIT",
        document_filename="mixed_formats.docx",
        file_type="docx",
        file_size=1024,
        file_path="/tmp/mixed.docx",
        processing_status="completed",
    )
    chunks = [
        DocumentChunk(
            id="c1",
            audit_id="AUD-UNIT-1",
            chunk_index=1,
            page_number=1,
            text=(
                "Invoice No: INV-2026-004 | Date: 15/11/2026 | Phone: +91-9876543210\n"
                "Subtotal | ₹1,50,000\n"
                "CGST (9%) = ₹13,500\tSGST (9%) = ₹13,500\n"
                "GST (18%) | ₹27,000\n"
                "Invoice Total (Incl. GST) | ₹1,77,000"
            ),
            char_count=200,
        ),
        # Overlapping chunk repeating identical lines on same page
        DocumentChunk(
            id="c2",
            audit_id="AUD-UNIT-1",
            chunk_index=2,
            page_number=1,
            text="GST (18%) | ₹27,000\nInvoice Total (Incl. GST) | ₹1,77,000\nBudget: $1,500,000 Actual = $1,450,000.50",
            char_count=120,
        ),
    ]

    extracted = engine._extract_document_financial_items(audit, chunks)
    by_key = {}
    for item in extracted:
        by_key.setdefault(item["canonical_key"], []).append(item)

    assert by_key["subtotal"][0]["decimal_value"] == Decimal("150000")
    assert by_key["cgst"][0]["decimal_value"] == Decimal("13500")
    assert by_key["sgst"][0]["decimal_value"] == Decimal("13500")
    # Overlap dedup: GST and Grand Total appear ONCE on page 1 despite repeating in chunk 2
    assert len(by_key["gst"]) == 1
    assert by_key["gst"][0]["decimal_value"] == Decimal("27000")
    assert len(by_key["grand_total"]) == 1
    assert by_key["grand_total"][0]["decimal_value"] == Decimal("177000")
    assert by_key["budget"][0]["decimal_value"] == Decimal("1500000")
    assert by_key["budget"][0]["currency"] == "USD"
    assert by_key["actual"][0]["decimal_value"] == Decimal("1450000.50")

    # Dates and phone digits must not contaminate financial values
    all_vals = {it["decimal_value"] for it in extracted}
    assert Decimal("2026") not in all_vals
    assert Decimal("9876543210") not in all_vals


def test_arithmetic_validation_cgst_line_items_and_currency_isolation():
    with TestClient(app) as client:
        headers = _auth(client)
        inv = client.post("/api/investigations", headers=headers, json={"name": "Arithmetic Suite"}).json()
        inv_id = inv["id"]

        # Doc 1: Valid CGST+SGST + Line item mismatch + valid subtotal+tax
        doc1 = (
            b"[Page 1]\n"
            b"Subtotal | Rs. 1,00,000\n"
            b"CGST (9%) | Rs. 9,000\n"
            b"SGST (9%) | Rs. 9,000\n"
            b"GST (18%) | Rs. 18,000\n"
            b"Grand Total | Rs. 1,18,000\n"
            b"Qty: 10 | Unit Price: INR 2,500 | Line Total: INR 26,000\n"
        )
        # Doc 2: Mismatched currencies should NOT create false arithmetic finding
        doc2 = b"[Page 1]\nSubtotal: $1,000\nTax: INR 180\nGrand Total: $1,180\n"

        for fname, content in [("gst_invoice.txt", doc1), ("mixed_currency.txt", doc2)]:
            r = client.post(
                f"/api/investigations/{inv_id}/documents",
                headers=headers,
                files={"file": (fname, content, "text/plain")},
                data={"document_role": "Financial"},
            )
            assert r.status_code == 200

        client.post(f"/api/investigations/{inv_id}/analyze", headers=headers)
        for _ in range(40):
            st = client.get(f"/api/investigations/{inv_id}", headers=headers).json()["processing_status"]
            if st in ("completed", "failed"):
                break
            time.sleep(0.2)
        assert st == "completed"

        run_res = client.post(
            f"/api/investigations/{inv_id}/run-domain-engines",
            headers=headers,
            json={"domains": ["financial"]},
        )
        assert run_res.status_code == 200
        fin_exec = run_res.json()["engines_executed"][0]
        checks = {c["check_name"]: c for c in fin_exec["summary"]["arithmetic_checks"]}
        assert checks["CGST + SGST = GST Total"]["status"] == "verified"
        assert checks["Grand Total Arithmetic Check (Subtotal + Tax)"]["status"] == "verified"
        assert checks["Line-Item Check (Qty x Unit Price)"]["status"] == "discrepancy"
        assert "1,000" in checks["Line-Item Check (Qty x Unit Price)"]["difference"]

        # Mixed currency warning present & no finding emitted for mixed_currency.txt
        assert any("incompatible currencies" in w for w in fin_exec["summary"]["warnings"])
        fin_rows = client.get(f"/api/investigations/{inv_id}/financial-analysis", headers=headers).json()
        assert not any(f["document_filename"] == "mixed_currency.txt" for f in fin_rows)


def test_procurement_docx_scenario_proposal_po_and_invoice_e2e():
    proposal_docx = _make_docx_bytes(
        paragraphs=[
            "Vendor Implementation Proposal — TrustChain Platform",
            "Commercial Summary: Professional fees: ₹21,00,000",
            "Payment milestones: 20% on contract signing, 30% on configuration sign-off, 30% on migration and integration testing, 20% on final acceptance and handover.",
        ],
        table_rows=[
            ["Milestone", "Allocation"],
            ["Contract Signing", "20%"],
            ["Configuration Sign-off", "30%"],
        ],
    )
    po_docx = _make_docx_bytes(
        paragraphs=["Purchase Order — Enterprise Procurement"],
        table_rows=[
            ["Commercial Term", "Approved Limit"],
            ["Professional fee ceiling", "₹21,00,000 exclusive of GST"],
            ["Migration limit", "12,000 active documents"],
            ["Post-go-live support", "30 calendar days"],
        ],
    )
    invoice_docx = _make_docx_bytes(
        paragraphs=["Tax Invoice — Vendor Billing Statement"],
        table_rows=[
            ["Line Item", "Amount"],
            ["Professional services fee", "₹22,50,000 exclusive of GST"],
            ["GST (18%)", "₹4,05,000"],
            ["Invoice total including GST", "₹26,55,000"],
            ["Migration capacity", "15,000 active documents"],
            ["Post-go-live support", "45 calendar days"],
        ],
    )

    with TestClient(app) as client:
        headers = _auth(client)
        other_headers = _auth(client)

        inv = client.post(
            "/api/investigations",
            headers=headers,
            json={"name": "Procurement DOCX Reconciliation", "description": "Proposal vs PO vs Invoice"},
        ).json()
        inv_id = inv["id"]

        for fname, blob, role in [
            ("TrustChain_Vendor_Proposal.docx", proposal_docx, "Proposal"),
            ("TrustChain_Purchase_Order.docx", po_docx, "Purchase Order"),
            ("TrustChain_Vendor_Invoice.docx", invoice_docx, "Invoice"),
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
                data={"document_role": role},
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
            json={"domains": ["financial"]},
        )
        assert run_res.status_code == 200
        fin_exec = run_res.json()["engines_executed"][0]
        summary = fin_exec["summary"]

        # 1–5. All 5 monetary items extracted cleanly in INR
        assert summary["items_extracted"] == 5
        extracted_vals = {
            (it["source_document"], it["canonical_key"]): it["value"] for it in summary["extracted_items"]
        }
        assert extracted_vals[("TrustChain_Vendor_Proposal.docx", "professional_fees")] == 2100000
        assert extracted_vals[("TrustChain_Purchase_Order.docx", "professional_fees")] == 2100000
        assert extracted_vals[("TrustChain_Vendor_Invoice.docx", "professional_fees")] == 2250000
        assert extracted_vals[("TrustChain_Vendor_Invoice.docx", "gst")] == 405000
        assert extracted_vals[("TrustChain_Vendor_Invoice.docx", "grand_total")] == 2655000

        # 6. Validate INR 2,250,000 + INR 405,000 = INR 2,655,000
        arith = summary["arithmetic_checks"]
        assert len(arith) == 1
        assert arith[0]["status"] == "verified"
        assert arith[0]["difference"] == "0"
        assert arith[0]["currency"] == "INR"

        # 7 & 9. Proposal vs PO matches (NOT discrepancy), Invoice vs PO flags INR 150,000 discrepancy
        comparisons = summary["cross_document_comparisons"]
        prop_po = next(
            c
            for c in comparisons
            if {c["doc_a"], c["doc_b"]} == {"TrustChain_Vendor_Proposal.docx", "TrustChain_Purchase_Order.docx"}
        )
        assert prop_po["status"] == "matched"
        assert prop_po["difference"] == "0"

        po_inv = next(
            c
            for c in comparisons
            if c["category"] == "Professional Fees / Contract Ceiling"
            and {c["doc_a"], c["doc_b"]} == {"TrustChain_Purchase_Order.docx", "TrustChain_Vendor_Invoice.docx"}
        )
        assert po_inv["status"] == "discrepancy"
        assert po_inv["difference"] == "INR 150,000"

        # 8. Persisted findings survive reload and do NOT duplicate when re-run
        fin_list_1 = client.get(f"/api/investigations/{inv_id}/financial-analysis", headers=headers).json()
        cross_fin = [f for f in fin_list_1 if f["finding_type"] == "cross_doc_financial"]
        assert len(cross_fin) == 2  # Proposal vs Invoice and PO vs Invoice
        po_inv_finding = next(
            f for f in cross_fin if "Purchase_Order" in f["document_filename"] and "Vendor_Invoice" in f["document_filename"]
        )
        assert po_inv_finding["currency"] == "INR"
        assert po_inv_finding["difference"] == "INR 150,000"
        assert "2,250,000" in po_inv_finding["reported_value"]
        assert "2,100,000" in po_inv_finding["expected_value"]
        assert po_inv_finding["source_page"] == 1

        # Re-run idempotency
        client.post(f"/api/investigations/{inv_id}/run-domain-engines", headers=headers, json={"domains": ["financial"]})
        fin_list_2 = client.get(f"/api/investigations/{inv_id}/financial-analysis", headers=headers).json()
        assert len(fin_list_2) == len(fin_list_1)

        # Reload check via /domain-results
        dom_runs = client.get(f"/api/investigations/{inv_id}/domain-results", headers=headers).json()
        assert len(dom_runs) == 2
        assert dom_runs[0]["summary"]["items_extracted"] == 5

        # Organization & investigation isolation
        assert client.get(f"/api/investigations/{inv_id}/financial-analysis", headers=other_headers).json() == []
        assert client.get(f"/api/investigations/{inv_id}/domain-results", headers=other_headers).status_code == 403


def test_preconditions_unanalyzed_missing_chunks_and_no_financial_docs():
    with TestClient(app) as client:
        headers = _auth(client)
        inv = client.post("/api/investigations", headers=headers, json={"name": "Precondition Check"}).json()
        inv_id = inv["id"]

        # Unanalyzed DOCX (queued, 0 chunks)
        doc = _make_docx_bytes(["Invoice total: ₹50,000"])
        up = client.post(
            f"/api/investigations/{inv_id}/documents",
            headers=headers,
            files={"file": ("unanalyzed.docx", doc, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            data={"document_role": "Invoice"},
        )
        assert up.status_code == 200

        res = client.post(
            f"/api/investigations/{inv_id}/run-domain-engines",
            headers=headers,
            json={"domains": ["financial"]},
        )
        assert res.status_code == 200
        fin_exec = res.json()["engines_executed"][0]
        assert fin_exec["status"] == "precondition_failed"
        assert fin_exec["summary"]["precondition_failed"] is True
        assert any(PRECONDITION_WARNING in w for w in fin_exec["summary"]["warnings"])

        # Completed analysis with NO financial values
        inv2 = client.post("/api/investigations", headers=headers, json={"name": "Non-Financial Doc"}).json()["id"]
        client.post(
            f"/api/investigations/{inv2}/documents",
            headers=headers,
            files={"file": ("notes.txt", b"[Page 1]\nGeneral overview of system architecture and testing.", "text/plain")},
            data={"document_role": "Technical"},
        )
        client.post(f"/api/investigations/{inv2}/analyze", headers=headers)
        for _ in range(40):
            st = client.get(f"/api/investigations/{inv2}", headers=headers).json()["processing_status"]
            if st in ("completed", "failed"):
                break
            time.sleep(0.2)
        assert st == "completed"

        res2 = client.post(
            f"/api/investigations/{inv2}/run-domain-engines",
            headers=headers,
            json={"domains": ["financial"]},
        )
        assert res2.status_code == 200
        exec2 = res2.json()["engines_executed"][0]
        assert exec2["status"] == "completed"
        assert exec2["summary"]["precondition_failed"] is False
        assert exec2["summary"]["items_extracted"] == 0
        assert exec2["summary"]["warnings"] == []


def test_postgresql_financial_stage1_persistence_and_isolation():
    pg_url = _require_isolated_pg_url()
    eng = create_engine(pg_url, pool_pre_ping=True)
    Base.metadata.create_all(bind=eng)
    run_safe_migrations(eng)
    PgSession = sessionmaker(bind=eng)

    org_id = f"ORG-PGFIN-{uuid.uuid4().hex[:6]}"
    inv_a = f"INV-PGFIN-A-{uuid.uuid4().hex[:6]}"
    inv_b = f"INV-PGFIN-B-{uuid.uuid4().hex[:6]}"
    aud_1 = f"AUD-PGFIN-1-{uuid.uuid4().hex[:6]}"
    aud_2 = f"AUD-PGFIN-2-{uuid.uuid4().hex[:6]}"

    db = PgSession()
    try:
        db.add(Investigation(id=inv_a, organization_id=org_id, name="PG Fin Test A", processing_status="completed"))
        db.add(Investigation(id=inv_b, organization_id=org_id, name="PG Fin Test B", processing_status="completed"))
        db.add(
            Audit(
                id=aud_1,
                organization_id=org_id,
                document_filename="po.docx",
                file_type="docx",
                file_size=100,
                file_path="/tmp/po.docx",
                processing_status="completed",
            )
        )
        db.add(
            Audit(
                id=aud_2,
                organization_id=org_id,
                document_filename="invoice.docx",
                file_type="docx",
                file_size=100,
                file_path="/tmp/inv.docx",
                processing_status="completed",
            )
        )
        db.add(
            DocumentChunk(
                id=str(uuid.uuid4()),
                audit_id=aud_1,
                chunk_index=1,
                page_number=1,
                text="Professional fee ceiling | ₹21,00,000 exclusive of GST",
                char_count=54,
            )
        )
        db.add(
            DocumentChunk(
                id=str(uuid.uuid4()),
                audit_id=aud_2,
                chunk_index=1,
                page_number=1,
                text="Professional services fee | ₹22,50,000 exclusive of GST\nGST (18%) | ₹4,05,000\nInvoice total including GST | ₹26,55,000",
                char_count=118,
            )
        )
        db.add(
            FinancialFinding(
                id=str(uuid.uuid4()),
                organization_id=org_id,
                investigation_id=inv_b,
                audit_id=aud_1,
                finding_type="budget_variance",
                financial_item="Sentinel Finding In Unrelated Investigation",
                reported_value="USD 500",
                expected_value="USD 400",
                difference="+USD 100",
                currency="USD",
                calculation_method="sentinel",
                page_number=1,
                document_filename="sentinel.docx",
                recommended_review="Keep intact",
            )
        )
        db.commit()

        engine = FinancialIntelligenceEngine()
        audits = db.query(Audit).filter(Audit.id.in_([aud_1, aud_2])).all()
        out = asyncio.run(engine.analyze(db, org_id, inv_a, audits))
        assert out.summary["items_extracted"] == 4
        assert any(f["difference"] == "INR 150,000" for f in out.findings if f["finding_type"] == "cross_doc_financial")

        # Sentinel finding in inv_b must be untouched
        assert db.query(FinancialFinding).filter(FinancialFinding.investigation_id == inv_b).count() == 1
    finally:
        db.query(FinancialFinding).filter(FinancialFinding.organization_id == org_id).delete()
        db.query(DocumentChunk).filter(DocumentChunk.audit_id.in_([aud_1, aud_2])).delete()
        db.query(Audit).filter(Audit.id.in_([aud_1, aud_2])).delete()
        db.query(Investigation).filter(Investigation.id.in_([inv_a, inv_b])).delete()
        db.commit()
        db.close()
        eng.dispose()
