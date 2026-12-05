from datetime import datetime, timezone
from typing import Any, Optional
from sqlalchemy.orm import Session
from app.core.config import settings
from app.models.audit import (
    Audit,
    AuditFeedback,
    AuditIssue,
    Claim,
    Evidence,
    MissingInformation,
    Source,
)
from app.models.domain import ContractClause, ContractObligation, FinancialFinding
from app.models.investigation import (
    ApprovalRecord,
    DocumentComparison,
    Investigation,
    InvestigationDocument,
    InvestigationFinding,
)
from app.services.version_comparison_service import version_comparison_service


def _classify_finding_provenance(
    review_status: str,
    *,
    has_evidence: bool,
    investigation_approved: bool,
) -> str:
    low = (review_status or "").lower()
    if low in ("resolved", "confirmed", "approved") and investigation_approved:
        return "Human-approved conclusion"
    if low in ("resolved", "rejected", "escalated", "under review", "confirmed"):
        return "Human-reviewed finding"
    if has_evidence:
        return "Evidence-supported finding"
    return "AI-generated observation"


class UpdatedAuditReportService:
    """
    Phase 3: Generates a 10-section consolidated Updated Audit Report grounded
    strictly in stored Investigation, Audit, Claim, Evidence, Issue, Domain,
    Comparison, Feedback, and Approval records.
    """

    def build_report_payload(
        self,
        db: Session,
        org_id: str,
        baseline_audit: Audit,
        updated_audit: Audit,
        comparison: DocumentComparison,
        *,
        report_id: str,
        report_version_label: str,
        investigation: Optional[Investigation] = None,
    ) -> dict[str, Any]:
        generated_at = datetime.now(timezone.utc).isoformat()
        diff = comparison.text_diff_summary or {}
        claim_changes = comparison.claim_changes or []
        impact_summary = comparison.impact_summary or {}

        src_claims = db.query(Claim).filter(Claim.audit_id == baseline_audit.id).order_by(Claim.claim_code).all()
        tgt_claims = db.query(Claim).filter(Claim.audit_id == updated_audit.id).order_by(Claim.claim_code).all()
        tgt_evidence = db.query(Evidence).filter(Evidence.audit_id == updated_audit.id).order_by(Evidence.evidence_code).all()
        src_evidence = db.query(Evidence).filter(Evidence.audit_id == baseline_audit.id).order_by(Evidence.evidence_code).all()
        tgt_issues = db.query(AuditIssue).filter(AuditIssue.audit_id == updated_audit.id).order_by(AuditIssue.issue_code).all()
        tgt_missing = (
            db.query(MissingInformation)
            .filter(MissingInformation.audit_id == updated_audit.id)
            .order_by(MissingInformation.gap_code)
            .all()
        )
        tgt_sources = db.query(Source).filter(Source.audit_id == updated_audit.id).order_by(Source.source_code).all()
        tgt_feedback = db.query(AuditFeedback).filter(AuditFeedback.audit_id == updated_audit.id).all()

        if "financial_impact" not in impact_summary or "compliance_impact" not in impact_summary:
            enriched = version_comparison_service.build_domain_impact_analysis(
                db,
                baseline_audit,
                updated_audit,
                added_blocks=diff.get("added_blocks", []),
                removed_blocks=diff.get("removed_blocks", []),
                modified_blocks=diff.get("modified_blocks", []),
                claim_changes=claim_changes,
                numerical_changes=comparison.numerical_changes or [],
                src_claims=src_claims,
                tgt_claims=tgt_claims,
                src_ev_count=len(src_evidence),
                tgt_ev_count=len(tgt_evidence),
            )
            impact_summary = {**impact_summary, **enriched}

        fin_impact = impact_summary.get("financial_impact", {})
        comp_impact = impact_summary.get("compliance_impact", {})
        reverify_reqs = impact_summary.get("evidence_reverification_requirements", [])

        inv_findings: list[InvestigationFinding] = []
        approvals: list[ApprovalRecord] = []
        inv_docs: list[InvestigationDocument] = []
        if investigation:
            inv_findings = (
                db.query(InvestigationFinding)
                .filter(InvestigationFinding.investigation_id == investigation.id)
                .order_by(InvestigationFinding.risk_score.desc())
                .all()
            )
            approvals = (
                db.query(ApprovalRecord)
                .filter(ApprovalRecord.investigation_id == investigation.id)
                .order_by(ApprovalRecord.created_at.desc())
                .all()
            )
            inv_docs = (
                db.query(InvestigationDocument)
                .filter(InvestigationDocument.investigation_id == investigation.id)
                .all()
            )

        audit_ids_scope = list({baseline_audit.id, updated_audit.id, *[d.audit_id for d in inv_docs]})
        fin_findings = (
            db.query(FinancialFinding)
            .filter(FinancialFinding.audit_id.in_(audit_ids_scope))
            .all()
        )
        obligations = (
            db.query(ContractObligation)
            .filter(ContractObligation.audit_id.in_(audit_ids_scope))
            .all()
        )
        clauses = (
            db.query(ContractClause)
            .filter(ContractClause.audit_id.in_(audit_ids_scope))
            .all()
        )

        added_claims = [c for c in claim_changes if c.get("change_type") == "Added"]
        removed_claims = [c for c in claim_changes if c.get("change_type") == "Removed"]
        modified_claims = [c for c in claim_changes if c.get("change_type") == "Modified"]

        inv_approved = bool(investigation and (investigation.approval_status or "").lower() == "approved")

        # Distinguish findings carefully across the 4 provenance categories
        applicable_existing: list[dict[str, Any]] = []
        affected_by_changes: list[dict[str, Any]] = []
        newly_identified: list[dict[str, Any]] = []
        awaiting_reverification: list[dict[str, Any]] = []

        changed_text_corpus = " ".join(
            f"{c.get('previous_claim') or ''} {c.get('new_claim') or ''}" for c in claim_changes
        ).lower()

        pending_review_items: list[dict[str, Any]] = []
        approved_items: list[dict[str, Any]] = []
        rejected_items: list[dict[str, Any]] = []

        for f in inv_findings:
            has_ev = bool(f.page_references or f.conflicting_values or f.related_claims)
            origin_class = _classify_finding_provenance(
                f.review_status,
                has_evidence=has_ev,
                investigation_approved=inv_approved,
            )
            item = {
                "id": f.id,
                "code": f.finding_code,
                "title": f.title,
                "finding_type": f.finding_type,
                "risk_category": f.risk_category,
                "risk_score": f.risk_score,
                "review_status": f.review_status,
                "origin_classification": origin_class,
                "description": f.description,
                "page_references": f.page_references or [],
                "assigned_reviewer": f.assigned_reviewer,
                "resolution_note": f.resolution_note,
            }

            mentions_changed_doc = updated_audit.document_filename in (f.related_documents or []) or (
                baseline_audit.document_filename in (f.related_documents or [])
            )
            overlaps_change = mentions_changed_doc and bool(claim_changes)
            if overlaps_change or any(tok in changed_text_corpus for tok in f.title.lower().split()[:3] if len(tok) > 4):
                affected_by_changes.append(item)
                awaiting_reverification.append(
                    {
                        **item,
                        "reverification_reason": "Related document was modified; existing finding cannot be auto-resolved and awaits human re-verification.",
                    }
                )
            else:
                applicable_existing.append(item)

            low_rev = (f.review_status or "Open").lower()
            if low_rev in ("open", "under review", "escalated", ""):
                pending_review_items.append(item)
            elif low_rev in ("rejected",):
                rejected_items.append(item)
            else:
                approved_items.append(item)

        # Target audit issues (from updated document V2)
        src_issue_titles = {
            i.title.strip().lower()
            for i in db.query(AuditIssue).filter(AuditIssue.audit_id == baseline_audit.id).all()
        }
        for iss in tgt_issues:
            fb_for_issue = [fb for fb in tgt_feedback if fb.finding_id == iss.id]
            has_fb = len(fb_for_issue) > 0
            origin_class = (
                "Human-reviewed finding"
                if has_fb
                else ("Evidence-supported finding" if iss.page_references else "AI-generated observation")
            )
            item = {
                "id": iss.id,
                "code": iss.issue_code,
                "title": iss.title,
                "finding_type": iss.issue_type,
                "risk_category": iss.priority,
                "review_status": fb_for_issue[0].feedback_category if has_fb else (iss.review_status or "Pending human verification"),
                "origin_classification": origin_class,
                "description": iss.description,
                "page_references": iss.page_references or [],
            }
            if iss.title.strip().lower() not in src_issue_titles:
                newly_identified.append(item)
            else:
                applicable_existing.append(item)

            if not has_fb:
                pending_review_items.append(item)

        # Newly added claims that represent unverified assertions also need verification
        for c_idx, cc in enumerate(added_claims, start=1):
            awaiting_reverification.append(
                {
                    "id": f"NEW-CLM-{c_idx:02d}",
                    "code": f"CHG-CLM-{c_idx:02d}",
                    "title": f"Newly Added Claim ({cc.get('category')})",
                    "risk_category": "Medium",
                    "review_status": "Pending human verification",
                    "origin_classification": "AI-generated observation",
                    "description": cc.get("new_claim") or "",
                    "reverification_reason": "Newly introduced in updated document version.",
                }
            )

        extracted_fin_values = [
            {
                "claim_code": c.claim_code,
                "page_number": c.page_number,
                "claim_text": c.text,
                "numerical_values": c.numerical_values or [],
                "status": c.status,
            }
            for c in tgt_claims
            if c.numerical_values
        ]

        # Financial Assessment details grounded strictly in DB + comparison
        monetary_discrepancies: list[dict[str, Any]] = [
            *fin_impact.get("total_value_changes", []),
            *[
                {
                    "category": ff.finding_type,
                    "before": ff.expected_value or "Not available in source data.",
                    "after": ff.reported_value,
                    "context": f"{ff.financial_item}: {ff.calculation_method}",
                }
                for ff in fin_findings
                if ff.difference
            ],
        ]

        po_invoice_items = [
            {
                "claim_code": c.claim_code,
                "page_number": c.page_number,
                "document": updated_audit.document_filename,
                "excerpt": c.text,
                "status": c.status,
            }
            for c in tgt_claims
            if any(k in c.text.lower() for k in ("invoice", "purchase order", "po ", "po#", "inv-", "subtotal", "total"))
        ]

        provenance_counts = {
            "ai_generated_observations": sum(
                1
                for x in [*applicable_existing, *affected_by_changes, *newly_identified]
                if x.get("origin_classification") == "AI-generated observation"
            ),
            "evidence_supported_findings": sum(
                1
                for x in [*applicable_existing, *affected_by_changes, *newly_identified]
                if x.get("origin_classification") == "Evidence-supported finding"
            ),
            "human_reviewed_findings": sum(
                1
                for x in [*applicable_existing, *affected_by_changes, *newly_identified]
                if x.get("origin_classification") == "Human-reviewed finding"
            ),
            "human_approved_conclusions": sum(
                1
                for x in [*applicable_existing, *affected_by_changes, *newly_identified]
                if x.get("origin_classification") == "Human-approved conclusion"
            ),
        }

        reviewer_comments = [
            {
                "reviewer": ap.reviewer,
                "decision": ap.new_status,
                "previous_status": ap.previous_status,
                "comment": ap.comment or "No comment recorded.",
                "timestamp": ap.created_at.isoformat() if ap.created_at else None,
            }
            for ap in approvals
        ]
        for fb in tgt_feedback:
            reviewer_comments.append(
                {
                    "reviewer": fb.reviewer_identifier or "Audit Reviewer",
                    "decision": fb.feedback_category,
                    "previous_status": "Pending",
                    "comment": fb.reviewer_comment or f"Marked as {fb.feedback_category}",
                    "timestamp": fb.created_at.isoformat() if fb.created_at else None,
                }
            )

        # Preserve strict rule: updated uploads keep final approval pending if pending items/changes remain
        if investigation and reviewer_comments:
            final_approval_status = investigation.approval_status
            if claim_changes and final_approval_status == "Approved":
                final_approval_status = "Re-verification required (V2 changes detected)"
        else:
            final_approval_status = "Pending human review"

        corrective_actions: list[str] = []
        if reverify_reqs:
            corrective_actions.append(
                f"Complete human verification for {len(reverify_reqs)} modified/changed claim or evidence item(s)."
            )
        if tgt_missing:
            corrective_actions.append(
                f"Resolve {len(tgt_missing)} missing information gap(s) flagged in {updated_audit.document_filename}."
            )
        if pending_review_items:
            corrective_actions.append(
                f"Review and disposition {len(pending_review_items)} pending audit/investigation finding(s)."
            )
        if not corrective_actions:
            corrective_actions.append(
                "Perform final human sign-off confirming parity between updated document V2 and archived baseline V1."
            )

        return {
            "report_id": report_id,
            "report_type": "updated_audit_report",
            "report_title": "Consolidated Updated Audit Report",
            "report_version": report_version_label,
            "governance_notice": (
                "Consolidated from verified source documents, stored investigation records, and version diffs. "
                "Pending items remain labeled Pending human verification and are never auto-approved."
            ),
            "sections": {
                "cover_page": {
                    "branding": "TrustChain AI",
                    "subtitle": "Consolidated Updated Audit Deliverable",
                    "investigation_title": investigation.name if investigation else f"Revision Audit — {updated_audit.document_filename}",
                    "investigation_id": investigation.id if investigation else "Not available in source data.",
                    "baseline_document": f"{baseline_audit.document_filename} ({baseline_audit.id})",
                    "updated_document": f"{updated_audit.document_filename} ({updated_audit.id})",
                    "generation_date": generated_at,
                    "report_version": report_version_label,
                    "application_version": settings.APP_VERSION,
                },
                "executive_summary": {
                    "investigation_overview": (
                        investigation.description
                        if investigation and investigation.description
                        else (
                            f"Consolidated audit report evaluating updated document {updated_audit.document_filename} "
                            f"against baseline {baseline_audit.document_filename}."
                        )
                    ),
                    "key_audit_findings": [
                        {
                            "code": f.get("code"),
                            "title": f.get("title"),
                            "risk_category": f.get("risk_category"),
                            "origin_classification": f.get("origin_classification"),
                            "review_status": f.get("review_status"),
                        }
                        for f in [*affected_by_changes, *newly_identified, *applicable_existing][:10]
                    ],
                    "important_version_changes": impact_summary.get("comparison_summary")
                    or "Not available in source data.",
                    "outstanding_risks": (
                        f"{len(pending_review_items)} item(s) await human review; "
                        f"{len(tgt_issues)} audit issue(s) and {len(tgt_missing)} missing information gap(s) detected on updated document."
                    ),
                    "provenance_classification_summary": provenance_counts,
                },
                "updated_document_analysis": {
                    "audit_id": updated_audit.id,
                    "filename": updated_audit.document_filename,
                    "file_type": updated_audit.file_type,
                    "page_count": updated_audit.page_count,
                    "processing_status": updated_audit.processing_status,
                    "assessment": updated_audit.assessment or "Pending assessment",
                    "total_claims_extracted": len(tgt_claims),
                    "newly_introduced_claims": added_claims,
                    "modified_claims": modified_claims,
                    "removed_claims": removed_claims,
                    "extracted_financial_information": extracted_fin_values,
                },
                "version_comparison_summary": {
                    "comparison_id": comparison.id,
                    "added_count": int(diff.get("added_count", 0)),
                    "removed_count": int(diff.get("removed_count", 0)),
                    "modified_count": int(diff.get("modified_count", 0)),
                    "added_information": diff.get("added_blocks", [])[:15],
                    "removed_information": diff.get("removed_blocks", [])[:15],
                    "modified_information": diff.get("modified_blocks", [])[:15],
                    "numerical_value_changes": comparison.numerical_changes or [],
                    "supporting_evidence_delta": comparison.evidence_changes or {},
                },
                "audit_findings": {
                    "applicable_existing_findings": applicable_existing,
                    "findings_affected_by_changes": affected_by_changes,
                    "newly_identified_findings": newly_identified,
                    "findings_awaiting_reverification": awaiting_reverification,
                },
                "financial_assessment": {
                    "monetary_discrepancies": monetary_discrepancies,
                    "quantity_discrepancies": fin_impact.get("quantity_changes", []),
                    "invoice_and_po_comparisons": po_invoice_items,
                    "arithmetic_verification": fin_impact.get("arithmetic_inconsistencies", []),
                    "supporting_financial_evidence": [
                        {
                            "evidence_code": ev.evidence_code,
                            "source_document": ev.source_document,
                            "page_number": ev.page_number,
                            "relationship_type": ev.relationship_type,
                            "excerpt": (ev.evidence_text or "")[:200],
                        }
                        for ev in tgt_evidence[:12]
                    ],
                },
                "compliance_assessment": {
                    "contractual_obligations": [
                        {
                            "source_clause": ob.source_clause,
                            "responsible_party": ob.responsible_party,
                            "deadline_or_trigger": ob.deadline_or_trigger,
                            "description": ob.description,
                            "status": ob.status,
                            "page_number": ob.page_number,
                        }
                        for ob in obligations
                    ]
                    or comp_impact.get("changed_contractual_obligations", []),
                    "approval_requirements": comp_impact.get("missing_approvals", []),
                    "missing_documentation": [
                        {
                            "gap_code": m.gap_code,
                            "topic": m.title,
                            "description": m.description,
                            "severity": m.priority,
                        }
                        for m in tgt_missing
                    ],
                    "compliance_risks": [
                        *(comp_impact.get("policy_change_signals", [])),
                        *[
                            {"clause_type": c.clause_type, "title": c.title, "governing_law": c.governing_law}
                            for c in clauses[:8]
                        ],
                    ],
                },
                "evidence_and_provenance": {
                    "source_documents": [
                        {
                            "audit_id": a.id,
                            "filename": a.document_filename,
                            "file_type": a.file_type,
                            "page_count": a.page_count,
                            "document_hash_prefix": (a.document_hash or "")[:16] or "Not available in source data.",
                        }
                        for a in (baseline_audit, updated_audit)
                    ],
                    "page_references": sorted(
                        {p for p in [*(c.page_number for c in tgt_claims), *(e.page_number for e in tgt_evidence)] if p is not None}
                    ),
                    "evidence_records": [
                        {
                            "evidence_id": ev.id,
                            "evidence_code": ev.evidence_code,
                            "source_document": ev.source_document,
                            "page_number": ev.page_number,
                            "relationship_type": ev.relationship_type,
                            "verification_status": ev.verification_status,
                            "similarity_score": round(float(ev.similarity_score or 0.0), 3),
                            "supporting_text": (ev.evidence_text or "")[:220],
                        }
                        for ev in tgt_evidence[:25]
                    ],
                    "registered_sources": [
                        {
                            "source_code": s.source_code,
                            "source_name": s.name,
                            "verification_status": s.verification_status,
                        }
                        for s in tgt_sources
                    ],
                },
                "auditor_review_and_approval": {
                    "pending_review_items": pending_review_items,
                    "approved_findings": approved_items,
                    "rejected_findings": rejected_items,
                    "reviewer_comments": reviewer_comments,
                    "final_approval_status": final_approval_status,
                },
                "final_conclusion": {
                    "overall_audit_status": updated_audit.assessment or "Pending human confirmation",
                    "outstanding_discrepancies": [
                        *(f.get("title") for f in awaiting_reverification[:8]),
                        *(m.title for m in tgt_missing[:5]),
                    ],
                    "required_corrective_actions": corrective_actions,
                    "final_reviewer_decision": (
                        "Pending human decision"
                        if final_approval_status.startswith("Pending") or "Re-verification" in final_approval_status
                        else final_approval_status
                    ),
                },
            },
        }


updated_audit_report_service = UpdatedAuditReportService()
