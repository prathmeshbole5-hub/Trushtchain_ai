import csv
import io
from datetime import datetime, timezone
from io import BytesIO
from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy.orm import Session
from app.core.config import settings
from app.models.audit import (
    Audit,
    AuditEvent,
    AuditFeedback,
    AuditIssue,
    Claim,
    Evidence,
    MissingInformation,
    Source,
)
from app.models.domain import DomainClassification
from app.models.investigation import (
    ApprovalRecord,
    Investigation,
    InvestigationDocument,
    InvestigationFinding,
)
from app.models.orchestrator import AgentDisagreement, AgentFinding, InvestigationPlan, InvestigationPlanTask
from app.models.security import Organization
from app.services.integrity_service import integrity_service
from app.services.quality_summary_service import quality_summary_service


NAVY = colors.HexColor("#23354D")
TEAL = colors.HexColor("#2E8B8B")
IVORY = colors.HexColor("#F7F5EF")
CREAM = colors.HexColor("#FCFBF8")
BORDER = colors.HexColor("#E7E2D8")
CHARCOAL = colors.HexColor("#1B263B")
MUTED = colors.HexColor("#526075")


def _csv_safe(val) -> str:
    s = "" if val is None else str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


class PdfReportService:
    """
    Phase 9 Professional Deliverable Reporting Service:
    Generates 15-section executive-grade Audit & Investigation PDFs with
    explicit metadata, traceable citations, uncertainty/limitations,
    human review status, and audit trail integrity verification.
    """

    def _styles(self):
        styles = getSampleStyleSheet()
        return {
            "title": ParagraphStyle(
                "TC_Title", parent=styles["Heading1"], fontName="Helvetica-Bold",
                fontSize=21, leading=25, textColor=NAVY, spaceAfter=6,
            ),
            "sub": ParagraphStyle(
                "TC_Sub", parent=styles["Normal"], fontName="Helvetica-Bold",
                fontSize=10, textColor=TEAL, spaceAfter=10,
            ),
            "h2": ParagraphStyle(
                "TC_H2", parent=styles["Heading2"], fontName="Helvetica-Bold",
                fontSize=12.5, leading=16, textColor=NAVY, spaceBefore=12, spaceAfter=5,
            ),
            "body": ParagraphStyle(
                "TC_Body", parent=styles["Normal"], fontName="Helvetica",
                fontSize=9.2, leading=13, textColor=CHARCOAL,
            ),
            "muted": ParagraphStyle(
                "TC_Muted", parent=styles["Normal"], fontName="Helvetica",
                fontSize=8.3, leading=11.5, textColor=MUTED,
            ),
        }

    def _kv_table(self, rows: list[list[str]], col_widths=None) -> Table:
        tbl = Table(rows, colWidths=col_widths or [2.3 * inch, 4.7 * inch])
        tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (0, -1), IVORY),
                    ("BACKGROUND", (1, 0), (1, -1), CREAM),
                    ("TEXTCOLOR", (0, 0), (-1, -1), CHARCOAL),
                    ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.8),
                    ("GRID", (0, 0), (-1, -1), 0.45, BORDER),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("PADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        return tbl

    def generate_audit_pdf(self, db: Session, audit: Audit) -> bytes:
        claims = db.query(Claim).filter(Claim.audit_id == audit.id).order_by(Claim.claim_code).all()
        evidence = db.query(Evidence).filter(Evidence.audit_id == audit.id).order_by(Evidence.evidence_code).all()
        issues = db.query(AuditIssue).filter(AuditIssue.audit_id == audit.id).order_by(AuditIssue.issue_code).all()
        missing = db.query(MissingInformation).filter(MissingInformation.audit_id == audit.id).order_by(MissingInformation.gap_code).all()
        sources = db.query(Source).filter(Source.audit_id == audit.id).order_by(Source.source_code).all()
        feedback = db.query(AuditFeedback).filter(AuditFeedback.audit_id == audit.id).all()
        events = db.query(AuditEvent).filter(AuditEvent.audit_id == audit.id).order_by(AuditEvent.sequence_number.asc(), AuditEvent.timestamp.asc()).all()
        dc = db.query(DomainClassification).filter(DomainClassification.audit_id == audit.id).first()
        org = db.query(Organization).filter(Organization.id == audit.organization_id).first()
        org_name = org.name if org else audit.organization_id
        q_sum = quality_summary_service.summarize_audit(
            db,
            audit,
            claims=claims,
            issues=issues,
            missing=missing,
            sources=sources,
            feedback=feedback,
            evidence_count=len(evidence),
        )
        integrity = integrity_service.verify_audit_chain(db, audit.id, events=events)

        ev_by_claim: dict[str, list[Evidence]] = {}
        for e in evidence:
            ev_by_claim.setdefault(e.claim_id, []).append(e)

        buf = BytesIO()
        doc = SimpleDocTemplate(
            buf, pagesize=LETTER,
            leftMargin=0.65 * inch, rightMargin=0.65 * inch,
            topMargin=0.7 * inch, bottomMargin=0.7 * inch,
            title=f"TrustChain AI Audit Report — {audit.id}",
        )
        st = self._styles()
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        review_status = (
            f"Human Reviewed ({len(feedback)} feedback item(s))"
            if feedback
            else "Pending Human Review"
        )
        ver_methods = ", ".join(
            sorted({e.verification_status for e in evidence if e.verification_status})
        ) or f"Analysis mode: {audit.analysis_mode}"

        story = []
        # 1. Cover Page
        story.append(Paragraph("TRUSTCHAIN AI &bull; VERIFIED AUDIT DELIVERABLE", st["sub"]))
        story.append(Paragraph(self._esc(audit.document_filename), st["title"]))
        story.append(Paragraph(f"Organization: <b>{self._esc(org_name)}</b> ({self._esc(audit.organization_id)})", st["body"]))
        story.append(Spacer(1, 10))
        story.append(
            self._kv_table(
                [
                    ["Generation Date", generated_at],
                    ["Audit / Investigation ID", audit.id],
                    ["Organization", f"{org_name} ({audit.organization_id})"],
                    ["Application Version", settings.APP_VERSION],
                    ["Model Metadata", f"{audit.model_provider or 'heuristic'} / {audit.model_name or 'rule-based'} (v{audit.model_version}, prompt {audit.prompt_version})"],
                    ["Verification Methods", self._esc(ver_methods)],
                    ["Human Review Status", review_status],
                    ["Overall Assessment", audit.assessment or audit.processing_status],
                ]
            )
        )
        story.append(PageBreak())

        # 2. Investigation Overview
        story.append(Paragraph("2. Investigation Overview", st["h2"]))
        story.append(
            Paragraph(
                f"Single-document audit of <b>{self._esc(audit.document_filename)}</b> "
                f"({audit.file_type.upper()}, {audit.page_count or '?'} page(s), {audit.file_size:,} bytes). "
                f"Document SHA-256: <font name='Courier' size='8'>{audit.document_hash or 'N/A'}</font>.",
                st["body"],
            )
        )

        # 3. Executive Summary
        story.append(Paragraph("3. Executive Summary", st["h2"]))
        summary = audit.summary_data or {}
        story.append(
            Paragraph(
                f"Extracted <b>{len(claims)}</b> claims, matched <b>{len(evidence)}</b> evidence passages "
                f"(coverage: <b>{summary.get('evidence_coverage_pct', 0)}%</b>), flagged <b>{len(issues)}</b> "
                f"contradiction(s), and identified <b>{len(missing)}</b> missing-information gap(s). "
                f"Claims verified by evidence: <b>{q_sum['claims_verified']}</b>; insufficient evidence: <b>{q_sum['claims_insufficient_evidence']}</b>.",
                st["body"],
            )
        )

        # 4. Documents Reviewed
        story.append(Paragraph("4. Documents Reviewed", st["h2"]))
        story.append(
            self._kv_table(
                [
                    ["Filename", self._esc(audit.document_filename)],
                    ["Format / Pages", f"{audit.file_type.upper()} / {audit.page_count or 'N/A'} page(s)"],
                    ["SHA-256 Digest", audit.document_hash or "Not recorded"],
                    ["Uploaded At", audit.upload_timestamp.strftime("%Y-%m-%d %H:%M UTC")],
                ]
            )
        )

        # 5. Domain Classification
        story.append(Paragraph("5. Domain Classification", st["h2"]))
        if dc:
            story.append(
                Paragraph(
                    f"Detected domains: <b>{self._esc(', '.join(dc.detected_domains or []))}</b> | "
                    f"Selected: <b>{self._esc(', '.join(dc.selected_domains or []))}</b> | "
                    f"User Confirmed: <b>{'Yes' if dc.confirmed_by_user else 'No (Auto-classified)'}</b>.",
                    st["body"],
                )
            )
        else:
            story.append(Paragraph("Domain classification not explicitly run; general audit pipeline applied.", st["muted"]))

        # 6. Key Findings
        story.append(Paragraph("6. Key Findings & Claim Provenance", st["h2"]))
        if claims:
            c_rows = [["Code", "Category", "Page", "Status", "Claim Summary"]]
            for c in claims[:40]:
                evs = ev_by_claim.get(c.id, [])
                c_rows.append(
                    [
                        c.claim_code,
                        c.category,
                        str(c.page_number or "?"),
                        self._esc(c.status),
                        Paragraph(f"{self._esc(c.text)}<br/><font size='8' color='#526075'>Evidence refs: {len(evs)} | {self._esc(c.explanation or '')}</font>", st["body"]),
                    ]
                )
            ctbl = Table(c_rows, colWidths=[0.65 * inch, 0.9 * inch, 0.45 * inch, 1.45 * inch, 3.55 * inch], repeatRows=1)
            ctbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8.2),
                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, CREAM]), ("PADDING", (0, 0), (-1, -1), 4.5),
            ]))
            story.append(ctbl)
        else:
            story.append(Paragraph("No auditable claims were extracted.", st["muted"]))

        # 7. Evidence and Citations
        story.append(Paragraph("7. Evidence and Citations", st["h2"]))
        if evidence:
            e_rows = [["Code", "Source & Page", "Method / Score", "Verification", "Passage"]]
            for e in evidence[:30]:
                e_rows.append(
                    [
                        e.evidence_code,
                        f"{self._esc(e.source_document[:28])} p.{e.page_number or '?'}",
                        f"{self._esc(e.retrieval_method or 'hybrid')} ({e.similarity_score:.2f})",
                        f"{self._esc(e.relationship_type)} / NLI: {self._esc(e.nli_label or 'N/A')}",
                        Paragraph(self._esc(e.evidence_text[:200]), st["body"]),
                    ]
                )
            etbl = Table(e_rows, colWidths=[0.6 * inch, 1.3 * inch, 1.15 * inch, 1.25 * inch, 2.7 * inch], repeatRows=1)
            etbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), TEAL), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
                ("PADDING", (0, 0), (-1, -1), 4),
            ]))
            story.append(etbl)
        else:
            story.append(Paragraph("No internal evidence passages matched.", st["muted"]))

        # 8. Contradictions
        story.append(Paragraph("8. Contradictions & Inconsistencies", st["h2"]))
        if issues:
            for iss in issues:
                pages_str = ", ".join(str(p) for p in (iss.page_references or [])) or "N/A"
                story.append(
                    Paragraph(
                        f"<b>{iss.issue_code} — {self._esc(iss.title)}</b> (Priority: {iss.priority.upper()} | Pages: {pages_str})<br/>"
                        f"{self._esc(iss.description)}<br/><font size='8' color='#526075'>{self._esc(iss.explanation)}</font>",
                        st["body"],
                    )
                )
                story.append(Spacer(1, 4))
        else:
            story.append(Paragraph("No internal contradictions were detected.", st["muted"]))

        # 9. Missing Information
        story.append(Paragraph("9. Missing Information & Documentation Gaps", st["h2"]))
        if missing:
            for gap in missing:
                story.append(
                    Paragraph(
                        f"<b>{gap.gap_code} — {self._esc(gap.title)}</b> ({gap.priority.upper()})<br/>"
                        f"{self._esc(gap.description)}<br/><font size='8' color='#526075'>Impact: {self._esc(gap.why_it_matters)}</font>",
                        st["body"],
                    )
                )
                story.append(Spacer(1, 4))
        else:
            story.append(Paragraph("No documentation gaps flagged.", st["muted"]))

        # 10. Risk Assessment
        story.append(Paragraph("10. Risk Assessment", st["h2"]))
        high_issues = sum(1 for i in issues if i.priority in ("high", "critical"))
        story.append(
            Paragraph(
                f"Assessment classification: <b>{self._esc(audit.assessment or 'Pending')}</b>. "
                f"High/critical contradiction flags: <b>{high_issues}</b>; unresolved items: <b>{q_sum['unresolved_findings']}</b>. "
                "TrustChain AI does not reduce multi-dimensional findings into an arbitrary overall trust score.",
                st["body"],
            )
        )

        # 11. Uncertainty and Limitations
        story.append(Paragraph("11. Uncertainty and Limitations", st["h2"]))
        story.append(
            Paragraph(
                "Evidence retrieval similarity measures topical overlap and does not guarantee factual correctness. "
                f"Analysis mode: <b>{self._esc(audit.analysis_mode)}</b>. Internal source verification status: "
                f"{sum(1 for s in sources if s.verification_status == 'Verified')} of {len(sources)} source(s) independently verified. "
                "All AI-generated findings require human judgment prior to regulatory or financial sign-off.",
                st["body"],
            )
        )

        # 12. Human Review Status
        story.append(Paragraph("12. Human Review Status", st["h2"]))
        story.append(
            Paragraph(
                f"Status: <b>{review_status}</b>. Confirmed findings: <b>{q_sum['finding_provenance']['human_confirmed']}</b>; "
                f"Rejected/false positives: <b>{q_sum['finding_provenance']['rejected']}</b>.",
                st["body"],
            )
        )

        # 13. Recommendations
        story.append(Paragraph("13. Recommendations", st["h2"]))
        for rec in audit.recommendations or [{"priority": "medium", "title": "Human Review", "action": "Verify flagged claims against primary source documents."}]:
            story.append(
                Paragraph(
                    f"&bull; <b>[{self._esc(str(rec.get('priority', 'medium')).upper())}] {self._esc(str(rec.get('title', '')))}</b>: "
                    f"{self._esc(str(rec.get('action', '')))}",
                    st["body"],
                )
            )

        # 14. Methodology
        story.append(Paragraph("14. Methodology", st["h2"]))
        story.append(
            Paragraph(
                "8-stage TrustChain AI pipeline: (1) magic-byte validation & SHA-256 hashing, (2) page-aware extraction & OCR fallback, "
                "(3) claim extraction, (4) domain categorization, (5) hybrid TF-IDF/semantic retrieval + NLI classification, "
                "(6) cross-page contradiction detection, (7) checklist & AI gap analysis, (8) explainable assessment & provenance graph.",
                st["body"],
            )
        )

        # 15. Audit Trail and Report Metadata
        story.append(Paragraph("15. Audit Trail & Report Metadata", st["h2"]))
        story.append(
            self._kv_table(
                [
                    ["Hash Chain Valid", f"{integrity.get('verified', True)} ({integrity.get('events_checked', len(events))} event(s))"],
                    ["Embedding / NLI", f"{audit.embedding_model or 'hybrid_tfidf_lsa'} / {audit.nli_model or 'heuristic_nli'}"],
                    ["Completed At", audit.completed_at.strftime("%Y-%m-%d %H:%M UTC") if audit.completed_at else "N/A"],
                ]
            )
        )

        doc.build(story, onFirstPage=self._draw_chrome, onLaterPages=self._draw_chrome)
        return buf.getvalue()

    def generate_investigation_pdf(self, db: Session, investigation: Investigation) -> bytes:
        links = (
            db.query(InvestigationDocument)
            .filter(InvestigationDocument.investigation_id == investigation.id)
            .order_by(InvestigationDocument.added_at.asc())
            .all()
        )
        link_audit_ids = [l.audit_id for l in links]
        audits_map = (
            {a.id: a for a in db.query(Audit).filter(Audit.id.in_(link_audit_ids)).all()}
            if link_audit_ids
            else {}
        )
        audits = [audits_map[l.audit_id] for l in links if l.audit_id in audits_map]
        audit_ids = [a.id for a in audits]
        claims = db.query(Claim).filter(Claim.audit_id.in_(audit_ids)).all() if audit_ids else []
        evidence = db.query(Evidence).filter(Evidence.audit_id.in_(audit_ids)).all() if audit_ids else []
        inv_findings = db.query(InvestigationFinding).filter(InvestigationFinding.investigation_id == investigation.id).order_by(InvestigationFinding.risk_score.desc()).all()
        ag_findings = db.query(AgentFinding).filter(AgentFinding.investigation_id == investigation.id).all()
        disagreements = db.query(AgentDisagreement).filter(AgentDisagreement.investigation_id == investigation.id).all()
        approvals = db.query(ApprovalRecord).filter(ApprovalRecord.investigation_id == investigation.id).order_by(ApprovalRecord.created_at.desc()).all()
        plan = db.query(InvestigationPlan).filter(InvestigationPlan.investigation_id == investigation.id).order_by(InvestigationPlan.created_at.desc()).first()
        org = db.query(Organization).filter(Organization.id == investigation.organization_id).first()
        org_name = org.name if org else investigation.organization_id
        q_sum = quality_summary_service.summarize_investigation(
            db,
            investigation,
            links=links,
            audits=audits,
            claims=claims,
            inv_findings=inv_findings,
            ag_findings=ag_findings,
        )
        integrity = integrity_service.verify_investigation_chain(db, investigation.id)

        buf = BytesIO()
        doc = SimpleDocTemplate(
            buf, pagesize=LETTER,
            leftMargin=0.65 * inch, rightMargin=0.65 * inch,
            topMargin=0.7 * inch, bottomMargin=0.7 * inch,
            title=f"TrustChain AI Investigation Deliverable — {investigation.id}",
        )
        st = self._styles()
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        domains_str = ", ".join(plan.selected_domains) if plan and plan.selected_domains else "Multi-domain / Auto"
        model_meta = ", ".join({f"{a.model_provider or 'heuristic'}/{a.model_version}" for a in audits}) or "heuristic"

        story = [
            Paragraph("TRUSTCHAIN AI &bull; MULTI-DOCUMENT INVESTIGATION DELIVERABLE", st["sub"]),
            Paragraph(self._esc(investigation.name), st["title"]),
            Paragraph(self._esc(investigation.description or "Cross-document verification and risk assessment report."), st["body"]),
            Spacer(1, 10),
            self._kv_table(
                [
                    ["Generation Date", generated_at],
                    ["Investigation ID", investigation.id],
                    ["Organization", f"{org_name} ({investigation.organization_id})"],
                    ["Application Version", settings.APP_VERSION],
                    ["Model Metadata", self._esc(model_meta)],
                    ["Verification Methods", "Hybrid Retrieval, NLI, Adversarial Verifier & Domain Engines"],
                    ["Human Review Status", investigation.approval_status],
                ]
            ),
            PageBreak(),
            Paragraph("2. Investigation Overview", st["h2"]),
            Paragraph(f"Documents processed: <b>{q_sum['documents_processed']}</b> | Processing status: <b>{self._esc(investigation.processing_status)}</b> | Duration: <b>{q_sum['processing_duration_seconds'] or 'N/A'}s</b>.", st["body"]),
            Paragraph("3. Executive Summary", st["h2"]),
            Paragraph(
                f"Claims extracted: <b>{q_sum['claims_extracted']}</b>; verified by evidence: <b>{q_sum['claims_verified']}</b>; "
                f"insufficient evidence: <b>{q_sum['claims_insufficient_evidence']}</b>; contradictions: <b>{q_sum['contradictions_detected']}</b>; "
                f"missing info gaps: <b>{q_sum['missing_information_detected']}</b>.",
                st["body"],
            ),
            Paragraph("4. Documents Reviewed", st["h2"]),
        ]
        if audits:
            d_rows = [["Audit ID", "Filename", "Pages", "SHA-256 (Prefix)", "Assessment"]]
            for a in audits:
                d_rows.append([a.id, self._esc(a.document_filename), str(a.page_count or "?"), (a.document_hash or "N/A")[:16], self._esc(a.assessment or a.processing_status)])
            dtbl = Table(d_rows, colWidths=[1.05 * inch, 2.3 * inch, 0.55 * inch, 1.3 * inch, 1.8 * inch], repeatRows=1)
            dtbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTSIZE", (0, 0), (-1, -1), 8.2), ("GRID", (0, 0), (-1, -1), 0.4, BORDER), ("PADDING", (0, 0), (-1, -1), 4.5),
            ]))
            story.append(dtbl)

        story.append(Paragraph("5. Domain Classification", st["h2"]))
        story.append(Paragraph(f"Active domains: <b>{self._esc(domains_str)}</b>.", st["body"]))

        story.append(Paragraph("6. Key Findings (Cross-Document & Agent)", st["h2"]))
        for f in inv_findings[:25]:
            story.append(
                Paragraph(
                    f"<b>{self._esc(f.finding_code)} [{self._esc(f.risk_category)}]</b> — {self._esc(f.title)} "
                    f"(Review: {self._esc(f.review_status)} | Pages: {', '.join(str(p) for p in (f.page_references or [])) or 'N/A'})<br/>"
                    f"{self._esc(f.description)}",
                    st["body"],
                )
            )
            story.append(Spacer(1, 3))
        for af in ag_findings[:25]:
            story.append(
                Paragraph(
                    f"<b>{self._esc(af.finding_code)} ({self._esc(af.agent_id)})</b> | Verification: <b>{self._esc(af.verification_status)}</b> | Human: <b>{self._esc(af.human_review_status)}</b><br/>"
                    f"{self._esc(af.description)}",
                    st["body"],
                )
            )
            story.append(Spacer(1, 3))

        story.append(Paragraph("7. Evidence & Citations", st["h2"]))
        story.append(Paragraph(f"Total traceable evidence passages across corpus: <b>{len(evidence)}</b> across <b>{len(claims)}</b> claims.", st["body"]))

        story.append(Paragraph("8. Contradictions & Disagreements", st["h2"]))
        contra_items = [f for f in inv_findings if f.finding_type == "cross_doc_contradiction"]
        if contra_items or disagreements:
            for c in contra_items:
                story.append(Paragraph(f"&bull; <b>{self._esc(c.finding_code)}</b>: {self._esc(c.description)}", st["body"]))
            for d in disagreements:
                story.append(Paragraph(f"&bull; <b>[{self._esc(d.status)}] {self._esc(d.disagreement_type)}</b>: {self._esc(d.description)}", st["body"]))
        else:
            story.append(Paragraph("No cross-document contradictions or unresolved agent disagreements.", st["muted"]))

        story.append(Paragraph("9. Missing Information", st["h2"]))
        miss_items = [f for f in inv_findings if f.finding_type == "cross_doc_missing_info"]
        if miss_items:
            for m in miss_items:
                story.append(Paragraph(f"&bull; <b>{self._esc(m.finding_code)}</b>: {self._esc(m.description)}", st["body"]))
        else:
            story.append(Paragraph("No cross-document missing information findings flagged.", st["muted"]))

        story.append(Paragraph("10. Risk Assessment", st["h2"]))
        story.append(
            Paragraph(
                f"Critical/High findings: <b>{sum(1 for f in inv_findings if f.risk_category in ('Critical', 'High'))}</b>; "
                f"Estimated cost: <b>${q_sum['estimated_cost_usd']:.4f}</b>.",
                st["body"],
            )
        )

        story.append(Paragraph("11. Uncertainty and Limitations", st["h2"]))
        story.append(Paragraph(self._esc(q_sum["limitations_note"]), st["body"]))

        story.append(Paragraph("12. Human Review Status", st["h2"]))
        latest_app = approvals[0] if approvals else None
        story.append(
            Paragraph(
                f"Approval status: <b>{self._esc(investigation.approval_status)}</b>. "
                + (f"Latest action by {self._esc(latest_app.reviewer)}: {self._esc(latest_app.comment or '')}" if latest_app else "Awaiting formal sign-off."),
                st["body"],
            )
        )

        story.append(Paragraph("13. Recommendations", st["h2"]))
        for rec in investigation.recommendations or [{"priority": "high", "title": "Resolve Open Findings", "action": "Complete human review of flagged contradictions and missing evidence."}]:
            story.append(Paragraph(f"&bull; <b>{self._esc(str(rec.get('title', '')))}</b>: {self._esc(str(rec.get('action', '')))}", st["body"]))

        story.append(Paragraph("14. Methodology", st["h2"]))
        story.append(Paragraph("Multi-document ingestion, cross-document comparison, domain-engine verification, adversarial verification, and human approval workflow.", st["body"]))

        story.append(Paragraph("15. Audit Trail & Report Metadata", st["h2"]))
        story.append(
            self._kv_table(
                [
                    ["Hash Chain Valid", f"{integrity.get('verified', True)} ({integrity.get('events_checked', 0)} event(s))"],
                    ["Provenance Breakdown", f"AI-generated: {q_sum['finding_provenance']['ai_generated']}, Evidence-supported: {q_sum['finding_provenance']['evidence_supported']}, Human-confirmed: {q_sum['finding_provenance']['human_confirmed']}, Unresolved: {q_sum['finding_provenance']['unresolved']}"],
                ]
            )
        )

        doc.build(story, onFirstPage=self._draw_chrome, onLaterPages=self._draw_chrome)
        return buf.getvalue()

    def export_audit_csv(self, db: Session, audit: Audit) -> str:
        claims = db.query(Claim).filter(Claim.audit_id == audit.id).order_by(Claim.claim_code).all()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["audit_id", "claim_code", "category", "page_number", "priority", "status", "claim_text", "explanation"])
        for c in claims:
            w.writerow([
                _csv_safe(audit.id),
                _csv_safe(c.claim_code),
                _csv_safe(c.category),
                c.page_number if c.page_number is not None else "",
                _csv_safe(c.priority),
                _csv_safe(c.status),
                _csv_safe(c.text),
                _csv_safe(c.explanation),
            ])
        return buf.getvalue()

    def export_investigation_csv(self, db: Session, investigation: Investigation) -> str:
        findings = db.query(InvestigationFinding).filter(InvestigationFinding.investigation_id == investigation.id).order_by(InvestigationFinding.risk_score.desc()).all()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["investigation_id", "finding_code", "finding_type", "risk_category", "risk_score", "review_status", "title", "description", "page_references"])
        for f in findings:
            w.writerow([
                _csv_safe(investigation.id),
                _csv_safe(f.finding_code),
                _csv_safe(f.finding_type),
                _csv_safe(f.risk_category),
                f.risk_score,
                _csv_safe(f.review_status),
                _csv_safe(f.title),
                _csv_safe(f.description),
                _csv_safe(", ".join(str(p) for p in (f.page_references or []))),
            ])
        return buf.getvalue()

    @staticmethod
    def _draw_chrome(canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(0.65 * inch, 0.45 * inch, "TrustChain AI — Evidence-Relative Audit Report")
        canvas.drawRightString(LETTER[0] - 0.65 * inch, 0.45 * inch, f"Page {doc.page}")
        canvas.restoreState()

    @staticmethod
    def _esc(text: str) -> str:
        return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def generate_orchestrated_investigation_pdf(
        self,
        db: Session,
        investigation,
        plan,
        tasks: list,
        findings: list,
        disagreements: list,
        consensus: dict,
    ) -> bytes:
        return self.generate_investigation_pdf(db, investigation)


pdf_report_service = PdfReportService()
