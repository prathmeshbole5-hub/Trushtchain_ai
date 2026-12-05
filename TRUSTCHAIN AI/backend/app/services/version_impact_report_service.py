from datetime import datetime, timezone
from typing import Any, Optional
from sqlalchemy.orm import Session
from app.models.audit import Audit, Claim, Evidence, Source
from app.models.investigation import (
    DocumentComparison,
    Investigation,
    InvestigationDocument,
)
from app.services.version_comparison_service import version_comparison_service


def resolve_linked_investigation(
    db: Session,
    org_id: str,
    baseline_audit_id: str,
    updated_audit_id: str,
    explicit_investigation_id: Optional[str] = None,
) -> Optional[Investigation]:
    """Resolves either the requested org-owned investigation or a shared/linked investigation."""
    if explicit_investigation_id:
        inv = db.query(Investigation).filter(Investigation.id == explicit_investigation_id).first()
        if inv and inv.organization_id == org_id:
            return inv
        return None

    inv_docs = (
        db.query(InvestigationDocument)
        .filter(InvestigationDocument.audit_id.in_([baseline_audit_id, updated_audit_id]))
        .all()
    )
    if not inv_docs:
        return None

    counts: dict[str, int] = {}
    for row in inv_docs:
        counts[row.investigation_id] = counts.get(row.investigation_id, 0) + 1
    ranked_ids = sorted(counts.keys(), key=lambda iid: counts[iid], reverse=True)
    for iid in ranked_ids:
        inv = db.query(Investigation).filter(Investigation.id == iid).first()
        if inv and inv.organization_id == org_id:
            return inv
    return None


class VersionImpactReportService:
    """
    Phase 2: Builds the structured 7-section Version Change Impact Report
    strictly from stored audits, DocumentComparison results, claims, and evidence.
    Never fabricates findings, values, or evidence, and never auto-approves items.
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

        # Backfill domain impact if comparison predated Phase 1 enrichment
        src_claims = db.query(Claim).filter(Claim.audit_id == baseline_audit.id).order_by(Claim.claim_code).all()
        tgt_claims = db.query(Claim).filter(Claim.audit_id == updated_audit.id).order_by(Claim.claim_code).all()
        tgt_evidence = db.query(Evidence).filter(Evidence.audit_id == updated_audit.id).order_by(Evidence.evidence_code).all()
        src_evidence = db.query(Evidence).filter(Evidence.audit_id == baseline_audit.id).order_by(Evidence.evidence_code).all()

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

        added_claims = [c for c in claim_changes if c.get("change_type") == "Added"]
        removed_claims = [c for c in claim_changes if c.get("change_type") == "Removed"]
        modified_claims = [c for c in claim_changes if c.get("change_type") == "Modified"]

        ev_by_claim_text: dict[str, list[dict[str, Any]]] = {}
        claim_id_to_text = {c.id: c.text.strip() for c in [*src_claims, *tgt_claims]}
        for ev in [*src_evidence, *tgt_evidence]:
            ctext = claim_id_to_text.get(ev.claim_id, "")
            if ctext:
                ev_by_claim_text.setdefault(ctext, []).append(
                    {
                        "evidence_code": ev.evidence_code,
                        "source_document": ev.source_document,
                        "page_number": ev.page_number,
                        "relationship_type": ev.relationship_type,
                        "verification_status": ev.verification_status,
                        "excerpt": (ev.evidence_text or "")[:180],
                    }
                )

        # 3. Detailed Change Analysis
        detailed_changes: list[dict[str, Any]] = []
        for idx, cc in enumerate(claim_changes, start=1):
            prev_txt = cc.get("previous_claim")
            new_txt = cc.get("new_claim")
            refs = []
            if prev_txt and prev_txt.strip() in ev_by_claim_text:
                refs.extend(ev_by_claim_text[prev_txt.strip()])
            if new_txt and new_txt.strip() in ev_by_claim_text:
                refs.extend(ev_by_claim_text[new_txt.strip()])

            detailed_changes.append(
                {
                    "change_id": f"CHG-{idx:02d}",
                    "change_classification": cc.get("change_type") or "Modified",
                    "category": cc.get("category") or "General Claim",
                    "previous_text": prev_txt or "Not present in baseline document.",
                    "updated_text": new_txt or "Removed from updated document.",
                    "page_before": cc.get("page_before"),
                    "page_after": cc.get("page_after"),
                    "related_claims": [t for t in (prev_txt, new_txt) if t],
                    "associated_evidence_references": refs[:6],
                    "impact_note": cc.get("impact_note") or "",
                    "origin_tag": "Evidence-supported finding" if refs else "AI-generated observation",
                    "review_status": "Pending human review",
                }
            )

        for m_idx, mb in enumerate(diff.get("modified_blocks", [])[:15], start=1):
            detailed_changes.append(
                {
                    "change_id": f"TXT-M{m_idx:02d}",
                    "change_classification": "Modified Text Block",
                    "category": "Document Content",
                    "previous_text": mb.get("before", ""),
                    "updated_text": mb.get("after", ""),
                    "page_before": None,
                    "page_after": None,
                    "related_claims": [],
                    "associated_evidence_references": [],
                    "impact_note": "Paragraph modified between baseline and updated versions; confirm impact on surrounding claims.",
                    "origin_tag": "AI-generated observation",
                    "review_status": "Pending human review",
                }
            )

        # 6. Auditor Action Items
        action_items: list[dict[str, Any]] = []
        for r_idx, req in enumerate(reverify_reqs[:20], start=1):
            action_items.append(
                {
                    "action_id": f"ACT-{r_idx:02d}",
                    "what_to_verify": req.get("subject", "Verify version change"),
                    "why_required": req.get("reason", "Document modification requires independent confirmation."),
                    "supporting_documents": [
                        baseline_audit.document_filename,
                        updated_audit.document_filename,
                    ],
                    "page_reference": req.get("page_reference"),
                    "suggested_reviewer_action": "Inspect source document page and record explicit confirmation or exception before approval.",
                    "review_status": "Pending human review",
                }
            )
        for gap in comp_impact.get("evidence_gaps", [])[:10]:
            action_items.append(
                {
                    "action_id": f"ACT-GAP-{gap.get('gap_code', '01')}",
                    "what_to_verify": f"{gap.get('gap_code')}: {gap.get('topic')}",
                    "why_required": gap.get("description", "Missing evidence flagged during document audit."),
                    "supporting_documents": [gap.get("document") or updated_audit.document_filename],
                    "page_reference": None,
                    "suggested_reviewer_action": "Obtain missing supporting document or record formal risk acceptance.",
                    "review_status": "Pending human review",
                }
            )

        total_changes = (
            int(diff.get("added_count", 0))
            + int(diff.get("removed_count", 0))
            + int(diff.get("modified_count", 0))
        )

        # Financial narrative
        has_fin = bool(fin_impact.get("has_changes"))
        fin_summary_note = (
            "Financial figures, quantities, or arithmetic checks changed or flagged across compared versions."
            if has_fin
            else "No quantity, unit price, currency, or arithmetic variances detected in available source data."
        )

        # Compliance narrative
        sources_count = (
            db.query(Source)
            .filter(Source.audit_id.in_([baseline_audit.id, updated_audit.id]))
            .count()
        )
        human_approval_status = (
            investigation.approval_status if investigation else "Pending human review"
        )
        # Never automatically mark approved purely from new version upload
        if human_approval_status == "Approved" and len(action_items) > 0:
            overall_assessment = (
                "Version changes identified after earlier approval — human re-confirmation required."
            )
        elif len(action_items) > 0:
            overall_assessment = (
                f"{len(action_items)} verification action item(s) remain pending human review across "
                f"{total_changes} text change(s) and {len(claim_changes)} claim change(s)."
            )
        else:
            overall_assessment = (
                "No claim or financial divergences detected in stored audit extractions; confirm baseline/target parity before sign-off."
            )

        return {
            "report_id": report_id,
            "report_type": "version_impact_report",
            "report_title": "Version Change Impact Report",
            "report_version": report_version_label,
            "governance_notice": (
                "This report is grounded strictly in stored TrustChain AI document extractions and comparison diffs. "
                "Uploading or comparing a newer document never automatically marks prior findings as resolved or approved."
            ),
            "sections": {
                "report_overview": {
                    "investigation_id": investigation.id if investigation else "Not linked to an investigation",
                    "investigation_name": investigation.name if investigation else "Standalone Document Comparison",
                    "baseline_document_id": baseline_audit.id,
                    "baseline_document_name": baseline_audit.document_filename,
                    "updated_document_id": updated_audit.id,
                    "updated_document_name": updated_audit.document_filename,
                    "comparison_id": comparison.id,
                    "comparison_date": comparison.created_at.isoformat() if comparison.created_at else generated_at,
                    "generation_timestamp": generated_at,
                    "source_records_checked": sources_count,
                },
                "executive_summary": {
                    "total_changes_detected": total_changes,
                    "added_blocks_count": int(diff.get("added_count", 0)),
                    "removed_blocks_count": int(diff.get("removed_count", 0)),
                    "modified_blocks_count": int(diff.get("modified_count", 0)),
                    "added_claims_count": len(added_claims),
                    "removed_claims_count": len(removed_claims),
                    "modified_claims_count": len(modified_claims),
                    "important_financial_changes_count": len(fin_impact.get("total_value_changes", []))
                    + len(fin_impact.get("arithmetic_inconsistencies", [])),
                    "changes_requiring_human_review": len(reverify_reqs),
                    "narrative": impact_summary.get("comparison_summary")
                    or (
                        f"Comparison detected {total_changes} text changes and {len(claim_changes)} claim changes "
                        f"between {baseline_audit.document_filename} and {updated_audit.document_filename}."
                    ),
                },
                "detailed_change_analysis": detailed_changes,
                "financial_impact": {
                    "has_changes": has_fin,
                    "summary_note": fin_summary_note,
                    "quantity_changes": fin_impact.get("quantity_changes", []),
                    "unit_price_changes": fin_impact.get("unit_price_changes", []),
                    "total_value_changes": fin_impact.get("total_value_changes", []),
                    "currency_differences": fin_impact.get("currency_differences", []),
                    "arithmetic_inconsistencies": fin_impact.get("arithmetic_inconsistencies", []),
                    "potential_financial_exposure": fin_impact.get("potential_financial_exposure", []),
                },
                "compliance_and_risk_impact": {
                    "missing_approvals": comp_impact.get("missing_approvals", []),
                    "changed_contractual_obligations": comp_impact.get("changed_contractual_obligations", []),
                    "evidence_gaps": comp_impact.get("evidence_gaps", []),
                    "potential_policy_violations": comp_impact.get("policy_change_signals", []),
                    "claims_requiring_reverification": reverify_reqs,
                },
                "auditor_action_items": action_items,
                "conclusion": {
                    "overall_change_assessment": overall_assessment,
                    "outstanding_verification_requirements": [
                        item["what_to_verify"] for item in action_items[:12]
                    ],
                    "human_approval_status": (
                        "Pending human review"
                        if human_approval_status in ("Pending review", "In review", "")
                        else human_approval_status
                    ),
                },
            },
        }


version_impact_report_service = VersionImpactReportService()
