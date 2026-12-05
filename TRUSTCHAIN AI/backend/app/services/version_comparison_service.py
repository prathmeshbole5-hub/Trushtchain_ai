import difflib
import re
import uuid
from typing import Any, Optional
from sqlalchemy.orm import Session
from app.models.audit import Audit, AuditIssue, Claim, DocumentChunk, Evidence, MissingInformation
from app.models.domain import ContractClause, ContractObligation, FinancialFinding
from app.models.investigation import DocumentComparison, DocumentVersion
from app.services.decision_trace_service import decision_trace_service


_QTY_PATTERN = re.compile(
    r"\b(?:qty|quantity|units?|seats?|licenses?|items?|hours?|hrs)\s*[:=#]?\s*(\d[\d,]*(?:\.\d+)?)\b"
    r"|\b(\d[\d,]*(?:\.\d+)?)\s+(?:units?|seats?|licenses?|items?|hours?|hrs|pcs|boxes|deliverables)\b",
    re.IGNORECASE,
)
_UNIT_PRICE_PATTERN = re.compile(
    r"(?:unit\s*price|rate|price\s*per\s*\w+|@\s*)\s*[:=]?\s*((?:USD|EUR|GBP|INR|₹|\$|€|£)?\s*\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)
_CURRENCY_TOKEN_PATTERN = re.compile(r"\b(USD|EUR|GBP|INR|AUD|CAD)\b|([$€£₹])", re.IGNORECASE)
_POLICY_KEYWORDS = (
    "approval",
    "approved",
    "sign-off",
    "signoff",
    "authorized",
    "termination",
    "liability",
    "indemnity",
    "confidential",
    "penalty",
    "sla",
    "compliance",
    "gdpr",
    "soc 2",
    "iso",
    "obligation",
    "must",
    "shall",
)


def _extract_quantities(text: str) -> list[str]:
    found: list[str] = []
    for m in _QTY_PATTERN.finditer(text or ""):
        val = (m.group(1) or m.group(2) or "").strip()
        if val and m.group(0).strip() not in found:
            found.append(m.group(0).strip())
    return found


def _extract_unit_prices(text: str) -> list[str]:
    found: list[str] = []
    for m in _UNIT_PRICE_PATTERN.finditer(text or ""):
        snippet = m.group(0).strip()
        if snippet and snippet not in found:
            found.append(snippet)
    return found


def _extract_currencies(text: str, numerical_values: Optional[list[dict[str, Any]]] = None) -> set[str]:
    currencies: set[str] = set()
    symbol_map = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR"}
    for m in _CURRENCY_TOKEN_PATTERN.finditer(text or ""):
        code = (m.group(1) or symbol_map.get(m.group(2) or "", "")).upper()
        if code:
            currencies.add(code)
    for nv in numerical_values or []:
        cur = str(nv.get("currency") or "").strip().upper()
        if cur:
            currencies.add(symbol_map.get(cur, cur))
    return currencies


class VersionComparisonService:
    """
    Manages document version links and performs structured comparison between
    two audited document versions (text diff, numerical changes, claim changes,
    evidence changes, financial/compliance impact, and re-verification requirements).
    """

    def link_version(
        self,
        db: Session,
        audit: Audit,
        version_label: str,
        document_group_id: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> DocumentVersion:
        group_id = document_group_id or f"GRP-{uuid.uuid4().hex[:8].upper()}"
        ver = DocumentVersion(
            id=str(uuid.uuid4()),
            document_group_id=group_id,
            audit_id=audit.id,
            version_label=version_label.strip(),
            document_filename=audit.document_filename,
            notes=notes,
        )
        db.add(ver)
        db.commit()
        db.refresh(ver)
        return ver

    def list_versions(self, db: Session, audit_id: str) -> list[DocumentVersion]:
        existing = db.query(DocumentVersion).filter(DocumentVersion.audit_id == audit_id).first()
        if not existing:
            return []
        return (
            db.query(DocumentVersion)
            .filter(DocumentVersion.document_group_id == existing.document_group_id)
            .order_by(DocumentVersion.created_at.asc())
            .all()
        )

    def build_domain_impact_analysis(
        self,
        db: Session,
        source_audit: Audit,
        target_audit: Audit,
        *,
        added_blocks: list[str],
        removed_blocks: list[str],
        modified_blocks: list[dict[str, str]],
        claim_changes: list[dict[str, Any]],
        numerical_changes: list[dict[str, Any]],
        src_claims: list[Claim],
        tgt_claims: list[Claim],
        src_ev_count: int,
        tgt_ev_count: int,
    ) -> dict[str, Any]:
        """Computes strictly grounded financial, compliance, and re-verification impacts."""
        quantity_changes: list[dict[str, Any]] = []
        unit_price_changes: list[dict[str, Any]] = []
        total_value_changes: list[dict[str, Any]] = []
        currency_differences: list[dict[str, Any]] = []
        arithmetic_inconsistencies: list[dict[str, Any]] = []
        potential_exposures: list[dict[str, Any]] = []

        src_currencies: set[str] = set()
        tgt_currencies: set[str] = set()
        for c in src_claims:
            src_currencies |= _extract_currencies(c.text, c.numerical_values)
        for c in tgt_claims:
            tgt_currencies |= _extract_currencies(c.text, c.numerical_values)

        if src_currencies != tgt_currencies and (src_currencies or tgt_currencies):
            currency_differences.append(
                {
                    "baseline_currencies": sorted(src_currencies) or ["Not specified"],
                    "updated_currencies": sorted(tgt_currencies) or ["Not specified"],
                    "note": "Currency symbols/codes differ between baseline and updated versions.",
                }
            )

        for mb in modified_blocks:
            before_txt = mb.get("before", "")
            after_txt = mb.get("after", "")
            q_before = _extract_quantities(before_txt)
            q_after = _extract_quantities(after_txt)
            if q_before != q_after and (q_before or q_after):
                quantity_changes.append(
                    {
                        "before": ", ".join(q_before) if q_before else "Not specified",
                        "after": ", ".join(q_after) if q_after else "Not specified",
                        "context": after_txt[:180],
                    }
                )
            u_before = _extract_unit_prices(before_txt)
            u_after = _extract_unit_prices(after_txt)
            if u_before != u_after and (u_before or u_after):
                unit_price_changes.append(
                    {
                        "before": ", ".join(u_before) if u_before else "Not specified",
                        "after": ", ".join(u_after) if u_after else "Not specified",
                        "context": after_txt[:180],
                    }
                )

        # Total value & claim-level numerical delta checks
        for nc in numerical_changes:
            before_nums = nc.get("before") or []
            after_nums = nc.get("after") or []
            total_value_changes.append(
                {
                    "category": nc.get("category") or "Financial Value",
                    "before": ", ".join(str(x) for x in before_nums) if before_nums else "None",
                    "after": ", ".join(str(x) for x in after_nums) if after_nums else "None",
                    "context": nc.get("context") or "",
                }
            )

        # Check stored FinancialFindings + AuditIssues for arithmetic/financial variances
        fin_rows = (
            db.query(FinancialFinding)
            .filter(FinancialFinding.audit_id.in_([source_audit.id, target_audit.id]))
            .all()
        )
        for ff in fin_rows:
            entry = {
                "document": ff.document_filename,
                "audit_id": ff.audit_id,
                "finding_type": ff.finding_type,
                "financial_item": ff.financial_item,
                "reported_value": ff.reported_value,
                "expected_value": ff.expected_value,
                "difference": ff.difference,
                "currency": ff.currency,
                "page_number": ff.page_number,
                "note": ff.calculation_method,
            }
            if ff.finding_type == "arithmetic_check":
                arithmetic_inconsistencies.append(entry)
            if ff.difference:
                potential_exposures.append(
                    {
                        "source_document": ff.document_filename,
                        "item": ff.financial_item,
                        "variance": ff.difference,
                        "currency": ff.currency or "",
                        "page_number": ff.page_number,
                        "evidence_basis": ff.calculation_method,
                    }
                )

        tgt_issues = (
            db.query(AuditIssue)
            .filter(AuditIssue.audit_id == target_audit.id)
            .order_by(AuditIssue.issue_code)
            .all()
        )
        for iss in tgt_issues:
            low_title = f"{iss.title} {iss.issue_type} {iss.description}".lower()
            if any(k in low_title for k in ("arithmetic", "total", "mismatch", "calculation", "variance")):
                page_refs = iss.page_references or []
                arithmetic_inconsistencies.append(
                    {
                        "document": target_audit.document_filename,
                        "audit_id": target_audit.id,
                        "finding_type": iss.issue_type,
                        "financial_item": iss.title,
                        "reported_value": iss.description[:140],
                        "expected_value": None,
                        "difference": None,
                        "currency": None,
                        "page_number": page_refs[0] if page_refs else None,
                        "note": f"[{iss.priority}] Flagged on updated version ({iss.issue_code}).",
                    }
                )

        # Compliance impact grounded in MissingInformation, ContractObligation, ContractClause, and policy diffs
        missing_gaps = (
            db.query(MissingInformation)
            .filter(MissingInformation.audit_id.in_([source_audit.id, target_audit.id]))
            .all()
        )
        obligations = (
            db.query(ContractObligation)
            .filter(ContractObligation.audit_id.in_([source_audit.id, target_audit.id]))
            .all()
        )
        clauses = (
            db.query(ContractClause)
            .filter(ContractClause.audit_id.in_([source_audit.id, target_audit.id]))
            .all()
        )

        missing_approvals: list[dict[str, Any]] = []
        evidence_gaps: list[dict[str, Any]] = []
        for gap in missing_gaps:
            gap_rec = {
                "audit_id": gap.audit_id,
                "document": (
                    target_audit.document_filename if gap.audit_id == target_audit.id else source_audit.document_filename
                ),
                "gap_code": gap.gap_code,
                "topic": gap.title,
                "description": gap.description,
                "severity": gap.priority,
            }
            if "approv" in f"{gap.title} {gap.description}".lower() or "sign" in f"{gap.title} {gap.description}".lower():
                missing_approvals.append(gap_rec)
            else:
                evidence_gaps.append(gap_rec)

        changed_obligations: list[dict[str, Any]] = []
        for ob in obligations:
            changed_obligations.append(
                {
                    "document": ob.document_filename,
                    "source_clause": ob.source_clause,
                    "responsible_party": ob.responsible_party,
                    "deadline_or_trigger": ob.deadline_or_trigger,
                    "description": ob.description[:220],
                    "status": ob.status,
                    "page_number": ob.page_number,
                }
            )
        for cl in clauses:
            changed_obligations.append(
                {
                    "document": cl.document_filename,
                    "source_clause": cl.clause_type,
                    "responsible_party": ", ".join(cl.parties or []) or "Not specified",
                    "deadline_or_trigger": cl.expiration_date or cl.effective_date or "Not specified",
                    "description": f"{cl.title}: {cl.excerpt[:180]}",
                    "status": "Extracted clause — confirm against changes",
                    "page_number": cl.page_number,
                }
            )

        policy_signals: list[dict[str, Any]] = []
        for cc in claim_changes:
            combined = f"{cc.get('previous_claim') or ''} {cc.get('new_claim') or ''}".lower()
            matched_kw = [kw for kw in _POLICY_KEYWORDS if kw in combined]
            if matched_kw:
                policy_signals.append(
                    {
                        "change_type": cc.get("change_type"),
                        "category": cc.get("category"),
                        "keywords": matched_kw,
                        "summary": (cc.get("new_claim") or cc.get("previous_claim") or "")[:200],
                        "page_before": cc.get("page_before"),
                        "page_after": cc.get("page_after"),
                    }
                )

        # Evidence re-verification requirements
        reverify_items: list[dict[str, Any]] = []
        for cc in claim_changes:
            reverify_items.append(
                {
                    "subject": cc.get("new_claim") or cc.get("previous_claim") or "Claim modification",
                    "change_type": cc.get("change_type"),
                    "category": cc.get("category"),
                    "page_reference": cc.get("page_after") or cc.get("page_before"),
                    "reason": cc.get("impact_note") or "Version change invalidates prior single-version sign-off.",
                    "verification_status": "Pending human re-verification",
                }
            )

        tgt_ev_rows = (
            db.query(Evidence)
            .filter(Evidence.audit_id == target_audit.id)
            .order_by(Evidence.evidence_code)
            .all()
        )
        for ev in tgt_ev_rows:
            if (ev.relationship_type or "").lower() in ("contradicting", "neutral") or (ev.nli_label or "").lower() == "contradiction":
                reverify_items.append(
                    {
                        "subject": f"{ev.evidence_code}: {ev.evidence_text[:140]}",
                        "change_type": ev.relationship_type or "Evidence Flag",
                        "category": "Evidence Verification",
                        "page_reference": ev.page_number,
                        "reason": ev.rationale or f"Evidence link marked {ev.relationship_type} ({ev.verification_status}).",
                        "verification_status": "Pending human re-verification",
                    }
                )

        total_text_changes = len(added_blocks) + len(removed_blocks) + len(modified_blocks)
        concise_summary = (
            f"Detected {total_text_changes} text block change(s) "
            f"({len(added_blocks)} added, {len(removed_blocks)} removed, {len(modified_blocks)} modified) "
            f"and {len(claim_changes)} claim-level change(s) between "
            f"{source_audit.document_filename} and {target_audit.document_filename}. "
            f"Evidence records moved from {src_ev_count} to {tgt_ev_count}."
        )

        return {
            "comparison_summary": concise_summary,
            "financial_impact": {
                "has_changes": bool(
                    quantity_changes
                    or unit_price_changes
                    or total_value_changes
                    or currency_differences
                    or arithmetic_inconsistencies
                ),
                "quantity_changes": quantity_changes,
                "unit_price_changes": unit_price_changes,
                "total_value_changes": total_value_changes,
                "currency_differences": currency_differences,
                "arithmetic_inconsistencies": arithmetic_inconsistencies,
                "potential_financial_exposure": potential_exposures,
            },
            "compliance_impact": {
                "has_impacts": bool(missing_approvals or changed_obligations or evidence_gaps or policy_signals),
                "missing_approvals": missing_approvals,
                "changed_contractual_obligations": changed_obligations[:12],
                "evidence_gaps": evidence_gaps,
                "policy_change_signals": policy_signals,
            },
            "evidence_reverification_requirements": reverify_items,
        }

    def compare_audits(
        self,
        db: Session,
        source_audit: Audit,
        target_audit: Audit,
        document_group_id: Optional[str] = None,
    ) -> DocumentComparison:
        src_chunks = (
            db.query(DocumentChunk)
            .filter(DocumentChunk.audit_id == source_audit.id)
            .order_by(DocumentChunk.chunk_index)
            .all()
        )
        tgt_chunks = (
            db.query(DocumentChunk)
            .filter(DocumentChunk.audit_id == target_audit.id)
            .order_by(DocumentChunk.chunk_index)
            .all()
        )

        src_lines = [ch.text for ch in src_chunks]
        tgt_lines = [ch.text for ch in tgt_chunks]

        matcher = difflib.SequenceMatcher(None, src_lines, tgt_lines)
        added_blocks: list[str] = []
        removed_blocks: list[str] = []
        modified_blocks: list[dict[str, str]] = []
        unchanged_count = 0

        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                unchanged_count += i2 - i1
            elif tag == "insert":
                added_blocks.extend(tgt_lines[j1:j2])
            elif tag == "delete":
                removed_blocks.extend(src_lines[i1:i2])
            elif tag == "replace":
                for s_blk, t_blk in zip(src_lines[i1:i2], tgt_lines[j1:j2]):
                    modified_blocks.append({"before": s_blk, "after": t_blk})
                if (i2 - i1) > (j2 - j1):
                    removed_blocks.extend(src_lines[i1 + (j2 - j1) : i2])
                elif (j2 - j1) > (i2 - i1):
                    added_blocks.extend(tgt_lines[j1 + (i2 - i1) : j2])

        src_claims = db.query(Claim).filter(Claim.audit_id == source_audit.id).all()
        tgt_claims = db.query(Claim).filter(Claim.audit_id == target_audit.id).all()

        src_claim_texts = {c.text.strip(): c for c in src_claims}
        tgt_claim_texts = {c.text.strip(): c for c in tgt_claims}

        claim_changes: list[dict[str, Any]] = []
        numerical_changes: list[dict[str, Any]] = []

        for txt, c in tgt_claim_texts.items():
            if txt not in src_claim_texts:
                best_match = difflib.get_close_matches(txt, list(src_claim_texts.keys()), n=1, cutoff=0.62)
                if best_match:
                    prev_c = src_claim_texts[best_match[0]]
                    claim_changes.append(
                        {
                            "change_type": "Modified",
                            "previous_claim": prev_c.text,
                            "new_claim": c.text,
                            "category": c.category,
                            "page_before": prev_c.page_number,
                            "page_after": c.page_number,
                            "impact_note": "Previous evidence and status require re-verification; not auto-resolved.",
                        }
                    )
                    if prev_c.numerical_values != c.numerical_values:
                        numerical_changes.append(
                            {
                                "category": c.category,
                                "before": [n.get("raw") for n in (prev_c.numerical_values or [])],
                                "after": [n.get("raw") for n in (c.numerical_values or [])],
                                "context": c.text[:160],
                            }
                        )
                else:
                    claim_changes.append(
                        {
                            "change_type": "Added",
                            "previous_claim": None,
                            "new_claim": c.text,
                            "category": c.category,
                            "page_before": None,
                            "page_after": c.page_number,
                            "impact_note": "New claim introduced in target version; requires evidence review.",
                        }
                    )
                    if c.numerical_values:
                        numerical_changes.append(
                            {
                                "category": c.category,
                                "before": [],
                                "after": [n.get("raw") for n in (c.numerical_values or [])],
                                "context": c.text[:160],
                            }
                        )

        for txt, c in src_claim_texts.items():
            if txt not in tgt_claim_texts:
                best_match = difflib.get_close_matches(txt, list(tgt_claim_texts.keys()), n=1, cutoff=0.62)
                if not best_match:
                    claim_changes.append(
                        {
                            "change_type": "Removed",
                            "previous_claim": c.text,
                            "new_claim": None,
                            "category": c.category,
                            "page_before": c.page_number,
                            "page_after": None,
                            "impact_note": "Claim removed from target version; confirm whether intentional.",
                        }
                    )
                    if c.numerical_values:
                        numerical_changes.append(
                            {
                                "category": c.category,
                                "before": [n.get("raw") for n in (c.numerical_values or [])],
                                "after": [],
                                "context": c.text[:160],
                            }
                        )

        src_ev_count = db.query(Evidence).filter(Evidence.audit_id == source_audit.id).count()
        tgt_ev_count = db.query(Evidence).filter(Evidence.audit_id == target_audit.id).count()

        domain_impact = self.build_domain_impact_analysis(
            db,
            source_audit,
            target_audit,
            added_blocks=added_blocks,
            removed_blocks=removed_blocks,
            modified_blocks=modified_blocks,
            claim_changes=claim_changes,
            numerical_changes=numerical_changes,
            src_claims=src_claims,
            tgt_claims=tgt_claims,
            src_ev_count=src_ev_count,
            tgt_ev_count=tgt_ev_count,
        )

        comp = DocumentComparison(
            id=f"CMP-{uuid.uuid4().hex[:8].upper()}",
            document_group_id=document_group_id,
            source_audit_id=source_audit.id,
            target_audit_id=target_audit.id,
            source_filename=source_audit.document_filename,
            target_filename=target_audit.document_filename,
            text_diff_summary={
                "added_count": len(added_blocks),
                "removed_count": len(removed_blocks),
                "modified_count": len(modified_blocks),
                "unchanged_count": unchanged_count,
                "added_blocks": added_blocks[:25],
                "removed_blocks": removed_blocks[:25],
                "modified_blocks": modified_blocks[:25],
            },
            numerical_changes=numerical_changes,
            claim_changes=claim_changes,
            evidence_changes={
                "source_evidence_count": src_ev_count,
                "target_evidence_count": tgt_ev_count,
                "delta": tgt_ev_count - src_ev_count,
            },
            impact_summary={
                "source_assessment": source_audit.assessment,
                "target_assessment": target_audit.assessment,
                "requires_reviewer_confirmation": len(claim_changes) > 0 or len(numerical_changes) > 0,
                "note": "Changed claims and figures are never automatically marked resolved; reviewer confirmation is required.",
                **domain_impact,
            },
        )
        db.add(comp)
        db.commit()
        db.refresh(comp)

        decision_trace_service.record_event(
            db,
            audit_id=target_audit.id,
            event_type="version_comparison_completed",
            actor="user",
            message=f"Compared {source_audit.document_filename} -> {target_audit.document_filename} ({len(claim_changes)} claim changes)",
            details={"comparison_id": comp.id},
        )
        return comp


version_comparison_service = VersionComparisonService()
