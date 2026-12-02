import re
from dataclasses import dataclass, field
from typing import Any, Optional
from app.core.llm_provider import llm_provider
from app.services.document_service import StructuredDocument


CLAIM_CATEGORIES = [
    "Financial",
    "Technical",
    "Performance",
    "Operational",
    "Compliance",
    "Quantitative",
    "General factual",
]


@dataclass
class ExtractedClaimData:
    claim_code: str
    text: str
    category: str
    page_number: Optional[int]
    original_context: str
    numerical_values: list[dict[str, Any]] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    priority: str = "medium"
    extraction_metadata: dict[str, Any] = field(default_factory=dict)


class ClaimExtractionService:
    """
    Extracts auditable claims from a StructuredDocument using an LLM provider
    when configured, with a deterministic NLP/heuristic fallback.
    """

    NUM_PATTERN = re.compile(
        r"(?P<currency>₹|Rs\.?|INR|\$|USD|€|EUR|£|GBP)?\s*"
        r"(?P<value>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
        r"(?P<unit>%|percent|pct|lakh|lakhs|crore|crores|million|billion|thousand|k|m|bn|ms|s|sec|seconds|minutes|hours|days|months|years|users|requests|rps|gb|tb|mb|mw|kw|tons|kg)?",
        re.IGNORECASE,
    )
    DATE_PATTERN = re.compile(
        r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}|(?:Q[1-4]\s+\d{4})|(?:FY\s*\d{2,4}(?:-\d{2,4})?)|(?:20\d{2}|19\d{2}))\b",
        re.IGNORECASE,
    )

    CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
        "Financial": ("revenue", "cost", "budget", "savings", "profit", "margin", "roi", "expense", "investment", "inr", "usd", "lakh", "crore", "₹", "$", "€", "£", "capex", "opex", "funding", "valuation"),
        "Performance": ("latency", "throughput", "uptime", "availability", "speed", "accuracy", "efficiency", "response time", "benchmark", "sla", "faster", "reduction", "growth", "improvement"),
        "Technical": ("architecture", "api", "database", "encryption", "algorithm", "model", "server", "cloud", "kubernetes", "pipeline", "security", "protocol", "system", "infrastructure"),
        "Compliance": ("gdpr", "hipaa", "soc 2", "iso", "audit", "regulation", "regulatory", "compliance", "policy", "legal", "statute", "governance", "certification", "privacy"),
        "Operational": ("headcount", "team", "staff", "workflow", "process", "deployment", "onboarding", "vendor", "supply", "capacity", "operations", "schedule", "timeline"),
        "Quantitative": ("%", "percent", "total", "average", "median", "count", "rate", "ratio", "volume", "metric"),
    }

    async def extract_claims(self, document: StructuredDocument) -> tuple[list[ExtractedClaimData], str]:
        """
        Returns (claims, analysis_mode) where analysis_mode is 'ai' or 'heuristic_fallback'.
        """
        if llm_provider.is_ai_available:
            ai_claims = await self._extract_with_llm(document)
            if ai_claims:
                return ai_claims, "ai"

        return self._extract_heuristic(document), "heuristic_fallback"

    async def _extract_with_llm(self, document: StructuredDocument) -> Optional[list[ExtractedClaimData]]:
        # Process pages in batches to stay within context limits and preserve page numbers
        all_claims: list[ExtractedClaimData] = []
        batch_pages = [document.pages[i : i + 4] for i in range(0, len(document.pages), 4)]
        claim_counter = 1

        system_prompt = (
            "You are TrustChain AI's Claim Extraction engine. "
            "Extract concrete, auditable claims from the provided report pages. "
            "Focus on financial figures, quantitative metrics, performance assertions, technical specs, "
            "operational commitments, compliance statements, and key factual assumptions. "
            "Return JSON with key 'claims': list of objects with fields: "
            "text (string), category (one of: Financial, Technical, Performance, Operational, Compliance, Quantitative, General factual), "
            "page_number (int), original_context (string, short excerpt), "
            "numerical_values (list of {raw, value, unit, currency}), "
            "entities (list of strings), dates (list of strings), priority (high|medium|low)."
        )

        for batch in batch_pages[:5]:
            excerpt = "\n\n".join(f"--- Page {p.page_number} ---\n{p.text[:3000]}" for p in batch if p.text)
            if not excerpt.strip():
                continue
            user_prompt = f"Document: {document.file_name}\n\n{excerpt}"
            res = await llm_provider.generate_json(system_prompt, user_prompt)
            if not res or not isinstance(res.get("claims"), list):
                return None

            for item in res["claims"]:
                text = str(item.get("text", "")).strip()
                if not text or len(text) < 12:
                    continue
                cat = item.get("category", "General factual")
                if cat not in CLAIM_CATEGORIES:
                    cat = self._classify_category(text)
                prio = str(item.get("priority", "medium")).lower()
                if prio not in ("high", "medium", "low"):
                    prio = "medium"
                all_claims.append(
                    ExtractedClaimData(
                        claim_code=f"CLM-{claim_counter:03d}",
                        text=text,
                        category=cat,
                        page_number=item.get("page_number"),
                        original_context=str(item.get("original_context") or text)[:600],
                        numerical_values=item.get("numerical_values") or self._extract_numbers(text),
                        entities=item.get("entities") or [],
                        dates=item.get("dates") or self._extract_dates(text),
                        priority=prio,
                        extraction_metadata={"method": "llm", "document": document.file_name},
                    )
                )
                claim_counter += 1

        return all_claims if all_claims else None

    def _extract_heuristic(self, document: StructuredDocument) -> list[ExtractedClaimData]:
        claims: list[ExtractedClaimData] = []
        seen_normalized: set[str] = set()
        claim_counter = 1

        for page in document.pages:
            if not page.text:
                continue
            sentences = self._split_candidate_sentences(page.text)
            for idx, sent in enumerate(sentences):
                if not self._is_auditable_sentence(sent):
                    continue
                norm = re.sub(r"\s+", " ", sent.lower()).strip()
                if norm in seen_normalized:
                    continue
                seen_normalized.add(norm)

                nums = self._extract_numbers(sent)
                dates = self._extract_dates(sent)
                category = self._classify_category(sent)
                entities = self._extract_entities(sent)
                priority = self._determine_priority(sent, category, nums)

                context_parts = sentences[max(0, idx - 1) : min(len(sentences), idx + 2)]
                context = " ".join(context_parts)

                claims.append(
                    ExtractedClaimData(
                        claim_code=f"CLM-{claim_counter:03d}",
                        text=sent,
                        category=category,
                        page_number=page.page_number,
                        original_context=context[:600],
                        numerical_values=nums,
                        entities=entities,
                        dates=dates,
                        priority=priority,
                        extraction_metadata={
                            "method": "heuristic_fallback",
                            "document": document.file_name,
                        },
                    )
                )
                claim_counter += 1
                if len(claims) >= 40:
                    return claims

        return claims

    @staticmethod
    def _split_candidate_sentences(text: str) -> list[str]:
        raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        sentences: list[str] = []
        for line in raw_lines:
            # Remove bullet prefixes
            clean_line = re.sub(r"^[\-\*•\d+\.\)]\s+", "", line).strip()
            parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9₹$€£])", clean_line)
            for p in parts:
                p = p.strip()
                if 18 <= len(p) <= 500:
                    sentences.append(p)
        return sentences

    def _is_auditable_sentence(self, sent: str) -> bool:
        low = sent.lower()
        # Skip pure headings or table of contents lines
        if sent.endswith(":") and len(sent) < 70:
            return False
        if "..." in sent or "table of contents" in low:
            return False

        has_number = bool(re.search(r"\d", sent))
        has_assertive_verb = any(
            v in low
            for v in (
                " is ", " are ", " was ", " were ", " will ", " achieved ", " reduced ",
                " increased ", " saved ", " costs ", " cost ", " revenue ", " savings ",
                " equals ", " = ", " reached ", " generated ", " ensures ", " complies ",
                " supports ", " requires ", " assumes ", " projected ", " estimated ",
                " delivered ", " maintains ", " exceeds ", " target ", " total ",
            )
        )
        has_domain_term = any(
            kw in low
            for kws in self.CATEGORY_KEYWORDS.values()
            for kw in kws
        )
        return (has_number and (has_assertive_verb or has_domain_term or "=" in sent)) or (
            has_assertive_verb and has_domain_term
        )

    def _classify_category(self, text: str) -> str:
        low = text.lower()
        scores: dict[str, int] = {}
        for cat, kws in self.CATEGORY_KEYWORDS.items():
            score = sum(1 for kw in kws if kw in low)
            if score > 0:
                scores[cat] = score
        if scores:
            return max(scores, key=lambda k: scores[k])
        if re.search(r"\d", text):
            return "Quantitative"
        return "General factual"

    def _extract_numbers(self, text: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for m in self.NUM_PATTERN.finditer(text):
            raw_val = m.group("value")
            currency = (m.group("currency") or "").strip()
            unit = (m.group("unit") or "").strip()
            raw = m.group(0).strip()
            if not raw_val:
                continue
            # Ignore standalone 4-digit years unless paired with currency/unit
            if not currency and not unit and re.fullmatch(r"(19|20)\d{2}", raw_val):
                continue
            try:
                numeric = float(raw_val.replace(",", ""))
            except ValueError:
                continue
            results.append(
                {
                    "raw": raw,
                    "value": numeric,
                    "currency": currency or None,
                    "unit": unit or None,
                }
            )
        return results

    def _extract_dates(self, text: str) -> list[str]:
        return list(dict.fromkeys(m.group(0) for m in self.DATE_PATTERN.finditer(text)))

    @staticmethod
    def _extract_entities(text: str) -> list[str]:
        # Extract capitalized multi-word phrases or acronyms (simple heuristic)
        matches = re.findall(r"\b(?:[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})*|[A-Z]{2,6})\b", text)
        stop = {"The", "This", "That", "These", "Page", "Table", "Figure", "Annual", "Total", "However", "Additionally"}
        entities = [m for m in matches if m not in stop]
        return list(dict.fromkeys(entities))[:6]

    @staticmethod
    def _determine_priority(text: str, category: str, nums: list[dict[str, Any]]) -> str:
        low = text.lower()
        if category in ("Financial", "Compliance") and (nums or "audit" in low or "risk" in low):
            return "high"
        if len(nums) >= 1 or any(w in low for w in ("critical", "significant", "primary", "assumed", "projected")):
            return "high" if category in ("Financial", "Performance") else "medium"
        return "low"


claim_extraction_service = ClaimExtractionService()
