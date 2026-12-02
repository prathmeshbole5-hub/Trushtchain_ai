from typing import Any
from app.services.claim_extraction_service import ExtractedClaimData
from app.services.evidence_service import EvidenceMatchData
from app.services.contradiction_service import ContradictionIssueData
from app.services.missing_information_service import MissingInfoData


class AuditAssessmentService:
    """
    Computes evidence-relative claim statuses, an overall audit assessment,
    transparent summary metrics, and actionable review recommendations.
    Never generates arbitrary AI trust percentages.
    """

    def evaluate(
        self,
        claims: list[ExtractedClaimData],
        evidence_matches: list[EvidenceMatchData],
        issues: list[ContradictionIssueData],
        missing_items: list[MissingInfoData],
        analysis_mode: str,
    ) -> dict[str, Any]:
        evidence_by_claim: dict[str, list[EvidenceMatchData]] = {}
        for ev in evidence_matches:
            evidence_by_claim.setdefault(ev.claim_code, []).append(ev)

        contradicted_claim_codes: set[str] = set()
        for iss in issues:
            for code in iss.related_claims:
                contradicted_claim_codes.add(code)

        claim_outcomes: dict[str, tuple[str, str]] = {}
        counts = {
            "Supported by available evidence": 0,
            "Partially supported": 0,
            "Contradicted by available evidence": 0,
            "Unverified": 0,
            "Needs review": 0,
        }

        for claim in claims:
            evs = evidence_by_claim.get(claim.claim_code, [])
            has_supporting = any(e.relationship_type == "Supporting" for e in evs)
            has_contradicting = any(e.relationship_type == "Contradicting" for e in evs)
            in_issue = claim.claim_code in contradicted_claim_codes

            if in_issue or has_contradicting:
                status = "Contradicted by available evidence"
                explanation = (
                    "Conflicting figures, dates, or statements were detected for this claim elsewhere in the report. "
                    "Human verification against primary records is required."
                )
            elif has_supporting and any(e.relationship_type in ("Neutral", "Insufficient to determine") for e in evs):
                status = "Partially supported"
                explanation = (
                    "At least one matching excerpt aligns with this claim, though additional passages remain neutral "
                    "or lack full quantitative corroboration."
                )
            elif has_supporting:
                status = "Supported by available evidence"
                explanation = "Internal report excerpts align with this claim's assertions and figures."
            elif evs:
                status = "Needs review"
                explanation = "Topically related excerpts were located, but none conclusively confirm or refute this claim."
            else:
                status = "Unverified"
                explanation = "No corroborating evidence chunk was located within the analyzed document."

            counts[status] += 1
            claim_outcomes[claim.claim_code] = (status, explanation)

        total_claims = len(claims)
        supported_count = counts["Supported by available evidence"]
        partial_count = counts["Partially supported"]
        contradicted_count = counts["Contradicted by available evidence"]
        unverified_count = counts["Unverified"] + counts["Needs review"]

        # Evidence coverage: percentage of claims that have at least one matched evidence item
        claims_with_evidence = sum(1 for c in claims if evidence_by_claim.get(c.claim_code))
        evidence_coverage_pct = round((claims_with_evidence / total_claims) * 100, 1) if total_claims else 0.0

        # Overall assessment (evidence-relative, never a truth probability)
        high_priority_gaps = sum(1 for m in missing_items if m.priority == "high")
        if len(issues) >= 1 or contradicted_count >= 1 or high_priority_gaps >= 3:
            if len(issues) >= 2 or contradicted_count >= 2:
                overall_assessment = "Significant concerns"
            else:
                overall_assessment = "Review required"
        elif total_claims == 0 or unverified_count > supported_count + partial_count:
            overall_assessment = "Review required"
        else:
            overall_assessment = "Evidence-supported"

        recommendations = self._build_recommendations(
            issues=issues,
            missing_items=missing_items,
            unverified_count=unverified_count,
            total_claims=total_claims,
        )

        summary = {
            "total_claims": total_claims,
            "supported_claims": supported_count,
            "partially_supported_claims": partial_count,
            "contradicted_claims": contradicted_count,
            "unverified_claims": counts["Unverified"],
            "needs_review_claims": counts["Needs review"],
            "contradictions_detected": len(issues),
            "missing_information_count": len(missing_items),
            "evidence_matches_count": len(evidence_matches),
            "evidence_coverage_pct": evidence_coverage_pct,
            "analysis_mode": analysis_mode,
            "methodology_note": (
                "Statuses reflect internal evidence alignment within the uploaded document only. "
                "They do not represent external truth verification."
            ),
        }

        return {
            "claim_outcomes": claim_outcomes,
            "overall_assessment": overall_assessment,
            "summary": summary,
            "recommendations": recommendations,
        }

    @staticmethod
    def _build_recommendations(
        issues: list[ContradictionIssueData],
        missing_items: list[MissingInfoData],
        unverified_count: int,
        total_claims: int,
    ) -> list[dict[str, Any]]:
        recs: list[dict[str, Any]] = []
        for iss in issues[:5]:
            pages = ", ".join(f"p.{p}" for p in iss.page_references) if iss.page_references else "cited sections"
            recs.append(
                {
                    "priority": iss.priority,
                    "category": "Resolve Contradiction",
                    "title": f"Reconcile {iss.issue_code}: {iss.title}",
                    "action": iss.what_to_review or f"Review conflicting statements across {pages}.",
                    "page_references": iss.page_references,
                }
            )

        for gap in missing_items:
            if gap.priority in ("high", "medium"):
                recs.append(
                    {
                        "priority": gap.priority,
                        "category": "Request Supporting Documentation",
                        "title": f"Provide {gap.title}",
                        "action": f"{gap.description} {gap.why_it_matters}",
                        "page_references": [],
                    }
                )

        if total_claims > 0 and unverified_count > 0:
            recs.append(
                {
                    "priority": "medium",
                    "category": "Verify Uncorroborated Claims",
                    "title": f"Substantiate {unverified_count} unverified or review-flagged claim(s)",
                    "action": "Attach primary data sources, invoices, or benchmark logs for claims lacking internal corroboration.",
                    "page_references": [],
                }
            )

        if not recs:
            recs.append(
                {
                    "priority": "low",
                    "category": "Final Sign-Off",
                    "title": "Proceed with standard human review",
                    "action": "No internal contradictions were flagged; perform routine spot-checks against external source records.",
                    "page_references": [],
                }
            )
        return recs


audit_assessment_service = AuditAssessmentService()
