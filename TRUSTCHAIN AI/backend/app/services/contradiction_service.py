import re
from dataclasses import dataclass, field
from typing import Any
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from app.core.llm_provider import llm_provider
from app.services.claim_extraction_service import ExtractedClaimData


@dataclass
class ContradictionIssueData:
    issue_code: str
    issue_type: str
    title: str
    description: str
    explanation: str
    related_claims: list[str] = field(default_factory=list)
    page_references: list[int] = field(default_factory=list)
    conflicting_values: list[dict[str, Any]] = field(default_factory=list)
    priority: str = "high"
    review_status: str = "Needs Review"
    what_to_review: str = ""


class ContradictionService:
    """
    Detects potential internal contradictions across claims:
    - Conflicting numerical/financial figures for the same subject/metric
    - Conflicting dates or timelines
    - Conflicting polarity/statements
    Never auto-decides which figure is correct; flags both for human review.
    """

    STOP_WORDS = {
        "the", "a", "an", "is", "are", "was", "were", "will", "be", "been", "to", "of",
        "in", "for", "on", "with", "at", "by", "from", "as", "and", "or", "that", "this",
        "page", "report", "total", "estimated", "projected", "approximately", "about",
    }

    async def detect_contradictions(self, claims: list[ExtractedClaimData]) -> list[ContradictionIssueData]:
        if len(claims) < 2:
            return []

        issues: list[ContradictionIssueData] = []
        seen_pairs: set[tuple[str, str]] = set()
        issue_counter = 1

        # Compute pairwise TF-IDF similarity among claims
        texts = [c.text for c in claims]
        vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2))
        try:
            matrix = vectorizer.fit_transform(texts)
            sim_matrix = cosine_similarity(matrix)
        except ValueError:
            return []

        for i in range(len(claims)):
            for j in range(i + 1, len(claims)):
                c1, c2 = claims[i], claims[j]
                pair_key = (c1.claim_code, c2.claim_code)
                if pair_key in seen_pairs:
                    continue

                sim = float(sim_matrix[i, j])
                shared_tokens = self._shared_subject_tokens(c1.text, c2.text)

                # 1. Numerical / financial conflict check
                if c1.numerical_values and c2.numerical_values and (sim >= 0.25 or len(shared_tokens) >= 2):
                    conflict = self._find_numerical_conflict(c1, c2)
                    if conflict:
                        seen_pairs.add(pair_key)
                        pages = sorted({p for p in (c1.page_number, c2.page_number) if p is not None})
                        issues.append(
                            ContradictionIssueData(
                                issue_code=f"ISS-{issue_counter:03d}",
                                issue_type="Conflicting Numerical Value",
                                title=f"Inconsistent figure for {', '.join(shared_tokens[:3]) or c1.category.lower()}",
                                description=(
                                    f"Page {c1.page_number or '?'} states '{conflict['val1_raw']}' while "
                                    f"Page {c2.page_number or '?'} states '{conflict['val2_raw']}' on a related subject."
                                ),
                                explanation=(
                                    f"Two claims with overlapping subject terms ({', '.join(shared_tokens[:4])}) "
                                    f"report different numerical values. TrustChain AI does not automatically determine "
                                    f"which figure is authoritative."
                                ),
                                related_claims=[c1.claim_code, c2.claim_code],
                                page_references=pages,
                                conflicting_values=[
                                    {
                                        "claim_code": c1.claim_code,
                                        "page": c1.page_number,
                                        "value": conflict["val1_raw"],
                                        "excerpt": c1.text,
                                    },
                                    {
                                        "claim_code": c2.claim_code,
                                        "page": c2.page_number,
                                        "value": conflict["val2_raw"],
                                        "excerpt": c2.text,
                                    },
                                ],
                                priority="high",
                                review_status="Needs Review",
                                what_to_review=(
                                    f"Verify the source calculation or primary ledger for pages "
                                    f"{', '.join(str(p) for p in pages) or 'cited'} to confirm which figure is current."
                                ),
                            )
                        )
                        issue_counter += 1
                        continue

                # 2. Date conflict check
                if c1.dates and c2.dates and (sim >= 0.30 or len(shared_tokens) >= 2):
                    if set(c1.dates) != set(c2.dates):
                        seen_pairs.add(pair_key)
                        pages = sorted({p for p in (c1.page_number, c2.page_number) if p is not None})
                        issues.append(
                            ContradictionIssueData(
                                issue_code=f"ISS-{issue_counter:03d}",
                                issue_type="Conflicting Date / Timeline",
                                title=f"Timeline discrepancy across pages {', '.join(str(p) for p in pages)}",
                                description=(
                                    f"Claim {c1.claim_code} references {', '.join(c1.dates)} whereas "
                                    f"{c2.claim_code} references {', '.join(c2.dates)}."
                                ),
                                explanation="Related statements reference different dates or reporting periods.",
                                related_claims=[c1.claim_code, c2.claim_code],
                                page_references=pages,
                                conflicting_values=[
                                    {"claim_code": c1.claim_code, "page": c1.page_number, "value": ", ".join(c1.dates), "excerpt": c1.text},
                                    {"claim_code": c2.claim_code, "page": c2.page_number, "value": ", ".join(c2.dates), "excerpt": c2.text},
                                ],
                                priority="medium",
                                review_status="Needs Review",
                                what_to_review="Confirm whether the two statements refer to different milestones or an outdated schedule.",
                            )
                        )
                        issue_counter += 1

        # Optional LLM pass to catch subtle semantic contradictions if AI is available
        if llm_provider.is_ai_available and len(claims) >= 2:
            ai_issues = await self._llm_contradiction_pass(claims, issue_counter, seen_pairs)
            issues.extend(ai_issues)

        return issues

    async def _llm_contradiction_pass(
        self,
        claims: list[ExtractedClaimData],
        start_idx: int,
        seen_pairs: set[tuple[str, str]],
    ) -> list[ContradictionIssueData]:
        claim_lines = "\n".join(
            f"[{c.claim_code} | Page {c.page_number} | {c.category}] {c.text}"
            for c in claims[:30]
        )
        system_prompt = (
            "You are TrustChain AI's Contradiction Detector. "
            "Identify any clear internal contradictions, conflicting assumptions, or incompatible statements "
            "between the listed claims. Never invent contradictions. Do not decide which claim is true. "
            "Return JSON: {contradictions: [{title, issue_type, description, explanation, related_claims: [code1, code2], priority, what_to_review}]}."
        )
        res = await llm_provider.generate_json(system_prompt, claim_lines)
        if not res or not isinstance(res.get("contradictions"), list):
            return []

        claim_map = {c.claim_code: c for c in claims}
        added: list[ContradictionIssueData] = []
        counter = start_idx

        for item in res["contradictions"]:
            codes = [c for c in (item.get("related_claims") or []) if c in claim_map]
            if len(codes) < 2:
                continue
            pair = (min(codes[0], codes[1]), max(codes[0], codes[1]))
            if pair in seen_pairs or (codes[0], codes[1]) in seen_pairs or (codes[1], codes[0]) in seen_pairs:
                continue
            seen_pairs.add(pair)
            c1, c2 = claim_map[codes[0]], claim_map[codes[1]]
            pages = sorted({p for p in (c1.page_number, c2.page_number) if p is not None})
            added.append(
                ContradictionIssueData(
                    issue_code=f"ISS-{counter:03d}",
                    issue_type=str(item.get("issue_type") or "Statement Inconsistency"),
                    title=str(item.get("title") or "Potential internal inconsistency"),
                    description=str(item.get("description") or ""),
                    explanation=str(item.get("explanation") or ""),
                    related_claims=codes,
                    page_references=pages,
                    conflicting_values=[
                        {"claim_code": c1.claim_code, "page": c1.page_number, "value": "Statement A", "excerpt": c1.text},
                        {"claim_code": c2.claim_code, "page": c2.page_number, "value": "Statement B", "excerpt": c2.text},
                    ],
                    priority=str(item.get("priority") or "medium").lower(),
                    review_status="Needs Review",
                    what_to_review=str(item.get("what_to_review") or "Review both statements with the report author."),
                )
            )
            counter += 1

        return added

    def _shared_subject_tokens(self, t1: str, t2: str) -> list[str]:
        w1 = {w for w in re.findall(r"[a-z]{3,}", t1.lower()) if w not in self.STOP_WORDS}
        w2 = {w for w in re.findall(r"[a-z]{3,}", t2.lower()) if w not in self.STOP_WORDS}
        return sorted(w1.intersection(w2))

    @staticmethod
    def _find_numerical_conflict(c1: ExtractedClaimData, c2: ExtractedClaimData) -> dict[str, str] | None:
        for n1 in c1.numerical_values:
            for n2 in c2.numerical_values:
                v1, v2 = n1.get("value"), n2.get("value")
                if v1 is None or v2 is None:
                    continue
                u1 = (n1.get("unit") or "").lower().rstrip("s")
                u2 = (n2.get("unit") or "").lower().rstrip("s")
                cur1 = (n1.get("currency") or "").lower()
                cur2 = (n2.get("currency") or "").lower()
                # Compare if units/currencies match or both are unitless
                if u1 == u2 and cur1 == cur2 and abs(v1 - v2) > 1e-6:
                    return {"val1_raw": n1["raw"], "val2_raw": n2["raw"]}
        return None


contradiction_service = ContradictionService()
