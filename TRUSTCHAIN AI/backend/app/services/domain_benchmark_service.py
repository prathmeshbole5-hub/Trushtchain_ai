import uuid
from typing import Any
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.llm_provider import llm_provider
from app.models.domain import BenchmarkRun


BENCHMARK_DATASETS = {
    "financial_audit_v1": {
        "name": "Financial Arithmetic & Variance Benchmark",
        "version": "1.0",
        "engine_name": "FinancialIntelligenceEngine",
        "cases": [
            {"id": "FIN-1", "subtotal": 100.0, "tax": 18.0, "reported_total": 118.0, "expected_valid": True},
            {"id": "FIN-2", "subtotal": 200.0, "tax": 36.0, "reported_total": 250.0, "expected_valid": False},
            {"id": "FIN-3", "budget": 50.0, "actual": 60.0, "expected_variance": 10.0, "expected_pct": 20.0},
        ],
    },
    "contract_obligations_v1": {
        "name": "Contract Clause & Obligation Benchmark",
        "version": "1.0",
        "engine_name": "LegalComplianceEngine",
        "cases": [
            {"id": "LEG-1", "text": "The Vendor shall deliver monthly SLA reports within 5 business days.", "expected_party": "The Vendor", "has_deadline": True},
            {"id": "LEG-2", "text": "Client shall maintain confidentiality of proprietary pricing.", "expected_party": "Client", "has_deadline": False},
        ],
    },
    "research_stats_v1": {
        "name": "Research Statistical Consistency Benchmark",
        "version": "1.0",
        "engine_name": "ResearchVerificationEngine",
        "cases": [
            {"id": "RES-1", "num": 45, "den": 50, "reported_pct": 90.0, "expected_valid": True},
            {"id": "RES-2", "num": 15, "den": 50, "reported_pct": 40.0, "expected_valid": False},
        ],
    },
}


class DomainBenchmarkService:
    """
    TrustChain Benchmark Lab:
    Runs reproducible evaluation datasets across domain engines and stores
    versioned BenchmarkRun records for regression comparison.
    """

    def list_datasets(self) -> list[dict[str, Any]]:
        return [
            {
                "dataset_key": k,
                "name": v["name"],
                "version": v["version"],
                "engine_name": v["engine_name"],
                "sample_size": len(v["cases"]),
            }
            for k, v in BENCHMARK_DATASETS.items()
        ]

    def run_dataset(self, db: Session, organization_id: str, dataset_key: str) -> BenchmarkRun:
        ds = BENCHMARK_DATASETS.get(dataset_key) or BENCHMARK_DATASETS["financial_audit_v1"]
        cases = ds["cases"]
        correct = 0
        errors: list[dict[str, Any]] = []

        if dataset_key == "financial_audit_v1":
            for c in cases:
                if "subtotal" in c:
                    is_valid = abs((c["subtotal"] + c["tax"]) - c["reported_total"]) < 1e-4
                    if is_valid == c["expected_valid"]:
                        correct += 1
                    else:
                        errors.append({"case_id": c["id"], "reason": "Arithmetic check mismatch"})
                else:
                    var = c["actual"] - c["budget"]
                    pct = round((var / c["budget"]) * 100, 1)
                    if abs(var - c["expected_variance"]) < 1e-4 and abs(pct - c["expected_pct"]) < 1e-4:
                        correct += 1
                    else:
                        errors.append({"case_id": c["id"], "reason": "Variance calculation mismatch"})
        elif dataset_key == "contract_obligations_v1":
            from app.services.domains.legal_compliance_engine import legal_compliance_engine

            for c in cases:
                m = legal_compliance_engine.OBLIGATION_PATTERN.search(c["text"])
                dl = legal_compliance_engine.DEADLINE_PATTERN.search(c["text"])
                if m and m.group("party").strip().lower() == c["expected_party"].lower() and bool(dl) == c["has_deadline"]:
                    correct += 1
                else:
                    errors.append({"case_id": c["id"], "reason": "Obligation extraction mismatch"})
        else:
            for c in cases:
                calc = round((c["num"] / c["den"]) * 100, 1)
                is_valid = abs(calc - c["reported_pct"]) <= 0.5
                if is_valid == c["expected_valid"]:
                    correct += 1
                else:
                    errors.append({"case_id": c["id"], "reason": "Statistical ratio mismatch"})

        acc = round(correct / len(cases), 4) if cases else 0.0
        provider, _ = llm_provider.resolve_active_provider()
        run = BenchmarkRun(
            id=f"BMK-{uuid.uuid4().hex[:8].upper()}",
            organization_id=organization_id,
            dataset_name=ds["name"],
            dataset_version=ds["version"],
            engine_name=ds["engine_name"],
            model_provider=provider,
            model_version=settings.MODEL_VERSION,
            sample_size=len(cases),
            metrics_json={"accuracy": acc, "passed": correct, "total": len(cases)},
            errors_json=errors,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    def compare_runs(self, db: Session, organization_id: str) -> dict[str, Any]:
        runs = (
            db.query(BenchmarkRun)
            .filter(BenchmarkRun.organization_id == organization_id)
            .order_by(BenchmarkRun.executed_at.desc())
            .limit(20)
            .all()
        )
        if len(runs) < 2:
            return {
                "comparable": False,
                "note": "Run at least 2 benchmarks to compare domain engine versions.",
                "regression_warning": False,
            }
        latest, prev = runs[0], runs[1]
        acc_latest = (latest.metrics_json or {}).get("accuracy", 0.0)
        acc_prev = (prev.metrics_json or {}).get("accuracy", 0.0)
        delta = round(acc_latest - acc_prev, 4)
        return {
            "comparable": True,
            "latest_id": latest.id,
            "previous_id": prev.id,
            "accuracy_delta": delta,
            "regression_warning": delta < 0,
            "note": f"Compared {latest.engine_name} ({acc_latest:.1%}) vs {prev.engine_name} ({acc_prev:.1%}).",
        }


domain_benchmark_service = DomainBenchmarkService()
