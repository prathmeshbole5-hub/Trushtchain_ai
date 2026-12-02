import re
import uuid
from sqlalchemy.orm import Session
from app.models.audit import Audit, DocumentChunk
from app.models.domain import DomainClassification


DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "financial": (
        "revenue", "expense", "expenses", "budget", "actual", "variance", "profit",
        "loss", "assets", "liabilities", "cash flow", "invoice", "quotation",
        "forecast", "tax", "subtotal", "grand total", "₹", "$", "lakh", "crore", "roi",
    ),
    "legal_compliance": (
        "agreement", "contract", "party", "parties", "effective date", "expiration",
        "termination", "confidentiality", "liability", "indemnity", "governing law",
        "jurisdiction", "obligation", "shall", "gdpr", "iso 27001", "soc 2", "compliance",
        "sla", "service level", "privacy policy", "dispute",
    ),
    "scientific_research": (
        "hypothesis", "hypotheses", "methodology", "sample size", "n =", "p <",
        "p-value", "statistical", "abstract", "conclusion", "limitations", "doi:",
        "et al.", "journal", "experiment", "control group", "cohort", "correlation",
    ),
    "business_operations": (
        "kpi", "milestone", "headcount", "onboarding", "supply chain", "throughput",
        "vendor", "operational", "roadmap", "deliverable", "workflow", "capacity",
    ),
    "technical_engineering": (
        "architecture", "api", "database", "encryption", "aes-256", "tls", "latency",
        "uptime", "kubernetes", "microservices", "server", "infrastructure", "protocol",
    ),
}


class DomainClassifierService:
    """
    Detects one or more applicable domains for a document so multi-domain
    reports (e.g., proposals with financial forecasts + technical specs) can
    invoke multiple specialized engines.
    """

    def classify_audit(
        self,
        db: Session,
        organization_id: str,
        audit: Audit,
        selected_domains: list[str] | None = None,
        confirmed_by_user: bool = False,
    ) -> DomainClassification:
        chunks = db.query(DocumentChunk).filter(DocumentChunk.audit_id == audit.id).all()
        text = " ".join(c.text for c in chunks).lower()
        scores: dict[str, float] = {}
        for dom, kws in DOMAIN_KEYWORDS.items():
            hits = sum(1 for kw in kws if (re.search(r"\b" + re.escape(kw), text) if kw.isalnum() else (kw in text)))
            scores[dom] = round(min(1.0, hits / 6.0), 3)

        detected = [dom for dom, sc in sorted(scores.items(), key=lambda x: -x[1]) if sc >= 0.16]
        if not detected:
            detected = ["business_operations"]

        existing = (
            db.query(DomainClassification)
            .filter(DomainClassification.audit_id == audit.id, DomainClassification.organization_id == organization_id)
            .first()
        )
        if existing:
            existing.detected_domains = detected
            existing.confidence_scores = scores
            if selected_domains is not None:
                existing.selected_domains = selected_domains
                existing.confirmed_by_user = confirmed_by_user
            db.commit()
            db.refresh(existing)
            return existing

        dc = DomainClassification(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
            audit_id=audit.id,
            detected_domains=detected,
            selected_domains=selected_domains if selected_domains is not None else detected,
            confidence_scores=scores,
            confirmed_by_user=confirmed_by_user,
        )
        db.add(dc)
        db.commit()
        db.refresh(dc)
        return dc


domain_classifier = DomainClassifierService()
