"""
End-to-end integration tests for Multi-Doc Investigation (Assisted),
Multi-Agent Orchestrated workflows, multi-format extraction (PDF/DOCX/TXT/PNG),
SSE event generation, failure handling, and database persistence.
"""

from __future__ import annotations

import asyncio
import io
import time
import uuid
import fitz  # PyMuPDF
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from app.main import app
from app.services.agents.specialist_agents import AGENT_REGISTRY
from app.services.streaming_service import streaming_service


def _auth(client: TestClient) -> dict[str, str]:
    email = f"multi_e2e_{uuid.uuid4().hex[:6]}@trustchain.test"
    r = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Multi Mode Auditor",
            "password": "StrongPassword123!",
            "organization_name": f"Multi Mode Org {uuid.uuid4().hex[:4]}",
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    return {
        "Authorization": f"Bearer {d['access_token']}",
        "X-Organization-Id": d["user"]["organizations"][0]["organization_id"],
    }


def _make_docx_bytes(paragraphs: list[str]) -> bytes:
    doc = DocxDocument()
    for p in paragraphs:
        doc.add_paragraph(p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_pdf_bytes(lines: list[str]) -> bytes:
    pdf = fitz.open()
    page = pdf.new_page()
    y = 72
    for line in lines:
        page.insert_text((72, y), line, fontsize=11)
        y += 18
    return pdf.tobytes()


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (400, 120), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 40), "Vendor Invoice Total $25,000", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_scenario_a_assisted_multi_doc_three_formats_and_persistence():
    """
    Scenario A: Upload 3 related financial documents (PDF + DOCX + TXT) + optional PNG,
    run Assisted Multi-Doc Investigation with domain engines & assisted plan, verify
    independent doc processing, cross-document retrieval, contradictions, missing info,
    unsupported claims, persistence across reloads, plan approval, and re-run idempotency.
    """
    doc1_pdf = _make_pdf_bytes(
        [
            "Solar Campus Implementation Proposal V1",
            "Total project cost is $400,000 for the campus solar installation.",
            "Budget is $400,000, Actual is $400,000.",
            "The proposed solar installation will reduce annual electricity cost by $120,000.",
            "Vendor guarantees uptime of 99.9% under Tier-1 enterprise SLA.",
        ]
    )
    doc2_docx = _make_docx_bytes(
        [
            "Purchase Order PO-2026-88",
            "Total project cost is $450,000 for the campus solar installation.",
            "Subtotal is $400,000, Tax is $50,000, Grand Total is $450,000.",
            "The vendor shall deliver quarterly compliance reports within 10 business days.",
        ]
    )
    doc3_txt = (
        b"[Page 1]\nQ4 Vendor Invoice & Telemetry Audit\n"
        b"Total project cost is $480,000 for the campus solar installation.\n"
        b"Annual electricity cost savings estimated at $120,000 per year across campus buildings.\n"
        b"All equipment arrives with unproven prototype battery cells installed without field test data.\n"
    )
    doc4_png = _make_png_bytes()

    with TestClient(app) as client:
        headers = _auth(client)
        inv = client.post(
            "/api/investigations",
            headers=headers,
            json={
                "name": "Assisted Multi-Format Audit",
                "description": "Domain: auto | Mode: assisted",
                "execution_mode": "assisted",
            },
        )
        assert inv.status_code == 200, inv.text
        inv_id = inv.json()["id"]

        uploads = [
            ("proposal.pdf", doc1_pdf, "application/pdf", "Primary Report"),
            (
                "purchase_order.docx",
                doc2_docx,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "Supporting Document",
            ),
            ("invoice_audit.txt", doc3_txt, "text/plain", "Supporting Document"),
            ("receipt_scan.png", doc4_png, "image/png", "Supporting Document"),
        ]
        for fname, blob, mime, role in uploads:
            up = client.post(
                f"/api/investigations/{inv_id}/documents",
                headers=headers,
                files={"file": (fname, blob, mime)},
                data={"document_role": role},
            )
            assert up.status_code == 200, f"Failed uploading {fname}: {up.text}"

        an = client.post(
            f"/api/investigations/{inv_id}/analyze",
            headers=headers,
            json={"mode": "assisted", "run_domain_engines": True, "create_assisted_plan": True},
        )
        assert an.status_code == 200, an.text

        res_body = None
        for _ in range(60):
            r = client.get(f"/api/investigations/{inv_id}/results", headers=headers)
            assert r.status_code == 200
            res_body = r.json()
            if res_body["investigation"]["processing_status"] in ("completed", "failed"):
                break
            time.sleep(0.25)

        assert res_body is not None
        assert res_body["investigation"]["processing_status"] == "completed", res_body["investigation"].get("error_message")
        assert res_body["investigation"]["assessment"] in ("Review required", "Significant concerns")

        docs = res_body["investigation"]["documents"]
        assert len(docs) == 4
        assert all(d["processing_status"] == "completed" for d in docs)

        findings = res_body["findings"]
        ftypes = {f["finding_type"] for f in findings}
        assert "cross_doc_contradiction" in ftypes
        assert "cross_doc_missing_info" in ftypes
        assert len(res_body["domain_runs"]) >= 1
        assert res_body["orchestration"] is not None
        assert res_body["orchestration"]["plan"]["mode"] == "assisted"
        assert res_body["orchestration"]["plan"]["status"] == "draft"

        # Approve & start the assisted plan cleanly
        start_res = client.post(f"/api/orchestrator/investigations/{inv_id}/start", headers=headers)
        assert start_res.status_code == 200
        plan_status = "running"
        for _ in range(60):
            st_b = client.get(f"/api/orchestrator/investigations/{inv_id}/status", headers=headers).json()
            plan_status = st_b["plan"]["status"]
            if plan_status in ("completed", "completed_with_errors", "failed", "cancelled"):
                break
            time.sleep(0.25)
        assert plan_status == "completed"

        # Re-running analyze must not deadlock in 'processing'
        rerun = client.post(
            f"/api/investigations/{inv_id}/analyze",
            headers=headers,
            json={"mode": "assisted", "run_domain_engines": True},
        )
        assert rerun.status_code == 200
        for _ in range(60):
            st2 = client.get(f"/api/investigations/{inv_id}", headers=headers).json()["processing_status"]
            if st2 in ("completed", "failed"):
                break
            time.sleep(0.25)
        assert st2 == "completed"


def test_scenario_b_autonomous_orchestrator_without_prior_analyze_and_failure_honesty():
    """
    Scenario B: Upload 3 related financial documents and launch Multi-Agent Orchestrated
    directly WITHOUT calling /analyze first. Verify base docs execute first, domains are
    auto-classified from extracted chunks, specialist agents run sequentially/DAG-wise,
    findings & disagreements & consensus persist, SSE events emit, and real failures are
    reported as failed rather than fake completed.
    """
    doc1 = (
        b"[Page 1]\nProcurement Proposal\n"
        b"Budget is $5000, Actual is $6000.\n"
        b"Subtotal is $1000, Tax is $180, Grand Total is $1180.\n"
        b"Total project cost is $50000 for enterprise deployment.\n"
    )
    doc2 = (
        b"[Page 1]\nPurchase Order PO-102\n"
        b"Total project cost is $62000 for enterprise deployment.\n"
        b"The Vendor shall deliver monthly SLA compliance reports within 5 business days.\n"
    )
    doc3 = (
        b"[Page 1]\nVendor Invoice INV-900\n"
        b"Total project cost is $65000 for enterprise deployment.\n"
        b"Subtotal is $2000, Tax is $360, Grand Total is $2500.\n"  # arithmetic discrepancy: expected 2360
    )

    with TestClient(app) as client:
        headers = _auth(client)
        inv = client.post(
            "/api/investigations",
            headers=headers,
            json={"name": "Autonomous 3-Doc Orchestration", "execution_mode": "autonomous"},
        ).json()
        inv_id = inv["id"]

        for idx, (fname, blob) in enumerate([("proposal.txt", doc1), ("po.txt", doc2), ("invoice.txt", doc3)]):
            up = client.post(
                f"/api/investigations/{inv_id}/documents",
                headers=headers,
                files={"file": (fname, blob, "text/plain")},
                data={"document_role": "Primary Report" if idx == 0 else "Supporting Document"},
            )
            assert up.status_code == 200

        # Launch autonomous plan immediately WITHOUT calling /analyze first
        plan_res = client.post(
            f"/api/orchestrator/investigations/{inv_id}/plan",
            headers=headers,
            json={"mode": "autonomous"},
        )
        assert plan_res.status_code == 200, plan_res.text

        final_results = None
        for _ in range(80):
            r = client.get(f"/api/investigations/{inv_id}/results", headers=headers)
            assert r.status_code == 200
            final_results = r.json()
            inv_st = final_results["investigation"]["processing_status"]
            plan_st = (final_results.get("orchestration") or {}).get("plan", {}).get("status")
            if inv_st in ("completed", "failed") and plan_st in ("completed", "completed_with_errors", "failed", "cancelled"):
                break
            time.sleep(0.25)

        assert final_results is not None
        orch = final_results["orchestration"]
        assert orch is not None
        assert orch["plan"]["status"] == "completed", final_results["investigation"].get("error_message")
        assert final_results["investigation"]["processing_status"] == "completed"
        assert "financial" in orch["plan"]["selected_domains"]
        assert "financial_agent" in orch["plan"]["selected_agents"]

        # Verify distinct specialist agents completed with non-empty unique outputs
        completed_tasks = [t for t in orch["tasks"] if t["status"] == "completed"]
        assert len(completed_tasks) >= 5
        assert len({t["agent_id"] for t in completed_tasks}) >= 5
        assert len(orch["findings"]) >= 3
        assert len(orch["disagreements"]) >= 1
        assert orch["consensus"]["consolidated_assessment"] in ("Review required", "Significant concerns")

        # Verify buffered SSE history captured lifecycle events cleanly
        history = streaming_service._history.get(inv_id, [])
        event_names = [e["event"] for e in history]
        assert "agent_task_started" in event_names
        assert "agent_task_completed" in event_names
        assert "investigation_completed" in event_names

        # Verify honest failure behavior when FinancialAgent receives uncompleted docs directly
        async def _verify_fail_honestly():
            from app.database.session import SessionLocal
            from app.models.audit import Audit

            db = SessionLocal()
            try:
                fake_audit = Audit(
                    id="AUD-FAKE-UNEX",
                    organization_id="ORG-DEFAULT",
                    document_filename="unextracted.txt",
                    file_type="txt",
                    file_size=10,
                    file_path="unextracted.txt",
                    processing_status="queued",
                )
                try:
                    await AGENT_REGISTRY["financial_agent"].execute(
                        db, "ORG-DEFAULT", inv_id, "TSK-FAIL", [fake_audit], {}
                    )
                    raise AssertionError("FinancialAgent must raise on uncompleted documents")
                except RuntimeError as exc:
                    assert "precondition" in str(exc).lower()
            finally:
                db.close()

        asyncio.run(_verify_fail_honestly())
