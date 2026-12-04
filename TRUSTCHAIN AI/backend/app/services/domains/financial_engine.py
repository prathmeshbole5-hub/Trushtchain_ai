from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
import uuid
from typing import Any, Optional
from sqlalchemy.orm import Session
from app.models.audit import Audit, DocumentChunk
from app.models.domain import FinancialFinding
from app.services.domains.domain_base import DomainAnalysisOutput, DomainEngineBase


PRECONDITION_WARNING = "Base document analysis must complete before Financial Intelligence can run."

CURRENCY_ALIASES: dict[str, str] = {
    "₹": "INR",
    "rs": "INR",
    "rs.": "INR",
    "inr": "INR",
    "$": "USD",
    "usd": "USD",
    "€": "EUR",
    "eur": "EUR",
    "£": "GBP",
    "gbp": "GBP",
}

MULTIPLIERS: dict[str, Decimal] = {
    "thousand": Decimal("1000"),
    "k": Decimal("1000"),
    "lakh": Decimal("100000"),
    "lakhs": Decimal("100000"),
    "crore": Decimal("10000000"),
    "crores": Decimal("10000000"),
    "million": Decimal("1000000"),
    "m": Decimal("1000000"),
    "billion": Decimal("1000000000"),
    "bn": Decimal("1000000000"),
}

NON_MONETARY_UNITS = {
    "%",
    "percent",
    "pct",
    "day",
    "days",
    "calendar day",
    "calendar days",
    "hour",
    "hours",
    "month",
    "months",
    "year",
    "years",
    "document",
    "documents",
    "active document",
    "active documents",
    "user",
    "users",
    "page",
    "pages",
}

# Supports both Indian (12,50,000) and Western (1,500,000) comma grouping plus optional decimals
_AMOUNT_NUM = r"(?:\d{1,2}(?:,\d{2})+,\d{3}|\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_CURRENCY_RE = r"(?:₹|Rs\.?|INR|\$|USD|€|EUR|£|GBP)"
_UNIT_RE = (
    r"(?:(?:lakhs?|crores?|millions?|billions?|thousands?|k|m|bn|%|percent|pct|"
    r"calendar\s+days|days|hours|months|years|active\s+documents|documents|users|pages)(?![A-Za-z]))"
)
_LABEL_CORES = (
    r"total\s+revenue|total\s+expenses|net\s+profit|gross\s+profit|actual\s+expenditure|"
    r"purchase\s+order\s+total(?:\s+(?:including|incl\.?|excluding|excl\.?)\s+(?:gst|tax))?|"
    r"po\s+total(?:\s+(?:including|incl\.?|excluding|excl\.?)\s+(?:gst|tax))?|"
    r"purchase\s+order\s+(?:value|amount)|po\s+(?:value|amount)|"
    r"proposal\s+(?:total|value|cost)|contract\s+value|"
    r"total\s+professional\s+fees?|"
    r"professional\s+(?:services\s+)?fees?(?:\s+ceiling)?|"
    r"professional\s+services|"
    r"invoice\s+total(?:\s+(?:including|incl\.?|excluding|excl\.?)\s+(?:gst|tax))?|"
    r"grand\s+total|sub[- ]?total|total\s+(?:amount|payable|gst|tax|cost|price)|"
    r"net\s+payable|amount\s+(?:payable|due)|total\s+due|"
    r"annual\s+savings|project\s+cost|unit\s+price|"
    r"revenue|expenses|expenditure|profit|loss|budget(?:ed)?|actual|"
    r"cgst|sgst|igst|gst|vat|tax|rate|discount"
)
_LABEL_CONNECTORS = (
    r"(?:"
    r"\s+(?:ceiling|amount|value|fees?|including\s+gst|incl\.?\s*(?:gst|tax)|"
    r"exclusive\s+of\s+(?:applicable\s+)?(?:gst|tax)|excl\.?\s*(?:gst|tax)|payable|due|total)|"
    r"\s+stated\s+on\s+(?:the\s+)?(?:invoice|po|proposal|purchase\s+order|contract|document)|"
    r"\s*[—–-]\s*(?:EDMS\s+implementation|[A-Za-z][A-Za-z0-9 ,/&]{2,40})"
    r")*"
)


def normalize_currency(raw_currency: Optional[str]) -> Optional[str]:
    if not raw_currency:
        return None
    cleaned = raw_currency.strip().lower()
    if cleaned in CURRENCY_ALIASES:
        return CURRENCY_ALIASES[cleaned]
    cleaned_nodot = cleaned.rstrip(".")
    return CURRENCY_ALIASES.get(cleaned_nodot, cleaned.upper())


def parse_normalized_amount(
    raw_value: str,
    raw_currency: Optional[str] = None,
    raw_unit: Optional[str] = None,
) -> tuple[Decimal, Optional[str], Optional[str]]:
    """
    Parses Indian (e.g. 21,00,000) or Western (e.g. 1,500,000.75) grouped numeric strings
    into an exact Decimal, normalizing currency aliases and monetary scale multipliers.
    """
    cleaned = raw_value.replace(",", "").strip()
    val = Decimal(cleaned)
    cur = normalize_currency(raw_currency)
    unit_clean = re.sub(r"\s+", " ", (raw_unit or "").strip().lower()) or None
    if unit_clean and unit_clean in MULTIPLIERS:
        val = val * MULTIPLIERS[unit_clean]
    return val, cur, unit_clean


def format_decimal_value(val: Decimal, currency: Optional[str] = None) -> str:
    """Formats a Decimal consistently without binary float artifacts."""
    normalized = val.normalize()
    if normalized == normalized.to_integral_value():
        num_str = f"{int(normalized):,}"
    else:
        q = val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if q == q.to_integral_value():
            num_str = f"{int(q):,}"
        else:
            num_str = f"{q:,.2f}".rstrip("0").rstrip(".")
    return f"{currency} {num_str}".strip() if currency else num_str


def _decimal_to_json_number(val: Decimal) -> int | float:
    return int(val) if val == val.to_integral_value() else float(val)


class FinancialIntelligenceEngine(DomainEngineBase):
    """
    Specialized Financial Auditing Engine:
    - Extracts financial line items across prose and flattened DOCX/PDF tables
    - Supports Indian (lakhs/crores) and Western thousands grouping with Decimal precision
    - Validates arithmetic (Subtotal/Base + Tax/GST = Total, CGST+SGST = GST, Qty*Rate, Rev-Exp, Budget variance)
    - Performs cross-document financial & capacity reconciliation within an investigation
    """

    domain_key = "financial"
    engine_name = "FinancialIntelligenceEngine"
    description = "Arithmetic validation, budget variance, cross-doc financial consistency, and anomaly detection."
    supported_document_types = [
        "Financial reports",
        "Budgets",
        "Invoices",
        "Purchase orders",
        "Vendor proposals",
        "Expense statements",
        "Revenue reports",
        "Cash-flow statements",
    ]

    ARITHMETIC_TOLERANCE = Decimal("0.01")

    ITEM_PATTERN = re.compile(
        rf"\b(?P<label>{_LABEL_CORES}){_LABEL_CONNECTORS}"
        rf"\s*(?P<paren>\([^)]{{1,40}}\))?"
        rf"\s*(?P<sep>[:=|]|\t|\b(?:is|was|of|at)\b)?\s*"
        rf"(?P<currency>{_CURRENCY_RE})?\s*"
        rf"(?P<value>{_AMOUNT_NUM})\s*"
        rf"(?P<unit>{_UNIT_RE})?",
        re.IGNORECASE,
    )

    LINE_ITEM_TABLE_PATTERN = re.compile(
        rf"(?:qty|quantity)\s*[:=|]?\s*(?P<qty>{_AMOUNT_NUM})\s*"
        rf"(?:\||,|\s)+\s*(?:unit\s*price|rate)\s*[:=|]?\s*(?P<ucur>{_CURRENCY_RE})?\s*(?P<uprice>{_AMOUNT_NUM})\s*"
        rf"(?:\||,|\s)+\s*(?:line\s*total|total\s*amount|amount|total)\s*[:=|]?\s*(?P<acur>{_CURRENCY_RE})?\s*(?P<amount>{_AMOUNT_NUM})",
        re.IGNORECASE,
    )

    CAPACITY_PATTERN = re.compile(
        rf"\b(?P<label>(?:approved\s+)?migration\s+(?:limit|capacity|scope(?:\s+of)?|of)|migration)"
        rf"(?:\s+stated\s+on\s+(?:the\s+)?(?:invoice|po|proposal|purchase\s+order))?"
        rf"\s*(?:[:=|]|\b(?:is|of)\b)?\s*(?:up\s+to\s+)?"
        rf"(?P<value>{_AMOUNT_NUM})\s*(?P<unit>active\s+documents|documents)\b",
        re.IGNORECASE,
    )

    _DOC_CURRENCY_DECL_RE = re.compile(
        r"(?:\bcurrency\s*(?:\||:|=|\bis\b)\s*(?P<c1>INR|USD|EUR|GBP)\b"
        r"|\bamount\s*\((?P<c2>INR|USD|EUR|GBP)\)"
        r"|\bin\s+(?:Indian\s+Rupees|US\s+Dollars|Euros|British\s+Pounds)\s*\((?P<c3>INR|USD|EUR|GBP)\))",
        re.IGNORECASE,
    )

    async def analyze(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        audits: list[Audit],
    ) -> DomainAnalysisOutput:
        warnings: list[str] = []
        eligible_audits: list[Audit] = []
        chunks_by_audit: dict[str, list[DocumentChunk]] = {}

        for audit in audits:
            chunks = (
                db.query(DocumentChunk)
                .filter(DocumentChunk.audit_id == audit.id)
                .order_by(DocumentChunk.chunk_index.asc())
                .all()
            )
            if audit.processing_status != "completed" or not chunks:
                warnings.append(
                    f"{PRECONDITION_WARNING} ({audit.document_filename}: status={audit.processing_status}, chunks={len(chunks)})."
                )
            else:
                eligible_audits.append(audit)
                chunks_by_audit[audit.id] = chunks

        if not eligible_audits:
            if not warnings:
                warnings.append(PRECONDITION_WARNING)
            return DomainAnalysisOutput(
                engine_name=self.engine_name,
                domain_key=self.domain_key,
                findings_count=0,
                summary={
                    "items_extracted": 0,
                    "extracted_items": [],
                    "findings_count": 0,
                    "arithmetic_checks": [],
                    "cross_document_comparisons": [],
                    "warnings": list(dict.fromkeys(warnings)),
                    "currencies_detected": [],
                    "precondition_failed": True,
                },
                findings=[],
            )

        # Replace only prior findings belonging to this specific investigation & organization
        db.query(FinancialFinding).filter(
            FinancialFinding.investigation_id == investigation_id,
            FinancialFinding.organization_id == organization_id,
        ).delete()

        extracted_items: list[dict[str, Any]] = []
        capacity_items: list[dict[str, Any]] = []
        arithmetic_checks: list[dict[str, Any]] = []
        findings_out: list[dict[str, Any]] = []
        persisted_keys: set[tuple[str, str, str, str]] = set()
        items_by_audit: dict[str, list[dict[str, Any]]] = {}

        for audit in eligible_audits:
            chunks = chunks_by_audit[audit.id]
            doc_items_list = self._extract_document_financial_items(audit, chunks)
            extracted_items.extend(doc_items_list)
            items_by_audit[audit.id] = doc_items_list

            doc_cap = self._extract_document_capacities(audit, chunks)
            capacity_items.extend(doc_cap)

            doc_items_map: dict[str, dict[str, Any]] = {}
            for item in doc_items_list:
                key = item["canonical_key"]
                if key not in doc_items_map:
                    doc_items_map[key] = item

            # Arithmetic Check 1: CGST + SGST = GST (when CGST & SGST both exist)
            self._run_cgst_sgst_check(
                db, organization_id, investigation_id, audit, doc_items_map,
                arithmetic_checks, findings_out, persisted_keys, warnings,
            )

            # Arithmetic Check 2: Base/Subtotal + Tax/GST = Grand/Invoice Total
            self._run_subtotal_tax_total_check(
                db, organization_id, investigation_id, audit, doc_items_map,
                arithmetic_checks, findings_out, persisted_keys, warnings,
            )

            # Arithmetic Check 3: Revenue - Expenses = Profit
            self._run_profit_check(
                db, organization_id, investigation_id, audit, doc_items_map,
                arithmetic_checks, findings_out, persisted_keys, warnings,
            )

            # Arithmetic Check 4: Budget Variance (Actual - Budget)
            self._run_budget_variance_check(
                db, organization_id, investigation_id, audit, doc_items_map,
                arithmetic_checks, findings_out, persisted_keys, warnings,
            )

            # Arithmetic Check 5: Quantity * Unit Price = Line Amount
            self._run_line_item_checks(
                db, organization_id, investigation_id, audit, chunks,
                arithmetic_checks, findings_out, persisted_keys,
            )

        # Cross-document financial reconciliation across eligible documents in this investigation
        cross_doc_comparisons = self._run_cross_document_reconciliation(
            db, organization_id, investigation_id, eligible_audits,
            items_by_audit, capacity_items, findings_out, persisted_keys, warnings,
        )

        db.commit()

        currencies_detected = sorted(
            {it["currency"] for it in extracted_items if it.get("currency")}
        )
        serialized_items = [
            {
                "label": it["label"],
                "canonical_key": it["canonical_key"],
                "value": _decimal_to_json_number(it["decimal_value"]),
                "normalized_value": str(it["decimal_value"].normalize()),
                "formatted_value": it["formatted_value"],
                "currency": it["currency"],
                "unit": it["unit"],
                "tax_basis": it["tax_basis"],
                "raw": it["raw"],
                "source_document": it["filename"],
                "source_page": it["page"],
                "audit_id": it["audit_id"],
                "source_excerpt": it["source_excerpt"],
            }
            for it in extracted_items
        ]

        return DomainAnalysisOutput(
            engine_name=self.engine_name,
            domain_key=self.domain_key,
            findings_count=len(findings_out),
            summary={
                "items_extracted": len(serialized_items),
                "extracted_items": serialized_items[:50],
                "findings_count": len(findings_out),
                "arithmetic_checks": arithmetic_checks,
                "cross_document_comparisons": cross_doc_comparisons,
                "capacity_items": [
                    {
                        "label": c["label"],
                        "value": c["value"],
                        "unit": c["unit"],
                        "source_document": c["filename"],
                        "source_page": c["page"],
                    }
                    for c in capacity_items
                ],
                "warnings": list(dict.fromkeys(warnings)),
                "currencies_detected": currencies_detected,
                "precondition_failed": False,
            },
            findings=findings_out,
        )

    @classmethod
    def _detect_document_default_currency(cls, chunks: list[DocumentChunk]) -> Optional[str]:
        declared: set[str] = set()
        explicit_symbols: set[str] = set()
        for ch in chunks:
            txt = ch.text or ""
            for dm in cls._DOC_CURRENCY_DECL_RE.finditer(txt):
                code = dm.group("c1") or dm.group("c2") or dm.group("c3")
                norm = normalize_currency(code)
                if norm:
                    declared.add(norm)
            for sym in re.findall(rf"(?<!\w)({_CURRENCY_RE})(?=\s*\d)", txt, re.IGNORECASE):
                norm = normalize_currency(sym)
                if norm:
                    explicit_symbols.add(norm)
        if len(declared) == 1 and (not explicit_symbols or explicit_symbols == declared):
            return next(iter(declared))
        if len(explicit_symbols) == 1 and not declared:
            return next(iter(explicit_symbols))
        return None

    def _extract_document_financial_items(
        self,
        audit: Audit,
        chunks: list[DocumentChunk],
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        # Deduplicate overlapping chunks while preserving distinct line labels with the same value
        seen_signatures: set[tuple[str, str, str, Optional[str], Optional[int]]] = set()
        doc_default_cur = self._detect_document_default_currency(chunks)

        for ch in chunks:
            text = ch.text or ""
            for m in self.ITEM_PATTERN.finditer(text):
                raw_val = m.group("value")
                raw_currency = m.group("currency")
                raw_unit = m.group("unit")
                sep = m.group("sep")
                full_raw_match = m.group(0).strip()

                # Reject phone numbers, dates, and alphanumeric reference IDs touching match boundaries
                val_start = m.start("value")
                val_end = m.end("value")
                if val_start > 0 and text[val_start - 1] in ("/", "-"):
                    # Preserve hyphen only if preceded by whitespace/separator like "Subtotal - ₹100"
                    if text[val_start - 1] == "-" and (val_start < 2 or text[val_start - 2] not in " \t|"):
                        continue
                    if text[val_start - 1] == "/":
                        continue
                if val_end < len(text) and text[val_end] in ("/", "-") and (
                    val_end + 1 < len(text) and text[val_end + 1].isdigit()
                ):
                    continue

                unit_low = re.sub(r"\s+", " ", (raw_unit or "").strip().lower())
                if unit_low in NON_MONETARY_UNITS:
                    continue

                has_scale_multiplier = unit_low in MULTIPLIERS
                if not raw_currency and not has_scale_multiplier:
                    if not sep:
                        continue
                    if re.fullmatch(r"(?:19|20)\d{2}", raw_val):
                        continue

                effective_raw_currency = raw_currency or (doc_default_cur if sep else None)

                try:
                    dec_val, norm_cur, norm_unit = parse_normalized_amount(raw_val, effective_raw_currency, raw_unit)
                except (InvalidOperation, ValueError):
                    continue

                label_end = m.start("currency") if m.group("currency") else m.start("value")
                raw_label = re.sub(r"\s+", " ", text[m.start():label_end]).strip(" :=|\t-")
                label_low = (raw_label or m.group("label")).lower().strip()
                canonical_key = self._canonical_key(label_low, full_raw_match.lower())

                trailing_ctx = text[m.end() : min(len(text), m.end() + 50)].lower()
                # Stop trailing tax-basis scan at sentence break or next table line label
                trailing_ctx = re.split(
                    r"\.|\n|\b(?:invoice\s+total|po\s+total|grand\s+total|sub[- ]?total|gst\s*\(|cgst\s*\(|sgst\s*\(|\[table)\b",
                    trailing_ctx,
                    maxsplit=1,
                )[0]
                combined_ctx = f"{full_raw_match.lower()} {trailing_ctx}"
                if any(
                    tok in combined_ctx
                    for tok in (
                        "exclusive of applicable gst",
                        "exclusive of gst",
                        "excl. gst",
                        "excl. tax",
                        "exclusive of tax",
                    )
                ):
                    tax_basis = "exclusive"
                elif any(tok in combined_ctx for tok in ("including gst", "incl. gst", "incl. tax", "including tax")):
                    tax_basis = "inclusive"
                else:
                    tax_basis = "unspecified"

                sig = (canonical_key, label_low, str(dec_val.normalize()), norm_cur, ch.page_number)
                if sig in seen_signatures:
                    continue
                seen_signatures.add(sig)

                excerpt_start = max(0, m.start() - 30)
                excerpt_end = min(len(text), m.end() + 45)
                source_excerpt = text[excerpt_start:excerpt_end].strip()

                items.append(
                    {
                        "label": raw_label or m.group("label").strip(),
                        "canonical_key": canonical_key,
                        "decimal_value": dec_val,
                        "formatted_value": format_decimal_value(dec_val, norm_cur),
                        "currency": norm_cur,
                        "unit": norm_unit,
                        "tax_basis": tax_basis,
                        "raw": full_raw_match,
                        "page": ch.page_number,
                        "audit_id": audit.id,
                        "filename": audit.document_filename,
                        "source_excerpt": source_excerpt,
                    }
                )

        return items

    def _extract_document_capacities(
        self,
        audit: Audit,
        chunks: list[DocumentChunk],
    ) -> list[dict[str, Any]]:
        capacities: list[dict[str, Any]] = []
        seen: set[tuple[str, int, Optional[int]]] = set()
        for ch in chunks:
            for m in self.CAPACITY_PATTERN.finditer(ch.text or ""):
                try:
                    dec_val = Decimal(m.group("value").replace(",", ""))
                except (InvalidOperation, ValueError):
                    continue
                if dec_val != dec_val.to_integral_value():
                    continue
                int_val = int(dec_val)
                sig = ("migration_capacity", int_val, ch.page_number)
                if sig in seen:
                    continue
                seen.add(sig)
                capacities.append(
                    {
                        "label": m.group("label").strip(),
                        "canonical_key": "migration_capacity",
                        "value": int_val,
                        "unit": re.sub(r"\s+", " ", m.group("unit").strip().lower()),
                        "raw": m.group(0).strip(),
                        "page": ch.page_number,
                        "audit_id": audit.id,
                        "filename": audit.document_filename,
                    }
                )
        return capacities

    def _resolve_compatible_currency(
        self,
        items: list[dict[str, Any]],
        warnings: list[str],
        context_label: str,
        filename: str,
    ) -> tuple[bool, Optional[str], Optional[str]]:
        """
        Ensures arithmetic only mixes compatible currencies.
        Returns (is_compatible, resolved_currency, uncertainty_note).
        """
        explicit = {it["currency"] for it in items if it.get("currency")}
        if len(explicit) > 1:
            warnings.append(
                f"Skipped {context_label} in {filename}: incompatible currencies detected ({', '.join(sorted(explicit))})."
            )
            return False, None, None
        resolved = next(iter(explicit), None)
        missing_currency = resolved is not None and any(it.get("currency") is None for it in items)
        note = (
            f"Currency ({resolved}) inferred for an unprefixed sibling item in {filename}."
            if missing_currency
            else None
        )
        return True, resolved, note

    @staticmethod
    def _units_compatible(items: list[dict[str, Any]]) -> bool:
        scale_units = {it.get("unit") if it.get("unit") in MULTIPLIERS else None for it in items}
        # Since MULTIPLIERS are already folded into decimal_value, normalized units match unless mixed with %
        return "%" not in {it.get("unit") for it in items}

    def _run_cgst_sgst_check(
        self,
        db: Session,
        org_id: str,
        inv_id: str,
        audit: Audit,
        doc_items: dict[str, dict[str, Any]],
        arithmetic_checks: list[dict[str, Any]],
        findings_out: list[dict[str, Any]],
        persisted_keys: set[tuple[str, str, str, str]],
        warnings: list[str],
    ) -> None:
        if "cgst" not in doc_items or "sgst" not in doc_items or "gst" not in doc_items:
            return
        cgst, sgst, gst = doc_items["cgst"], doc_items["sgst"], doc_items["gst"]
        ok, cur, inferred_note = self._resolve_compatible_currency(
            [cgst, sgst, gst], warnings, "CGST + SGST check", audit.document_filename
        )
        if not ok:
            return
        expected = cgst["decimal_value"] + sgst["decimal_value"]
        diff = gst["decimal_value"] - expected
        matched = abs(diff) <= self.ARITHMETIC_TOLERANCE
        diff_str = "0" if matched else format_decimal_value(diff, cur)
        check_rec = {
            "check_name": "CGST + SGST = GST Total",
            "status": "verified" if matched else "discrepancy",
            "expected_value": format_decimal_value(expected, cur),
            "reported_value": gst["formatted_value"],
            "difference": diff_str,
            "currency": cur,
            "source_document": audit.document_filename,
            "source_page": gst["page"],
        }
        arithmetic_checks.append(check_rec)
        findings_out.append(
            self._persist_finding_unique(
                db, org_id, inv_id, audit, persisted_keys,
                finding_type="arithmetic_check",
                financial_item="GST Split Arithmetic Check (CGST + SGST)",
                reported_value=gst["formatted_value"],
                expected_value=format_decimal_value(expected, cur),
                difference=diff_str,
                currency=cur,
                calculation_method=f"{cgst['formatted_value']} + {sgst['formatted_value']} = {format_decimal_value(expected, cur)}",
                page_number=gst["page"],
                uncertainty_note=inferred_note or "Evaluated with exact Decimal tolerance (+/-0.01).",
                recommended_review=(
                    "CGST + SGST arithmetic verified."
                    if matched
                    else "Verify CGST and SGST breakdown against reported total GST."
                ),
            )
        )

    def _run_subtotal_tax_total_check(
        self,
        db: Session,
        org_id: str,
        inv_id: str,
        audit: Audit,
        doc_items: dict[str, dict[str, Any]],
        arithmetic_checks: list[dict[str, Any]],
        findings_out: list[dict[str, Any]],
        persisted_keys: set[tuple[str, str, str, str]],
        warnings: list[str],
    ) -> None:
        base = doc_items.get("subtotal")
        if base is None:
            prof = doc_items.get("professional_fees")
            if prof is not None and prof.get("tax_basis") != "inclusive":
                base = prof
        if base is None or "grand_total" not in doc_items:
            return
        gt = doc_items["grand_total"]

        # Select tax component(s) without double counting GST with CGST+SGST
        tax_components: list[dict[str, Any]] = []
        if "gst" in doc_items:
            tax_components = [doc_items["gst"]]
        elif "cgst" in doc_items or "sgst" in doc_items or "igst" in doc_items:
            for k in ("cgst", "sgst", "igst"):
                if k in doc_items:
                    tax_components.append(doc_items[k])
        elif "tax" in doc_items:
            tax_components = [doc_items["tax"]]
        elif "vat" in doc_items:
            tax_components = [doc_items["vat"]]

        if not tax_components:
            return

        all_parts = [base, *tax_components, gt]
        if not self._units_compatible(all_parts):
            return
        ok, cur, inferred_note = self._resolve_compatible_currency(
            all_parts, warnings, "Subtotal + Tax = Total", audit.document_filename
        )
        if not ok:
            return

        tax_sum = sum((t["decimal_value"] for t in tax_components), Decimal("0"))
        expected = base["decimal_value"] + tax_sum
        diff = gt["decimal_value"] - expected
        matched = abs(diff) <= self.ARITHMETIC_TOLERANCE
        diff_str = "0" if matched else format_decimal_value(diff, cur)
        tax_expr = " + ".join(f"{t['label']} ({t['formatted_value']})" for t in tax_components)
        calc_method = f"{base['label']} ({base['formatted_value']}) + {tax_expr} = {format_decimal_value(expected, cur)}"
        item_title = (
            "Grand Total Arithmetic Check (Subtotal + Tax)"
            if base["canonical_key"] == "subtotal"
            else f"Invoice Total Arithmetic Check ({base['label']} + Tax)"
        )

        arithmetic_checks.append(
            {
                "check_name": item_title,
                "status": "verified" if matched else "discrepancy",
                "expected_value": format_decimal_value(expected, cur),
                "reported_value": gt["formatted_value"],
                "difference": diff_str,
                "currency": cur,
                "source_document": audit.document_filename,
                "source_page": gt["page"],
            }
        )
        finding_dict = self._persist_finding_unique(
            db, org_id, inv_id, audit, persisted_keys,
            finding_type="arithmetic_check",
            financial_item=item_title,
            reported_value=gt["formatted_value"],
            expected_value=format_decimal_value(expected, cur),
            difference=diff_str,
            currency=cur,
            calculation_method=calc_method,
            page_number=gt["page"],
            uncertainty_note=inferred_note or "Computed using exact Decimal arithmetic (tolerance 0.01).",
            recommended_review=(
                "Arithmetic matches."
                if matched
                else "Verify invoice/statement subtotal, tax/GST components, and grand total addition."
            ),
        )
        if finding_dict:
            findings_out.append(finding_dict)

    def _run_profit_check(
        self,
        db: Session,
        org_id: str,
        inv_id: str,
        audit: Audit,
        doc_items: dict[str, dict[str, Any]],
        arithmetic_checks: list[dict[str, Any]],
        findings_out: list[dict[str, Any]],
        persisted_keys: set[tuple[str, str, str, str]],
        warnings: list[str],
    ) -> None:
        if "revenue" not in doc_items or "expenses" not in doc_items or "profit" not in doc_items:
            return
        rev, exp, prof = doc_items["revenue"], doc_items["expenses"], doc_items["profit"]
        if not self._units_compatible([rev, exp, prof]):
            return
        ok, cur, inferred_note = self._resolve_compatible_currency(
            [rev, exp, prof], warnings, "Revenue - Expenses = Profit", audit.document_filename
        )
        if not ok:
            return

        expected = rev["decimal_value"] - exp["decimal_value"]
        diff = prof["decimal_value"] - expected
        matched = abs(diff) <= self.ARITHMETIC_TOLERANCE
        diff_str = "0" if matched else format_decimal_value(diff, cur)
        arithmetic_checks.append(
            {
                "check_name": "Profit Calculation (Revenue - Expenses)",
                "status": "verified" if matched else "discrepancy",
                "expected_value": format_decimal_value(expected, cur),
                "reported_value": prof["formatted_value"],
                "difference": diff_str,
                "currency": cur,
                "source_document": audit.document_filename,
                "source_page": prof["page"],
            }
        )
        finding_dict = self._persist_finding_unique(
            db, org_id, inv_id, audit, persisted_keys,
            finding_type="arithmetic_check",
            financial_item="Profit Calculation (Revenue - Expenses)",
            reported_value=prof["formatted_value"],
            expected_value=format_decimal_value(expected, cur),
            difference=diff_str,
            currency=cur,
            calculation_method=f"{rev['formatted_value']} - {exp['formatted_value']} = {format_decimal_value(expected, cur)}",
            page_number=prof["page"],
            uncertainty_note=inferred_note or "Does not account for unextracted non-operating items if present.",
            recommended_review=(
                "Profit arithmetic verified."
                if matched
                else "Reconcile reported profit against revenue and expenses."
            ),
        )
        if finding_dict:
            findings_out.append(finding_dict)

    def _run_budget_variance_check(
        self,
        db: Session,
        org_id: str,
        inv_id: str,
        audit: Audit,
        doc_items: dict[str, dict[str, Any]],
        arithmetic_checks: list[dict[str, Any]],
        findings_out: list[dict[str, Any]],
        persisted_keys: set[tuple[str, str, str, str]],
        warnings: list[str],
    ) -> None:
        if "budget" not in doc_items or "actual" not in doc_items:
            return
        b, a = doc_items["budget"], doc_items["actual"]
        if b["decimal_value"] == Decimal("0") or not self._units_compatible([b, a]):
            return
        ok, cur, inferred_note = self._resolve_compatible_currency(
            [b, a], warnings, "Budget variance check", audit.document_filename
        )
        if not ok:
            return

        var_abs = a["decimal_value"] - b["decimal_value"]
        var_pct = ((var_abs / b["decimal_value"]) * Decimal("100")).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        status_lbl = (
            "Over-budget"
            if var_abs > self.ARITHMETIC_TOLERANCE
            else "Under-budget"
            if var_abs < -self.ARITHMETIC_TOLERANCE
            else "On-budget"
        )
        sign_prefix = "+" if var_abs > 0 else "-" if var_abs < 0 else ""
        abs_fmt = format_decimal_value(abs(var_abs), cur)
        diff_str = f"{sign_prefix}{abs_fmt} ({var_pct:+.1f}%)" if var_abs != 0 else "0 (0.0%)"

        arithmetic_checks.append(
            {
                "check_name": f"Budget Variance ({status_lbl})",
                "status": "verified" if abs(var_abs) <= self.ARITHMETIC_TOLERANCE else "discrepancy",
                "expected_value": b["formatted_value"],
                "reported_value": a["formatted_value"],
                "difference": diff_str,
                "currency": cur,
                "source_document": audit.document_filename,
                "source_page": a["page"],
            }
        )
        finding_dict = self._persist_finding_unique(
            db, org_id, inv_id, audit, persisted_keys,
            finding_type="budget_variance",
            financial_item=f"Budget Variance ({status_lbl})",
            reported_value=a["formatted_value"],
            expected_value=b["formatted_value"],
            difference=diff_str,
            currency=cur,
            calculation_method="Variance = Actual - Budget; positive values indicate over-budget expenditure.",
            page_number=a["page"],
            uncertainty_note=inferred_note or "Sign convention: Actual minus Budget.",
            recommended_review=(
                f"Review {abs(var_pct):.1f}% {status_lbl.lower()} variance and supporting approvals."
            ),
        )
        if finding_dict:
            findings_out.append(finding_dict)

    def _run_line_item_checks(
        self,
        db: Session,
        org_id: str,
        inv_id: str,
        audit: Audit,
        chunks: list[DocumentChunk],
        arithmetic_checks: list[dict[str, Any]],
        findings_out: list[dict[str, Any]],
        persisted_keys: set[tuple[str, str, str, str]],
    ) -> None:
        seen_rows: set[tuple[str, str, str, Optional[int]]] = set()
        for ch in chunks:
            for m in self.LINE_ITEM_TABLE_PATTERN.finditer(ch.text or ""):
                try:
                    qty = Decimal(m.group("qty").replace(",", ""))
                    uprice, ucur, _ = parse_normalized_amount(m.group("uprice"), m.group("ucur"))
                    amount, acur, _ = parse_normalized_amount(m.group("amount"), m.group("acur"))
                except (InvalidOperation, ValueError):
                    continue
                if ucur and acur and ucur != acur:
                    continue
                cur = acur or ucur
                row_sig = (str(qty), str(uprice), str(amount), ch.page_number)
                if row_sig in seen_rows:
                    continue
                seen_rows.add(row_sig)

                expected = qty * uprice
                diff = amount - expected
                matched = abs(diff) <= self.ARITHMETIC_TOLERANCE
                diff_str = "0" if matched else format_decimal_value(diff, cur)
                arithmetic_checks.append(
                    {
                        "check_name": "Line-Item Check (Qty x Unit Price)",
                        "status": "verified" if matched else "discrepancy",
                        "expected_value": format_decimal_value(expected, cur),
                        "reported_value": format_decimal_value(amount, cur),
                        "difference": diff_str,
                        "currency": cur,
                        "source_document": audit.document_filename,
                        "source_page": ch.page_number,
                    }
                )
                finding_dict = self._persist_finding_unique(
                    db, org_id, inv_id, audit, persisted_keys,
                    finding_type="arithmetic_check",
                    financial_item=f"Line-Item Arithmetic ({qty} x {format_decimal_value(uprice, cur)})",
                    reported_value=format_decimal_value(amount, cur),
                    expected_value=format_decimal_value(expected, cur),
                    difference=diff_str,
                    currency=cur,
                    calculation_method=f"{qty} x {format_decimal_value(uprice, cur)} = {format_decimal_value(expected, cur)}",
                    page_number=ch.page_number,
                    uncertainty_note=f"Extracted from row: {m.group(0)[:180]}",
                    recommended_review=(
                        "Line-item multiplication matches."
                        if matched
                        else "Verify quantity, unit price, and line total arithmetic."
                    ),
                )
                if finding_dict:
                    findings_out.append(finding_dict)

    def _run_cross_document_reconciliation(
        self,
        db: Session,
        org_id: str,
        inv_id: str,
        audits: list[Audit],
        items_by_audit: dict[str, list[dict[str, Any]]],
        capacity_items: list[dict[str, Any]],
        findings_out: list[dict[str, Any]],
        persisted_keys: set[tuple[str, str, str, str]],
        warnings: list[str],
    ) -> list[dict[str, Any]]:
        comparisons: list[dict[str, Any]] = []
        if len(audits) < 2:
            return comparisons

        # Gather primary pre-tax value / fee item per document per comparison bucket
        fee_keys = ("professional_fees", "proposal_value", "po_total", "contract_value")
        doc_fee_items: list[dict[str, Any]] = []
        for audit in audits:
            audit_items = items_by_audit.get(audit.id, [])
            selected = None
            for fk in fee_keys:
                selected = next(
                    (it for it in audit_items if it["canonical_key"] == fk and it.get("tax_basis") != "inclusive"),
                    None,
                )
                if selected:
                    break
            if selected:
                doc_fee_items.append(selected)

        for i in range(len(doc_fee_items)):
            for j in range(i + 1, len(doc_fee_items)):
                a_item = doc_fee_items[i]
                b_item = doc_fee_items[j]
                if a_item["audit_id"] == b_item["audit_id"]:
                    continue
                if a_item["currency"] and b_item["currency"] and a_item["currency"] != b_item["currency"]:
                    warnings.append(
                        f"Cross-document comparison skipped between {a_item['filename']} ({a_item['currency']}) "
                        f"and {b_item['filename']} ({b_item['currency']}): currency conversion is not performed."
                    )
                    continue
                if (a_item["tax_basis"] == "inclusive") != (b_item["tax_basis"] == "inclusive") and (
                    a_item["tax_basis"] != "unspecified" and b_item["tax_basis"] != "unspecified"
                ):
                    continue

                cur = a_item["currency"] or b_item["currency"]
                val_a = a_item["decimal_value"]
                val_b = b_item["decimal_value"]
                abs_diff = abs(val_b - val_a)
                is_match = abs_diff <= self.ARITHMETIC_TOLERANCE
                diff_fmt = "0" if is_match else format_decimal_value(abs_diff, cur)

                comparisons.append(
                    {
                        "category": "Professional Fees / Contract Ceiling",
                        "doc_a": a_item["filename"],
                        "page_a": a_item["page"],
                        "label_a": a_item["label"],
                        "value_a": a_item["formatted_value"],
                        "doc_b": b_item["filename"],
                        "page_b": b_item["page"],
                        "label_b": b_item["label"],
                        "value_b": b_item["formatted_value"],
                        "difference": diff_fmt,
                        "currency": cur,
                        "status": "matched" if is_match else "discrepancy",
                    }
                )

                if not is_match:
                    # Orient finding so higher/later value is reported vs baseline when order implies ceiling vs invoice
                    target_audit = next((au for au in audits if au.id == b_item["audit_id"]), audits[0])
                    finding_dict = self._persist_finding_unique(
                        db, org_id, inv_id, target_audit, persisted_keys,
                        finding_type="cross_doc_financial",
                        financial_item="Cross-Document Professional Fees Variance",
                        reported_value=f"{b_item['formatted_value']} ({b_item['filename']} p.{b_item['page'] or '?'})",
                        expected_value=f"{a_item['formatted_value']} ({a_item['filename']} p.{a_item['page'] or '?'})",
                        difference=diff_fmt,
                        currency=cur,
                        calculation_method=(
                            f"|{b_item['formatted_value']} ({b_item['label']}) - "
                            f"{a_item['formatted_value']} ({a_item['label']})| = {diff_fmt}"
                        ),
                        page_number=b_item["page"],
                        document_filename_override=f"{a_item['filename']} vs {b_item['filename']}",
                        uncertainty_note=(
                            f"{a_item['filename']} (p.{a_item['page'] or '?'}): \"{a_item['source_excerpt']}\" | "
                            f"{b_item['filename']} (p.{b_item['page'] or '?'}): \"{b_item['source_excerpt']}\""
                        ),
                        recommended_review=(
                            f"{b_item['label']} in {b_item['filename']} ({b_item['formatted_value']}) "
                            f"differs from {a_item['label']} in {a_item['filename']} ({a_item['formatted_value']}) "
                            f"by {diff_fmt}. Reconcile scope change or billing variance before approval."
                        ),
                    )
                    if finding_dict:
                        findings_out.append(finding_dict)

        # Non-monetary migration capacity comparison across documents
        cap_by_audit: dict[str, dict[str, Any]] = {}
        for c in capacity_items:
            if c["audit_id"] not in cap_by_audit:
                cap_by_audit[c["audit_id"]] = c
        cap_list = list(cap_by_audit.values())
        for i in range(len(cap_list)):
            for j in range(i + 1, len(cap_list)):
                ca, cb = cap_list[i], cap_list[j]
                diff_cap = abs(cb["value"] - ca["value"])
                is_match = diff_cap == 0
                comparisons.append(
                    {
                        "category": "Migration Capacity (Non-Monetary)",
                        "doc_a": ca["filename"],
                        "page_a": ca["page"],
                        "label_a": ca["label"],
                        "value_a": f"{ca['value']:,} {ca['unit']}",
                        "doc_b": cb["filename"],
                        "page_b": cb["page"],
                        "label_b": cb["label"],
                        "value_b": f"{cb['value']:,} {cb['unit']}",
                        "difference": "0" if is_match else f"{diff_cap:,} documents",
                        "currency": None,
                        "status": "matched" if is_match else "discrepancy",
                    }
                )
                if not is_match:
                    target_audit = next((au for au in audits if au.id == cb["audit_id"]), audits[0])
                    finding_dict = self._persist_finding_unique(
                        db, org_id, inv_id, target_audit, persisted_keys,
                        finding_type="cross_doc_capacity",
                        financial_item="Cross-Document Migration Capacity Variance",
                        reported_value=f"{cb['value']:,} {cb['unit']} ({cb['filename']} p.{cb['page'] or '?'})",
                        expected_value=f"{ca['value']:,} {ca['unit']} ({ca['filename']} p.{ca['page'] or '?'})",
                        difference=f"{diff_cap:,} documents",
                        currency=None,
                        calculation_method=f"|{cb['value']} - {ca['value']}| = {diff_cap} documents (non-monetary capacity check)",
                        page_number=cb["page"],
                        document_filename_override=f"{ca['filename']} vs {cb['filename']}",
                        uncertainty_note=(
                            f"Non-monetary quantity comparison: {ca['filename']} states {ca['raw']} vs {cb['filename']} states {cb['raw']}."
                        ),
                        recommended_review=(
                            f"Confirm contractual migration capacity limit ({ca['value']:,} vs {cb['value']:,} documents)."
                        ),
                    )
                    if finding_dict:
                        findings_out.append(finding_dict)

        return comparisons

    @staticmethod
    def _canonical_key(label: str, full_raw: str = "") -> str:
        low = f"{label} {full_raw}".lower()
        if "sub-total" in low or "subtotal" in low or "sub total" in low:
            return "subtotal"
        if (
            any(
                k in low
                for k in (
                    "invoice total",
                    "po total including",
                    "purchase order total including",
                    "total including gst",
                    "total including tax",
                    "grand total",
                    "total payable",
                    "net payable",
                    "amount payable",
                    "amount due",
                    "total amount",
                )
            )
        ):
            return "grand_total"
        if "cgst" in low:
            return "cgst"
        if "sgst" in low:
            return "sgst"
        if "igst" in low:
            return "igst"
        if "gst" in low and "professional" not in low and "fee" not in low and "total amount" not in low:
            return "gst"
        if "vat" in low and "total" not in low:
            return "vat"
        if any(k in low for k in ("purchase order total", "purchase order value", "po total", "po value")):
            return "po_total"
        if any(k in low for k in ("proposal value", "proposal cost", "proposal total")):
            return "proposal_value"
        if "contract value" in low:
            return "contract_value"
        if "professional" in low and ("fee" in low or "services" in low):
            return "professional_fees"
        if "unit price" in low or low.strip() == "rate":
            return "unit_price"
        if "discount" in low:
            return "discount"
        if "tax" in low:
            return "tax"
        if "revenue" in low:
            return "revenue"
        if "expense" in low or "expenditure" in low:
            return "expenses"
        if "profit" in low:
            return "profit"
        if "loss" in low:
            return "loss"
        if "budget" in low:
            return "budget"
        if "actual" in low:
            return "actual"
        if "annual savings" in low:
            return "annual_savings"
        if "project cost" in low:
            return "project_cost"
        return label

    @staticmethod
    def _persist_finding_unique(
        db: Session,
        org_id: str,
        inv_id: str,
        audit: Audit,
        persisted_keys: set[tuple[str, str, str, str]],
        *,
        finding_type: str,
        financial_item: str,
        reported_value: str,
        expected_value: str | None,
        difference: str | None,
        currency: str | None,
        calculation_method: str,
        page_number: int | None,
        uncertainty_note: str,
        recommended_review: str,
        document_filename_override: str | None = None,
    ) -> dict[str, Any] | None:
        doc_name = document_filename_override or audit.document_filename
        dedupe_key = (finding_type, doc_name, financial_item, reported_value)
        if dedupe_key in persisted_keys:
            return None
        persisted_keys.add(dedupe_key)

        obj = FinancialFinding(
            id=str(uuid.uuid4()),
            organization_id=org_id,
            investigation_id=inv_id,
            audit_id=audit.id,
            finding_type=finding_type,
            financial_item=financial_item[:256],
            reported_value=reported_value[:128],
            expected_value=expected_value[:128] if expected_value else None,
            difference=difference[:128] if difference else None,
            currency=currency[:32] if currency else None,
            reporting_period=None,
            calculation_method=calculation_method,
            page_number=page_number,
            document_filename=doc_name[:512],
            uncertainty_note=uncertainty_note,
            recommended_review=recommended_review,
        )
        db.add(obj)
        return {
            "id": obj.id,
            "finding_type": finding_type,
            "financial_item": obj.financial_item,
            "reported_value": obj.reported_value,
            "expected_value": obj.expected_value,
            "difference": obj.difference,
            "currency": obj.currency,
            "calculation_method": calculation_method,
            "page_number": page_number,
            "source_page": page_number,
            "document_filename": obj.document_filename,
            "source_document": obj.document_filename,
            "uncertainty_note": uncertainty_note,
            "recommended_review": recommended_review,
        }


financial_engine = FinancialIntelligenceEngine()
