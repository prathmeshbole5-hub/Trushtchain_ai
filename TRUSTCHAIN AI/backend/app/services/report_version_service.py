import hashlib
import json
import uuid
from datetime import datetime, timezone
from io import BytesIO
from typing import Any, Literal, Optional
from docx import Document as DocxDocument
from docx.shared import Inches, Pt, RGBColor
from fastapi import HTTPException
from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy.orm import Session
from app.models.audit import Audit
from app.models.investigation import DocumentComparison, GeneratedReportVersion, Investigation
from app.services.organization_event_service import organization_event_service
from app.services.storage_service import storage_service
from app.services.updated_audit_report_service import updated_audit_report_service
from app.services.version_comparison_service import version_comparison_service
from app.services.version_impact_report_service import (
    resolve_linked_investigation,
    version_impact_report_service,
)


NAVY = colors.HexColor("#23354D")
TEAL = colors.HexColor("#2E8B8B")
IVORY = colors.HexColor("#F7F5EF")
CREAM = colors.HexColor("#FCFBF8")
BORDER = colors.HexColor("#E7E2D8")
CHARCOAL = colors.HexColor("#1B263B")
MUTED = colors.HexColor("#526075")


def _esc(val: Any) -> str:
    s = "" if val is None else str(val)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class _NumberedCanvas(rl_canvas.Canvas):
    """Canvas supporting accurate 'Page X of Y' footers & top running headers."""

    def __init__(self, *args, header_title: str = "TrustChain AI", **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states: list[dict[str, Any]] = []
        self._header_title = header_title

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_page_chrome(total_pages)
            super().showPage()
        super().save()

    def _draw_page_chrome(self, page_count: int) -> None:
        self.saveState()
        self.setStrokeColor(BORDER)
        self.setLineWidth(0.5)
        self.line(0.65 * inch, LETTER[1] - 0.52 * inch, LETTER[0] - 0.65 * inch, LETTER[1] - 0.52 * inch)
        self.line(0.65 * inch, 0.56 * inch, LETTER[0] - 0.65 * inch, 0.56 * inch)

        self.setFont("Helvetica-Bold", 7.8)
        self.setFillColor(TEAL)
        self.drawString(0.65 * inch, LETTER[1] - 0.44 * inch, "TRUSTCHAIN AI")
        self.setFont("Helvetica", 7.8)
        self.setFillColor(MUTED)
        self.drawRightString(LETTER[0] - 0.65 * inch, LETTER[1] - 0.44 * inch, self._header_title[:75])

        self.drawString(0.65 * inch, 0.40 * inch, "Confidential Audit Deliverable • Evidence-Relative Reporting")
        self.drawRightString(LETTER[0] - 0.65 * inch, 0.40 * inch, f"Page {self._pageNumber} of {page_count}")
        self.restoreState()


class ReportVersionService:
    """
    Phase 4, 5 & 6 Service:
    Generates, versions, renders (PDF & DOCX), persists securely to storage
    (Supabase S3 or local org storage), and serves revision reports without ever
    overwriting prior generated report versions or uploaded source documents.
    """

    @staticmethod
    def _pdf_styles() -> dict[str, ParagraphStyle]:
        base = getSampleStyleSheet()
        return {
            "sub": ParagraphStyle(
                "RV_Sub", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=9.5, textColor=TEAL, spaceAfter=4
            ),
            "title": ParagraphStyle(
                "RV_Title", parent=base["Heading1"], fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=NAVY, spaceAfter=6
            ),
            "h2": ParagraphStyle(
                "RV_H2", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=12.5, leading=16, textColor=NAVY, spaceBefore=12, spaceAfter=5
            ),
            "h3": ParagraphStyle(
                "RV_H3", parent=base["Heading3"], fontName="Helvetica-Bold", fontSize=10.2, leading=13, textColor=TEAL, spaceBefore=8, spaceAfter=3
            ),
            "body": ParagraphStyle(
                "RV_Body", parent=base["Normal"], fontName="Helvetica", fontSize=9.0, leading=12.5, textColor=CHARCOAL, spaceAfter=4
            ),
            "cell": ParagraphStyle(
                "RV_Cell", parent=base["Normal"], fontName="Helvetica", fontSize=8.0, leading=10.5, textColor=CHARCOAL, wordWrap="CJK"
            ),
            "cell_bold": ParagraphStyle(
                "RV_CellBold", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=8.0, leading=10.5, textColor=NAVY, wordWrap="CJK"
            ),
            "cell_head": ParagraphStyle(
                "RV_CellHead", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=8.0, leading=10.5, textColor=colors.white, wordWrap="CJK"
            ),
            "notice": ParagraphStyle(
                "RV_Notice",
                parent=base["Normal"],
                fontName="Helvetica-Oblique",
                fontSize=8.3,
                leading=11.5,
                textColor=colors.HexColor("#7D4A10"),
                spaceAfter=6,
            ),
        }

    def _wrapped_table(
        self,
        headers: Optional[list[str]],
        rows: list[list[Any]],
        col_widths: list[float],
        st: dict[str, ParagraphStyle],
        *,
        is_kv: bool = False,
    ) -> Table:
        table_data: list[list[Paragraph]] = []
        if headers:
            table_data.append([Paragraph(_esc(h), st["cell_head"]) for h in headers])

        for row in rows:
            p_row: list[Paragraph] = []
            for idx, val in enumerate(row):
                style = st["cell_bold"] if (is_kv and idx == 0) else st["cell"]
                text_str = _esc(val if val not in (None, "") else "Not available in source data.")
                p_row.append(Paragraph(text_str, style))
            table_data.append(p_row)

        tbl = Table(table_data, colWidths=col_widths, repeatRows=1 if headers else 0, splitByRow=1)
        cmds: list[Any] = [
            ("GRID", (0, 0), (-1, -1), 0.45, BORDER),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ]
        if headers:
            cmds.extend(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                    ("BACKGROUND", (0, 1), (-1, -1), CREAM),
                ]
            )
        elif is_kv:
            cmds.extend(
                [
                    ("BACKGROUND", (0, 0), (0, -1), IVORY),
                    ("BACKGROUND", (1, 0), (-1, -1), CREAM),
                ]
            )
        tbl.setStyle(TableStyle(cmds))
        return tbl

    def render_pdf(self, payload: dict[str, Any]) -> bytes:
        buf = BytesIO()
        report_title = str(payload.get("report_title") or "TrustChain AI Report")
        version_label = str(payload.get("report_version") or "V1")
        st = self._pdf_styles()

        doc = SimpleDocTemplate(
            buf,
            pagesize=LETTER,
            leftMargin=0.65 * inch,
            rightMargin=0.65 * inch,
            topMargin=0.72 * inch,
            bottomMargin=0.72 * inch,
            title=f"{report_title} ({version_label})",
        )

        story: list[Any] = []
        sections = payload.get("sections", {})

        if payload.get("report_type") == "version_impact_report":
            ov = sections.get("report_overview", {})
            ex = sections.get("executive_summary", {})
            detailed = sections.get("detailed_change_analysis", [])
            fin = sections.get("financial_impact", {})
            comp = sections.get("compliance_and_risk_impact", {})
            actions = sections.get("auditor_action_items", [])
            conc = sections.get("conclusion", {})

            story.append(Paragraph("TRUSTCHAIN AI &bull; VERSION CHANGE IMPACT REPORT", st["sub"]))
            story.append(Paragraph(f"{_esc(ov.get('baseline_document_name'))} &rarr; {_esc(ov.get('updated_document_name'))}", st["title"]))
            story.append(Paragraph(_esc(payload.get("governance_notice")), st["notice"]))
            story.append(Spacer(1, 6))

            story.append(Paragraph("1. Report Overview", st["h2"]))
            story.append(
                self._wrapped_table(
                    None,
                    [
                        ["Report ID & Version", f"{payload.get('report_id')} ({version_label})"],
                        ["Investigation ID", ov.get("investigation_id")],
                        ["Baseline Document", f"{ov.get('baseline_document_name')} ({ov.get('baseline_document_id')})"],
                        ["Updated Document", f"{ov.get('updated_document_name')} ({ov.get('updated_document_id')})"],
                        ["Comparison ID / Date", f"{ov.get('comparison_id')} / {ov.get('comparison_date')}"],
                        ["Generated At", ov.get("generation_timestamp")],
                    ],
                    [2.1 * inch, 5.1 * inch],
                    st,
                    is_kv=True,
                )
            )

            story.append(Paragraph("2. Executive Summary", st["h2"]))
            story.append(Paragraph(_esc(ex.get("narrative")), st["body"]))
            story.append(
                self._wrapped_table(
                    ["Metric", "Value", "Metric", "Value"],
                    [
                        ["Total Text Changes", ex.get("total_changes_detected", 0), "Added Claims", ex.get("added_claims_count", 0)],
                        ["Removed Claims", ex.get("removed_claims_count", 0), "Modified Claims", ex.get("modified_claims_count", 0)],
                        ["Important Financial Changes", ex.get("important_financial_changes_count", 0), "Requiring Human Review", ex.get("changes_requiring_human_review", 0)],
                    ],
                    [2.1 * inch, 1.5 * inch, 2.1 * inch, 1.5 * inch],
                    st,
                )
            )

            story.append(Paragraph("3. Detailed Change Analysis", st["h2"]))
            if detailed:
                chg_rows = [
                    [
                        c.get("change_id"),
                        c.get("change_classification"),
                        c.get("previous_text"),
                        c.get("updated_text"),
                        c.get("review_status"),
                    ]
                    for c in detailed[:40]
                ]
                story.append(
                    self._wrapped_table(
                        ["ID", "Classification", "Previous Text", "Updated Text", "Status"],
                        chg_rows,
                        [0.75 * inch, 1.15 * inch, 2.15 * inch, 2.15 * inch, 1.0 * inch],
                        st,
                    )
                )
            else:
                story.append(Paragraph("No detailed text or claim changes recorded between selected versions.", st["body"]))

            story.append(Paragraph("4. Financial Impact", st["h2"]))
            story.append(Paragraph(_esc(fin.get("summary_note")), st["body"]))
            fin_rows = [
                ["Quantity Changes", len(fin.get("quantity_changes", [])), "; ".join(f"{x.get('before')} -> {x.get('after')}" for x in fin.get("quantity_changes", [])[:3]) or "Not available in source data."],
                ["Unit Price Changes", len(fin.get("unit_price_changes", [])), "; ".join(f"{x.get('before')} -> {x.get('after')}" for x in fin.get("unit_price_changes", [])[:3]) or "Not available in source data."],
                ["Total Value Changes", len(fin.get("total_value_changes", [])), "; ".join(f"{x.get('before')} -> {x.get('after')}" for x in fin.get("total_value_changes", [])[:4]) or "Not available in source data."],
                ["Currency Differences", len(fin.get("currency_differences", [])), "; ".join(x.get("note", "") for x in fin.get("currency_differences", [])) or "None detected."],
                ["Arithmetic Inconsistencies", len(fin.get("arithmetic_inconsistencies", [])), "; ".join(f"{x.get('financial_item')}: {x.get('note')}" for x in fin.get("arithmetic_inconsistencies", [])[:3]) or "None detected in source data."],
                ["Potential Financial Exposure", len(fin.get("potential_financial_exposure", [])), "; ".join(f"{x.get('item')} ({x.get('variance')})" for x in fin.get("potential_financial_exposure", [])[:3]) or "Not available in source data."],
            ]
            story.append(self._wrapped_table(["Category", "Count", "Observed Evidence"], fin_rows, [1.85 * inch, 0.75 * inch, 4.6 * inch], st))

            story.append(Paragraph("5. Compliance and Risk Impact", st["h2"]))
            comp_rows = [
                ["Missing Approvals", len(comp.get("missing_approvals", [])), "; ".join(x.get("topic", "") for x in comp.get("missing_approvals", [])[:3]) or "None flagged in source data."],
                ["Contractual Obligations", len(comp.get("changed_contractual_obligations", [])), "; ".join(x.get("description", "")[:100] for x in comp.get("changed_contractual_obligations", [])[:3]) or "Not available in source data."],
                ["Evidence Gaps", len(comp.get("evidence_gaps", [])), "; ".join(x.get("topic", "") for x in comp.get("evidence_gaps", [])[:3]) or "None flagged in source data."],
                ["Policy Change Signals", len(comp.get("policy_change_signals", [])), "; ".join(x.get("summary", "")[:100] for x in comp.get("policy_change_signals", [])[:3]) or "None detected."],
                ["Claims Requiring Re-verification", len(comp.get("claims_requiring_reverification", [])), f"{len(comp.get('claims_requiring_reverification', []))} item(s) pending confirmation."],
            ]
            story.append(self._wrapped_table(["Area", "Count", "Details"], comp_rows, [2.0 * inch, 0.75 * inch, 4.45 * inch], st))

            story.append(Paragraph("6. Auditor Action Items", st["h2"]))
            if actions:
                act_rows = [
                    [a.get("action_id"), a.get("what_to_verify"), a.get("why_required"), a.get("suggested_reviewer_action"), a.get("review_status")]
                    for a in actions[:25]
                ]
                story.append(self._wrapped_table(["ID", "Item to Verify", "Why Required", "Suggested Action", "Status"], act_rows, [0.75 * inch, 1.9 * inch, 1.75 * inch, 1.8 * inch, 1.0 * inch], st))
            else:
                story.append(Paragraph("No specific re-verification action items generated.", st["body"]))

            story.append(Paragraph("7. Conclusion", st["h2"]))
            story.append(
                self._wrapped_table(
                    None,
                    [
                        ["Overall Change Assessment", conc.get("overall_change_assessment")],
                        ["Human Approval Status", conc.get("human_approval_status")],
                        ["Outstanding Requirements", ", ".join(conc.get("outstanding_verification_requirements", [])) or "None listed."],
                    ],
                    [2.1 * inch, 5.1 * inch],
                    st,
                    is_kv=True,
                )
            )

        else:
            # Consolidated 10-Section Updated Audit Report
            cov = sections.get("cover_page", {})
            ex = sections.get("executive_summary", {})
            uda = sections.get("updated_document_analysis", {})
            vcs = sections.get("version_comparison_summary", {})
            af = sections.get("audit_findings", {})
            fa = sections.get("financial_assessment", {})
            ca = sections.get("compliance_assessment", {})
            ep = sections.get("evidence_and_provenance", {})
            ara = sections.get("auditor_review_and_approval", {})
            fc = sections.get("final_conclusion", {})

            # 1. Cover Page
            story.append(Spacer(1, 0.4 * inch))
            story.append(Paragraph("TRUSTCHAIN AI &bull; UPDATED AUDIT REPORT", st["sub"]))
            story.append(Paragraph(_esc(cov.get("investigation_title") or report_title), st["title"]))
            story.append(Paragraph(_esc(payload.get("governance_notice")), st["notice"]))
            story.append(Spacer(1, 10))
            story.append(
                self._wrapped_table(
                    None,
                    [
                        ["Branding", cov.get("branding", "TrustChain AI")],
                        ["Report Version & ID", f"{version_label} ({payload.get('report_id')})"],
                        ["Investigation ID", cov.get("investigation_id")],
                        ["Baseline Document", cov.get("baseline_document")],
                        ["Updated Document", cov.get("updated_document")],
                        ["Generation Date", cov.get("generation_date")],
                        ["Human Review Status", ara.get("final_approval_status")],
                    ],
                    [2.1 * inch, 5.1 * inch],
                    st,
                    is_kv=True,
                )
            )
            story.append(PageBreak())

            # 2. Executive Summary
            story.append(Paragraph("2. Executive Summary", st["h2"]))
            story.append(Paragraph(_esc(ex.get("investigation_overview")), st["body"]))
            story.append(Paragraph(f"<b>Version Changes:</b> {_esc(ex.get('important_version_changes'))}", st["body"]))
            story.append(Paragraph(f"<b>Outstanding Risks:</b> {_esc(ex.get('outstanding_risks'))}", st["body"]))
            prov_sum = ex.get("provenance_classification_summary", {})
            story.append(
                self._wrapped_table(
                    ["AI-Generated Observations", "Evidence-Supported Findings", "Human-Reviewed Findings", "Human-Approved Conclusions"],
                    [[
                        prov_sum.get("ai_generated_observations", 0),
                        prov_sum.get("evidence_supported_findings", 0),
                        prov_sum.get("human_reviewed_findings", 0),
                        prov_sum.get("human_approved_conclusions", 0),
                    ]],
                    [1.8 * inch, 1.8 * inch, 1.8 * inch, 1.8 * inch],
                    st,
                )
            )

            # 3. Updated Document Analysis
            story.append(Paragraph("3. Updated Document Analysis", st["h2"]))
            story.append(
                self._wrapped_table(
                    None,
                    [
                        ["Updated Document", f"{uda.get('filename')} ({uda.get('audit_id')})"],
                        ["Assessment / Status", f"{uda.get('assessment')} ({uda.get('processing_status')})"],
                        ["Claims Extracted", uda.get("total_claims_extracted", 0)],
                        ["Added / Modified / Removed Claims", f"{len(uda.get('newly_introduced_claims', []))} added / {len(uda.get('modified_claims', []))} modified / {len(uda.get('removed_claims', []))} removed"],
                    ],
                    [2.3 * inch, 4.9 * inch],
                    st,
                    is_kv=True,
                )
            )
            fin_extracted = uda.get("extracted_financial_information", [])
            if fin_extracted:
                story.append(Paragraph("Extracted Financial Information (Updated Version)", st["h3"]))
                story.append(
                    self._wrapped_table(
                        ["Claim", "Page", "Status", "Excerpt"],
                        [
                            [x.get("claim_code"), x.get("page_number") or "N/A", x.get("status"), x.get("claim_text")]
                            for x in fin_extracted[:15]
                        ],
                        [0.85 * inch, 0.55 * inch, 1.65 * inch, 4.15 * inch],
                        st,
                    )
                )

            # 4. Version Comparison Summary
            story.append(Paragraph("4. Version Comparison Summary", st["h2"]))
            story.append(
                Paragraph(
                    f"Comparison <b>{_esc(vcs.get('comparison_id'))}</b>: {vcs.get('added_count', 0)} added block(s), "
                    f"{vcs.get('removed_count', 0)} removed block(s), {vcs.get('modified_count', 0)} modified block(s).",
                    st["body"],
                )
            )
            num_chgs = vcs.get("numerical_value_changes", [])
            if num_chgs:
                story.append(
                    self._wrapped_table(
                        ["Category", "Previous Value(s)", "Updated Value(s)", "Context"],
                        [
                            [n.get("category"), ", ".join(n.get("before") or []) or "None", ", ".join(n.get("after") or []) or "None", n.get("context")]
                            for n in num_chgs[:15]
                        ],
                        [1.2 * inch, 1.5 * inch, 1.5 * inch, 3.0 * inch],
                        st,
                    )
                )

            # 5. Audit Findings
            story.append(Paragraph("5. Audit Findings", st["h2"]))
            combined_findings = [
                ("Affected by Changes", af.get("findings_affected_by_changes", [])),
                ("Newly Identified", af.get("newly_identified_findings", [])),
                ("Applicable Existing", af.get("applicable_existing_findings", [])),
                ("Awaiting Re-verification", af.get("findings_awaiting_reverification", [])),
            ]
            f_rows: list[list[Any]] = []
            for bucket, items in combined_findings:
                for it in items[:10]:
                    f_rows.append([
                        it.get("code"),
                        bucket,
                        it.get("risk_category"),
                        it.get("origin_classification"),
                        it.get("review_status"),
                        it.get("title"),
                    ])
            if f_rows:
                story.append(
                    self._wrapped_table(
                        ["Code", "Group", "Severity", "Origin", "Review Status", "Title"],
                        f_rows,
                        [0.85 * inch, 1.15 * inch, 0.85 * inch, 1.35 * inch, 1.15 * inch, 1.85 * inch],
                        st,
                    )
                )
            else:
                story.append(Paragraph("No stored findings recorded in current audit scope.", st["body"]))

            # 6. Financial Assessment
            story.append(Paragraph("6. Financial Assessment", st["h2"]))
            story.append(
                self._wrapped_table(
                    None,
                    [
                        ["Monetary Discrepancies", "; ".join(f"{x.get('before')} -> {x.get('after')}" for x in fa.get("monetary_discrepancies", [])[:4]) or "Not available in source data."],
                        ["Quantity Discrepancies", "; ".join(f"{x.get('before')} -> {x.get('after')}" for x in fa.get("quantity_discrepancies", [])[:4]) or "Not available in source data."],
                        ["Invoice & PO Comparisons", f"{len(fa.get('invoice_and_po_comparisons', []))} related financial claim(s) recorded." if fa.get("invoice_and_po_comparisons") else "Not available in source data."],
                        ["Arithmetic Verification", "; ".join(f"{x.get('financial_item')}: {x.get('note')}" for x in fa.get("arithmetic_verification", [])[:3]) or "No arithmetic inconsistencies recorded."],
                    ],
                    [2.1 * inch, 5.1 * inch],
                    st,
                    is_kv=True,
                )
            )

            # 7. Compliance Assessment
            story.append(Paragraph("7. Compliance Assessment", st["h2"]))
            story.append(
                self._wrapped_table(
                    None,
                    [
                        ["Contractual Obligations", "; ".join(x.get("description", "")[:120] for x in ca.get("contractual_obligations", [])[:4]) or "Not available in source data."],
                        ["Approval Requirements", "; ".join(x.get("topic", "") for x in ca.get("approval_requirements", [])[:4]) or "None explicitly missing in source data."],
                        ["Missing Documentation", "; ".join(f"{x.get('gap_code')}: {x.get('topic')}" for x in ca.get("missing_documentation", [])[:4]) or "None flagged."],
                        ["Compliance Risks", f"{len(ca.get('compliance_risks', []))} clause/policy signal(s) noted." if ca.get("compliance_risks") else "Not available in source data."],
                    ],
                    [2.1 * inch, 5.1 * inch],
                    st,
                    is_kv=True,
                )
            )

            # 8. Evidence and Provenance
            story.append(Paragraph("8. Evidence and Provenance", st["h2"]))
            ev_recs = ep.get("evidence_records", [])
            if ev_recs:
                story.append(
                    self._wrapped_table(
                        ["Code", "Source Document", "Page", "Relation", "Supporting Excerpt"],
                        [
                            [e.get("evidence_code"), e.get("source_document"), e.get("page_number") or "N/A", e.get("relationship_type"), e.get("supporting_text")]
                            for e in ev_recs[:18]
                        ],
                        [0.85 * inch, 1.75 * inch, 0.55 * inch, 1.05 * inch, 3.0 * inch],
                        st,
                    )
                )
            else:
                story.append(Paragraph("Not available in source data.", st["body"]))

            # 9. Auditor Review and Approval
            story.append(Paragraph("9. Auditor Review and Approval", st["h2"]))
            story.append(
                self._wrapped_table(
                    None,
                    [
                        ["Pending Review Items", len(ara.get("pending_review_items", []))],
                        ["Approved Findings", len(ara.get("approved_findings", []))],
                        ["Rejected Findings", len(ara.get("rejected_findings", []))],
                        ["Final Approval Status", ara.get("final_approval_status")],
                        ["Reviewer Comments", "; ".join(f"{c.get('reviewer')}: {c.get('comment')}" for c in ara.get("reviewer_comments", [])[:4]) or "No reviewer comments recorded."],
                    ],
                    [2.1 * inch, 5.1 * inch],
                    st,
                    is_kv=True,
                )
            )

            # 10. Final Conclusion
            story.append(Paragraph("10. Final Conclusion", st["h2"]))
            story.append(
                self._wrapped_table(
                    None,
                    [
                        ["Overall Audit Status", fc.get("overall_audit_status")],
                        ["Final Reviewer Decision", fc.get("final_reviewer_decision")],
                        ["Outstanding Discrepancies", "; ".join(fc.get("outstanding_discrepancies", [])[:6]) or "None recorded."],
                        ["Required Corrective Actions", "; ".join(fc.get("required_corrective_actions", []))],
                    ],
                    [2.1 * inch, 5.1 * inch],
                    st,
                    is_kv=True,
                )
            )

        doc.build(
            story,
            canvasmaker=lambda *a, **kw: _NumberedCanvas(*a, header_title=f"{report_title} ({version_label})", **kw),
        )
        return buf.getvalue()

    def render_docx(self, payload: dict[str, Any]) -> bytes:
        doc = DocxDocument()
        report_title = str(payload.get("report_title") or "TrustChain AI Report")
        version_label = str(payload.get("report_version") or "V1")
        sections = payload.get("sections", {})

        title_p = doc.add_paragraph()
        brand_run = title_p.add_run("TRUSTCHAIN AI\n")
        brand_run.bold = True
        brand_run.font.size = Pt(10)
        brand_run.font.color.rgb = RGBColor(0x2E, 0x8B, 0x8B)
        h_run = title_p.add_run(f"{report_title} ({version_label})")
        h_run.bold = True
        h_run.font.size = Pt(18)
        h_run.font.color.rgb = RGBColor(0x23, 0x35, 0x4D)

        notice_p = doc.add_paragraph(str(payload.get("governance_notice") or ""))
        notice_p.runs[0].italic = True

        def add_kv_section(heading: str, rows: list[tuple[str, Any]]) -> None:
            doc.add_heading(heading, level=1)
            tbl = doc.add_table(rows=len(rows), cols=2)
            tbl.style = "Table Grid"
            for r_idx, (k, v) in enumerate(rows):
                tbl.rows[r_idx].cells[0].text = str(k)
                tbl.rows[r_idx].cells[1].text = str(v if v not in (None, "") else "Not available in source data.")
                tbl.rows[r_idx].cells[0].width = Inches(2.2)
                tbl.rows[r_idx].cells[1].width = Inches(4.5)

        if payload.get("report_type") == "version_impact_report":
            ov = sections.get("report_overview", {})
            ex = sections.get("executive_summary", {})
            detailed = sections.get("detailed_change_analysis", [])
            fin = sections.get("financial_impact", {})
            comp = sections.get("compliance_and_risk_impact", {})
            actions = sections.get("auditor_action_items", [])
            conc = sections.get("conclusion", {})

            add_kv_section(
                "1. Report Overview",
                [
                    ("Report ID", payload.get("report_id")),
                    ("Report Version", version_label),
                    ("Investigation ID", ov.get("investigation_id")),
                    ("Baseline Document", ov.get("baseline_document_name")),
                    ("Updated Document", ov.get("updated_document_name")),
                    ("Comparison Date", ov.get("comparison_date")),
                    ("Generated At", ov.get("generation_timestamp")),
                ],
            )
            add_kv_section(
                "2. Executive Summary",
                [
                    ("Summary Narrative", ex.get("narrative")),
                    ("Total Changes", ex.get("total_changes_detected")),
                    ("Added Claims", ex.get("added_claims_count")),
                    ("Removed Claims", ex.get("removed_claims_count")),
                    ("Modified Claims", ex.get("modified_claims_count")),
                    ("Changes Requiring Human Review", ex.get("changes_requiring_human_review")),
                ],
            )
            doc.add_heading("3. Detailed Change Analysis", level=1)
            if detailed:
                tbl = doc.add_table(rows=1, cols=4)
                tbl.style = "Table Grid"
                hdr = tbl.rows[0].cells
                hdr[0].text, hdr[1].text, hdr[2].text, hdr[3].text = "ID / Type", "Previous Text", "Updated Text", "Review Status"
                for c in detailed[:40]:
                    row = tbl.add_row().cells
                    row[0].text = f"{c.get('change_id')} ({c.get('change_classification')})"
                    row[1].text = str(c.get("previous_text") or "")
                    row[2].text = str(c.get("updated_text") or "")
                    row[3].text = str(c.get("review_status") or "Pending human review")
            else:
                doc.add_paragraph("No detailed changes detected.")

            add_kv_section(
                "4. Financial Impact",
                [
                    ("Summary", fin.get("summary_note")),
                    ("Quantity Changes", len(fin.get("quantity_changes", []))),
                    ("Unit Price Changes", len(fin.get("unit_price_changes", []))),
                    ("Total Value Changes", len(fin.get("total_value_changes", []))),
                    ("Currency Differences", len(fin.get("currency_differences", []))),
                    ("Arithmetic Inconsistencies", len(fin.get("arithmetic_inconsistencies", []))),
                ],
            )
            add_kv_section(
                "5. Compliance and Risk Impact",
                [
                    ("Missing Approvals", len(comp.get("missing_approvals", []))),
                    ("Contractual Obligations", len(comp.get("changed_contractual_obligations", []))),
                    ("Evidence Gaps", len(comp.get("evidence_gaps", []))),
                    ("Claims Requiring Re-verification", len(comp.get("claims_requiring_reverification", []))),
                ],
            )
            doc.add_heading("6. Auditor Action Items", level=1)
            for a in actions[:25]:
                doc.add_paragraph(
                    f"[{a.get('action_id')}] {a.get('what_to_verify')} — {a.get('why_required')} (Status: {a.get('review_status')})",
                    style="List Bullet",
                )
            add_kv_section(
                "7. Conclusion",
                [
                    ("Overall Assessment", conc.get("overall_change_assessment")),
                    ("Human Approval Status", conc.get("human_approval_status")),
                ],
            )
        else:
            cov = sections.get("cover_page", {})
            ex = sections.get("executive_summary", {})
            uda = sections.get("updated_document_analysis", {})
            vcs = sections.get("version_comparison_summary", {})
            ara = sections.get("auditor_review_and_approval", {})
            fc = sections.get("final_conclusion", {})

            add_kv_section(
                "1. Cover Page",
                [
                    ("Investigation Title", cov.get("investigation_title")),
                    ("Investigation ID", cov.get("investigation_id")),
                    ("Baseline Document", cov.get("baseline_document")),
                    ("Updated Document", cov.get("updated_document")),
                    ("Report Version", version_label),
                    ("Generation Date", cov.get("generation_date")),
                ],
            )
            add_kv_section(
                "2. Executive Summary",
                [
                    ("Overview", ex.get("investigation_overview")),
                    ("Version Changes", ex.get("important_version_changes")),
                    ("Outstanding Risks", ex.get("outstanding_risks")),
                ],
            )
            add_kv_section(
                "3. Updated Document Analysis",
                [
                    ("Filename", uda.get("filename")),
                    ("Assessment", uda.get("assessment")),
                    ("Extracted Claims", uda.get("total_claims_extracted")),
                ],
            )
            add_kv_section(
                "4. Version Comparison Summary",
                [
                    ("Added Blocks", vcs.get("added_count")),
                    ("Removed Blocks", vcs.get("removed_count")),
                    ("Modified Blocks", vcs.get("modified_count")),
                ],
            )
            add_kv_section(
                "9. Auditor Review & Approval",
                [
                    ("Pending Items", len(ara.get("pending_review_items", []))),
                    ("Approved Findings", len(ara.get("approved_findings", []))),
                    ("Rejected Findings", len(ara.get("rejected_findings", []))),
                    ("Final Approval Status", ara.get("final_approval_status")),
                ],
            )
            add_kv_section(
                "10. Final Conclusion",
                [
                    ("Overall Audit Status", fc.get("overall_audit_status")),
                    ("Final Decision", fc.get("final_reviewer_decision")),
                    ("Required Corrective Actions", "; ".join(fc.get("required_corrective_actions", []))),
                ],
            )

        out = BytesIO()
        doc.save(out)
        return out.getvalue()

    def generate_and_store_report(
        self,
        db: Session,
        org_id: str,
        user_email: str,
        *,
        report_type: Literal["version_impact_report", "updated_audit_report"],
        source_audit_id: str,
        target_audit_id: str,
        comparison_id: Optional[str] = None,
        explicit_investigation_id: Optional[str] = None,
    ) -> GeneratedReportVersion:
        baseline_audit = db.query(Audit).filter(Audit.id == source_audit_id).first()
        updated_audit = db.query(Audit).filter(Audit.id == target_audit_id).first()
        if not baseline_audit or not updated_audit:
            raise HTTPException(status_code=404, detail="Baseline or updated audit document not found.")
        if baseline_audit.organization_id != org_id or updated_audit.organization_id != org_id:
            raise HTTPException(status_code=403, detail="Access denied: document belongs to another organization.")

        investigation: Optional[Investigation] = None
        if explicit_investigation_id:
            inv = db.query(Investigation).filter(Investigation.id == explicit_investigation_id).first()
            if not inv:
                raise HTTPException(status_code=404, detail="Investigation not found.")
            if inv.organization_id != org_id:
                raise HTTPException(status_code=403, detail="Access denied: investigation belongs to another organization.")
            investigation = inv
        else:
            investigation = resolve_linked_investigation(db, org_id, baseline_audit.id, updated_audit.id)

        comparison: Optional[DocumentComparison] = None
        if comparison_id:
            comparison = db.query(DocumentComparison).filter(DocumentComparison.id == comparison_id).first()
            if not comparison:
                raise HTTPException(status_code=404, detail="Document comparison record not found.")
            cmp_src = db.query(Audit).filter(Audit.id == comparison.source_audit_id).first()
            if cmp_src and cmp_src.organization_id != org_id:
                raise HTTPException(status_code=403, detail="Access denied: comparison belongs to another organization.")
        else:
            comparison = (
                db.query(DocumentComparison)
                .filter(
                    DocumentComparison.source_audit_id == baseline_audit.id,
                    DocumentComparison.target_audit_id == updated_audit.id,
                )
                .order_by(DocumentComparison.created_at.desc())
                .first()
            )
            if not comparison:
                comparison = version_comparison_service.compare_audits(db, baseline_audit, updated_audit)

        # Compute next monotonic report version (never overwrites prior versions)
        existing_q = db.query(GeneratedReportVersion).filter(
            GeneratedReportVersion.organization_id == org_id,
            GeneratedReportVersion.report_type == report_type,
        )
        if investigation:
            existing_q = existing_q.filter(GeneratedReportVersion.investigation_id == investigation.id)
        else:
            existing_q = existing_q.filter(
                GeneratedReportVersion.baseline_audit_id == baseline_audit.id,
                GeneratedReportVersion.updated_audit_id == updated_audit.id,
            )
        prior_max = (
            existing_q.order_by(GeneratedReportVersion.report_version_number.desc()).first()
        )
        next_num = (prior_max.report_version_number + 1) if prior_max else 1
        version_label = f"V{next_num}"
        report_id = f"RPT-{uuid.uuid4().hex[:8].upper()}"

        if report_type == "version_impact_report":
            payload = version_impact_report_service.build_report_payload(
                db,
                org_id,
                baseline_audit,
                updated_audit,
                comparison,
                report_id=report_id,
                report_version_label=version_label,
                investigation=investigation,
            )
            report_title = f"Version Change Impact Report {version_label}"
            approval_status = payload["sections"]["conclusion"]["human_approval_status"]
        else:
            payload = updated_audit_report_service.build_report_payload(
                db,
                org_id,
                baseline_audit,
                updated_audit,
                comparison,
                report_id=report_id,
                report_version_label=version_label,
                investigation=investigation,
            )
            report_title = f"Audit Report {version_label}"
            approval_status = payload["sections"]["auditor_review_and_approval"]["final_approval_status"]

        pdf_bytes = self.render_pdf(payload)
        docx_bytes = self.render_docx(payload)

        pdf_ref = storage_service.save_document(org_id, "pdf", pdf_bytes)
        docx_ref = storage_service.save_document(org_id, "docx", docx_bytes)
        payload_hash = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()

        record = GeneratedReportVersion(
            id=report_id,
            organization_id=org_id,
            investigation_id=investigation.id if investigation else None,
            comparison_id=comparison.id,
            baseline_audit_id=baseline_audit.id,
            updated_audit_id=updated_audit.id,
            baseline_filename=baseline_audit.document_filename,
            updated_filename=updated_audit.document_filename,
            report_type=report_type,
            report_title=report_title,
            report_version_number=next_num,
            report_version_label=version_label,
            generation_status="completed",
            reviewer_approval_status=approval_status,
            generated_by=user_email,
            report_payload_json=payload,
            pdf_storage_ref=pdf_ref,
            docx_storage_ref=docx_ref,
            pdf_size_bytes=len(pdf_bytes),
            docx_size_bytes=len(docx_bytes),
            content_sha256=payload_hash,
        )
        db.add(record)
        db.commit()
        db.refresh(record)

        organization_event_service.record_event(
            db,
            org_id,
            event_type="report_version_generated",
            message=f"Generated {report_title} ({report_id}) comparing {baseline_audit.document_filename} -> {updated_audit.document_filename}",
            actor=user_email or "user",
            details={
                "report_id": report_id,
                "report_type": report_type,
                "report_version_number": next_num,
                "comparison_id": comparison.id,
                "investigation_id": investigation.id if investigation else None,
            },
        )
        return record

    def list_report_versions(
        self,
        db: Session,
        org_id: str,
        *,
        source_audit_id: Optional[str] = None,
        target_audit_id: Optional[str] = None,
        investigation_id: Optional[str] = None,
        report_type: Optional[str] = None,
    ) -> list[GeneratedReportVersion]:
        q = db.query(GeneratedReportVersion).filter(GeneratedReportVersion.organization_id == org_id)
        if source_audit_id:
            q = q.filter(GeneratedReportVersion.baseline_audit_id == source_audit_id)
        if target_audit_id:
            q = q.filter(GeneratedReportVersion.updated_audit_id == target_audit_id)
        if investigation_id:
            q = q.filter(GeneratedReportVersion.investigation_id == investigation_id)
        if report_type:
            q = q.filter(GeneratedReportVersion.report_type == report_type)
        return q.order_by(
            GeneratedReportVersion.created_at.desc(),
            GeneratedReportVersion.report_version_number.desc(),
        ).all()

    def get_report(self, db: Session, org_id: str, report_id: str) -> GeneratedReportVersion:
        rec = db.query(GeneratedReportVersion).filter(GeneratedReportVersion.id == report_id).first()
        if not rec:
            raise HTTPException(status_code=404, detail="Generated report version not found.")
        if rec.organization_id != org_id:
            raise HTTPException(status_code=403, detail="Access denied: report belongs to another organization.")
        return rec

    def read_artifact_bytes(
        self,
        db: Session,
        org_id: str,
        report_id: str,
        fmt: Literal["pdf", "docx"],
        actor_email: str,
    ) -> tuple[GeneratedReportVersion, bytes]:
        rec = self.get_report(db, org_id, report_id)
        ref = rec.pdf_storage_ref if fmt == "pdf" else rec.docx_storage_ref
        if not ref:
            raise HTTPException(status_code=404, detail=f"Requested {fmt.upper()} artifact is not available.")
        data = storage_service.read_document(ref, org_id)
        organization_event_service.record_event(
            db,
            org_id,
            event_type="report_version_downloaded",
            message=f"Downloaded {rec.report_title} ({rec.id}) as {fmt.upper()}",
            actor=actor_email or "user",
            details={"report_id": rec.id, "format": fmt},
        )
        return rec, data

    def get_signed_download_url(
        self,
        db: Session,
        org_id: str,
        report_id: str,
        fmt: Literal["pdf", "docx"],
    ) -> dict[str, Any]:
        rec = self.get_report(db, org_id, report_id)
        ref = rec.pdf_storage_ref if fmt == "pdf" else rec.docx_storage_ref
        if not ref:
            raise HTTPException(status_code=404, detail=f"Requested {fmt.upper()} artifact is not available.")
        if ref.startswith("s3://"):
            url = storage_service.generate_presigned_url(ref, org_id, expiry_seconds=300)
            return {
                "report_id": rec.id,
                "format": fmt,
                "download_url": url,
                "expires_in_seconds": 300,
                "storage_backend": "s3",
            }
        return {
            "report_id": rec.id,
            "format": fmt,
            "download_url": f"/api/reports/{rec.id}/download?format={fmt}",
            "expires_in_seconds": 300,
            "storage_backend": "local",
        }


report_version_service = ReportVersionService()
