import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from sqlalchemy.orm import Session
from app.core.config import BASE_DIR
from app.models.audit import Audit
from app.models.investigation import Investigation, InvestigationDocument, InvestigationFinding
from app.services.audit_pipeline_service import audit_pipeline_service, initialize_audit_stages
from app.services.decision_trace_service import decision_trace_service
from app.services.domains.domain_classifier import domain_classifier
from app.services.domains.domain_registry import run_selected_engines
from app.services.integrity_service import integrity_service
from app.services.investigation_service import investigation_service
from app.services.organization_event_service import organization_event_service
from app.services.pdf_report_service import pdf_report_service
from app.services.risk_review_service import risk_review_service
from app.services.storage_service import storage_service

DEMO_TAG = "[SYNTHETIC DEMO]"
DEMO_DOC_PATH = BASE_DIR.parent / "samples" / "acme_q4_2026_demo_report.txt"
DEMO_KEY_PATH = BASE_DIR.parent / "samples" / "acme_q4_2026_demo_answer_key.json"


class DemoService:
    """
    Phase 9 End-to-End Product Demonstration Runner:
    Executes the real TrustChain AI pipeline on a synthetic document with
    known intentionally designed discrepancies and supports safe demo reset
    without touching real user records.
    """

    def get_answer_key(self) -> dict[str, Any]:
        if DEMO_KEY_PATH.exists():
            return json.loads(DEMO_KEY_PATH.read_text(encoding="utf-8"))
        return {"dataset_label": "SYNTHETIC DEMONSTRATION DATA", "expected_issues": []}

    async def run_end_to_end_demo(
        self,
        db: Session,
        organization_id: str,
        actor_email: str,
    ) -> dict[str, Any]:
        if not DEMO_DOC_PATH.exists():
            raise FileNotFoundError(f"Demo sample missing: {DEMO_DOC_PATH}")

        content = DEMO_DOC_PATH.read_bytes()
        filename = "SYNTHETIC_DEMO_acme_q4_2026_report.txt"
        safe_name, ext = storage_service.validate_file(filename, content)
        storage_ref = storage_service.save_document(organization_id, ext, content)
        doc_hash = hashlib.sha256(content).hexdigest()

        # 1. Create & run real single-doc Audit
        audit_id = f"AUD-DEMO-{uuid.uuid4().hex[:6].upper()}"
        audit = Audit(
            id=audit_id,
            organization_id=organization_id,
            document_filename=safe_name,
            file_type=ext,
            file_size=len(content),
            file_path=storage_ref,
            document_hash=doc_hash,
            processing_status="queued",
            analysis_mode="heuristic_fallback",
            document_metadata={"is_synthetic_demo": True, "label": "Synthetic Demonstration Data"},
        )
        db.add(audit)
        db.commit()
        initialize_audit_stages(db, audit_id)
        decision_trace_service.record_event(
            db, audit_id, "demo_document_uploaded",
            f"{DEMO_TAG} Uploaded {safe_name} for end-to-end demonstration", actor=actor_email,
        )

        await audit_pipeline_service.run_pipeline(audit_id)
        db.expire_all()
        audit = db.query(Audit).filter(Audit.id == audit_id).first()

        # 2. Automatic domain classification
        dc = domain_classifier.classify_audit(db, organization_id, audit)

        # 3. Create & run real Multi-Document Investigation workspace
        inv = investigation_service.create_investigation(
            db,
            name=f"{DEMO_TAG} ACME Q4 2026 Audit Investigation",
            description="Synthetic demonstration workflow covering ingestion, domain classification, evidence verification, risk review, and PDF reporting.",
            organization_id=organization_id,
        )
        inv.summary_data = {"is_synthetic_demo": True}
        db.add(
            InvestigationDocument(
                id=f"INVDOC-{uuid.uuid4().hex[:8].upper()}",
                investigation_id=inv.id,
                audit_id=audit_id,
                document_role="Primary Synthetic Demo Report",
            )
        )
        db.commit()

        await investigation_service.run_investigation_pipeline(inv.id)
        await run_selected_engines(db, organization_id, inv.id, [audit], dc.detected_domains or ["financial"])
        db.expire_all()
        inv = db.query(Investigation).filter(Investigation.id == inv.id).first()

        # 4. Verify risk summary & PDF generation work cleanly
        risks = risk_review_service.get_risk_summary(db, inv.id)
        pdf_bytes = pdf_report_service.generate_audit_pdf(db, audit)

        return {
            "label": "SYNTHETIC DEMONSTRATION DATA",
            "audit_id": audit.id,
            "investigation_id": inv.id,
            "detected_domains": dc.detected_domains,
            "assessment": audit.assessment,
            "claims_count": len(audit.claims),
            "evidence_count": len(audit.evidence_items),
            "issues_count": len(audit.issues),
            "missing_info_count": len(audit.missing_items),
            "risk_summary_findings": len(risks.get("prioritized_findings", [])),
            "pdf_report_bytes": len(pdf_bytes),
            "answer_key": self.get_answer_key(),
            "executed_at": datetime.now(timezone.utc).isoformat(),
        }

    def reset_demo_data(self, db: Session, organization_id: str, actor_email: str) -> dict[str, Any]:
        """Deletes ONLY synthetic demo-tagged audits & investigations in the active organization."""
        demo_audits = (
            db.query(Audit)
            .filter(Audit.organization_id == organization_id, Audit.document_filename.like("SYNTHETIC_DEMO_%"))
            .all()
        )
        demo_invs = (
            db.query(Investigation)
            .filter(Investigation.organization_id == organization_id, Investigation.name.like(f"{DEMO_TAG}%"))
            .all()
        )
        deleted_audits = 0
        paths_to_delete: list[str] = []
        deleted_invs = 0
        try:
            with integrity_service.lock_scope_for_events(db, "organization", organization_id):
                for a in demo_audits:
                    paths_to_delete.append(a.file_path)
                    db.delete(a)
                    deleted_audits += 1
                for i in demo_invs:
                    db.delete(i)
                    deleted_invs += 1
                db.flush()
                organization_event_service.record_event(
                    db,
                    organization_id,
                    "demo_data_reset",
                    f"Removed {deleted_audits} synthetic demo audit(s) and {deleted_invs} demo investigation(s); real user data untouched.",
                    actor=actor_email,
                    details={"deleted_demo_audits": deleted_audits, "deleted_demo_investigations": deleted_invs},
                    commit=False,
                )
                db.commit()
        except Exception:
            db.rollback()
            raise
        for fp in paths_to_delete:
            storage_service.delete_document(fp)
        return {
            "reset": True,
            "deleted_demo_audits": deleted_audits,
            "deleted_demo_investigations": deleted_invs,
            "real_user_data_preserved": True,
        }


demo_service = DemoService()
