import re
import uuid
from typing import Any
from sqlalchemy.orm import Session
from app.models.audit import Audit, DocumentChunk
from app.models.domain import FinancialFinding
from app.services.domains.domain_base import DomainAnalysisOutput, DomainEngineBase


class FinancialIntelligenceEngine(DomainEngineBase):
    """
    Specialized Financial Auditing Engine:
    - Extracts financial line items (revenue, expenses, budget, actual, tax, profit)
    - Validates arithmetic (subtotals + tax = total, revenue - expenses = profit)
    - Computes budget vs actual variance (actual - budget)
    - Detects anomalies without labeling them as fraud
    """

    domain_key = "financial"
    engine_name = "FinancialIntelligenceEngine"
    description = "Arithmetic validation, budget variance, cross-doc financial consistency, and anomaly detection."
    supported_document_types = [
        "Financial reports", "Budgets", "Invoices", "Expense statements",
        "Revenue reports", "Cash-flow statements", "Financial forecasts", "Vendor quotations",
    ]

    ITEM_PATTERN = re.compile(
        r"(?P<label>revenue|total revenue|expenses|total expenses|profit|net profit|loss|budget(?:ed)?|actual(?:\s+expenditure)?|subtotal|tax|grand total|annual savings|project cost)"
        r"\s*(?:[:=]|is|was|of)?\s*"
        r"(?P<currency>₹|Rs\.?|INR|\$|USD|€|EUR|£|GBP)?\s*"
        r"(?P<value>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
        r"(?P<unit>lakh|lakhs|crore|crores|million|billion|thousand|k|m|%)?",
        re.IGNORECASE,
    )

    async def analyze(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        audits: list[Audit],
    ) -> DomainAnalysisOutput:
        db.query(FinancialFinding).filter(
            FinancialFinding.investigation_id == investigation_id,
            FinancialFinding.organization_id == organization_id,
        ).delete()

        extracted_items: list[dict[str, Any]] = []
        findings_out: list[dict[str, Any]] = []

        for audit in audits:
            chunks = db.query(DocumentChunk).filter(DocumentChunk.audit_id == audit.id).all()
            doc_items: dict[str, dict[str, Any]] = {}

            for ch in chunks:
                for m in self.ITEM_PATTERN.finditer(ch.text):
                    label = m.group("label").lower().strip()
                    val = float(m.group("value").replace(",", ""))
                    cur = (m.group("currency") or "").strip() or None
                    unit = (m.group("unit") or "").strip() or None
                    item = {
                        "label": label,
                        "value": val,
                        "currency": cur,
                        "unit": unit,
                        "raw": m.group(0).strip(),
                        "page": ch.page_number,
                        "audit_id": audit.id,
                        "filename": audit.document_filename,
                    }
                    extracted_items.append(item)
                    key = self._canonical_key(label)
                    if key not in doc_items:
                        doc_items[key] = item

            # 1. Arithmetic Check: Subtotal + Tax = Grand Total
            if "subtotal" in doc_items and "tax" in doc_items and "grand_total" in doc_items:
                sub = doc_items["subtotal"]
                tax = doc_items["tax"]
                gt = doc_items["grand_total"]
                if sub["unit"] == gt["unit"] and sub["currency"] == gt["currency"]:
                    expected = round(sub["value"] + tax["value"], 2)
                    diff = round(gt["value"] - expected, 2)
                    findings_out.append(
                        self._persist_finding(
                            db,
                            organization_id,
                            investigation_id,
                            audit,
                            finding_type="arithmetic_check",
                            financial_item="Grand Total Arithmetic Check (Subtotal + Tax)",
                            reported_value=f"{gt['raw']}",
                            expected_value=f"{expected} {gt['unit'] or ''}".strip(),
                            difference=f"{diff:+g}",
                            currency=gt["currency"],
                            calculation_method=f"{sub['value']} + {tax['value']} = {expected}",
                            page_number=gt["page"],
                            uncertainty_note="Assumes subtotal and tax share the same currency/unit.",
                            recommended_review=(
                                "Arithmetic matches." if abs(diff) < 1e-4 else "Verify invoice/statement line-item addition."
                            ),
                        )
                    )

            # 2. Arithmetic Check: Revenue - Expenses = Profit
            if "revenue" in doc_items and "expenses" in doc_items and "profit" in doc_items:
                rev = doc_items["revenue"]
                exp = doc_items["expenses"]
                prof = doc_items["profit"]
                if rev["unit"] == exp["unit"] == prof["unit"]:
                    expected = round(rev["value"] - exp["value"], 2)
                    diff = round(prof["value"] - expected, 2)
                    findings_out.append(
                        self._persist_finding(
                            db,
                            organization_id,
                            investigation_id,
                            audit,
                            finding_type="arithmetic_check",
                            financial_item="Profit Calculation (Revenue - Expenses)",
                            reported_value=prof["raw"],
                            expected_value=f"{expected} {prof['unit'] or ''}".strip(),
                            difference=f"{diff:+g}",
                            currency=prof["currency"],
                            calculation_method=f"{rev['value']} - {exp['value']} = {expected}",
                            page_number=prof["page"],
                            uncertainty_note="Does not account for unextracted non-operating items if present.",
                            recommended_review=(
                                "Profit arithmetic verified." if abs(diff) < 1e-4 else "Reconcile reported profit against revenue and expenses."
                            ),
                        )
                    )

            # 3. Budget Variance Analysis: Actual - Budget
            if "budget" in doc_items and "actual" in doc_items:
                b = doc_items["budget"]
                a = doc_items["actual"]
                if b["unit"] == a["unit"] and b["currency"] == a["currency"] and b["value"] != 0:
                    var_abs = round(a["value"] - b["value"], 2)
                    var_pct = round((var_abs / b["value"]) * 100, 1)
                    status_lbl = "Over-budget" if var_abs > 0 else "Under-budget" if var_abs < 0 else "On-budget"
                    findings_out.append(
                        self._persist_finding(
                            db,
                            organization_id,
                            investigation_id,
                            audit,
                            finding_type="budget_variance",
                            financial_item=f"Budget Variance ({status_lbl})",
                            reported_value=a["raw"],
                            expected_value=b["raw"],
                            difference=f"{var_abs:+g} ({var_pct:+.1f}%)",
                            currency=a["currency"],
                            calculation_method="Variance = Actual - Budget; positive values indicate over-budget expenditure.",
                            page_number=a["page"],
                            uncertainty_note="Sign convention: Actual minus Budget.",
                            recommended_review=(
                                f"Review {abs(var_pct):.1f}% {status_lbl.lower()} variance and supporting approvals."
                            ),
                        )
                    )

        db.commit()
        return DomainAnalysisOutput(
            engine_name=self.engine_name,
            domain_key=self.domain_key,
            findings_count=len(findings_out),
            summary={
                "items_extracted": len(extracted_items),
                "extracted_items": extracted_items[:30],
            },
            findings=findings_out,
        )

    @staticmethod
    def _canonical_key(label: str) -> str:
        if "subtotal" in label:
            return "subtotal"
        if "grand total" in label:
            return "grand_total"
        if "tax" in label:
            return "tax"
        if "revenue" in label:
            return "revenue"
        if "expense" in label:
            return "expenses"
        if "profit" in label:
            return "profit"
        if "budget" in label:
            return "budget"
        if "actual" in label:
            return "actual"
        return label

    @staticmethod
    def _persist_finding(
        db: Session,
        org_id: str,
        inv_id: str,
        audit: Audit,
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
    ) -> dict[str, Any]:
        obj = FinancialFinding(
            id=str(uuid.uuid4()),
            organization_id=org_id,
            investigation_id=inv_id,
            audit_id=audit.id,
            finding_type=finding_type,
            financial_item=financial_item,
            reported_value=reported_value,
            expected_value=expected_value,
            difference=difference,
            currency=currency,
            reporting_period=None,
            calculation_method=calculation_method,
            page_number=page_number,
            document_filename=audit.document_filename,
            uncertainty_note=uncertainty_note,
            recommended_review=recommended_review,
        )
        db.add(obj)
        return {
            "id": obj.id,
            "finding_type": finding_type,
            "financial_item": financial_item,
            "reported_value": reported_value,
            "expected_value": expected_value,
            "difference": difference,
            "calculation_method": calculation_method,
            "page_number": page_number,
            "document_filename": audit.document_filename,
            "recommended_review": recommended_review,
        }


financial_engine = FinancialIntelligenceEngine()
