import uuid
from typing import Any
from sqlalchemy.orm import Session
from app.models.orchestrator import InvestigationMemory


class InvestigationMemoryService:
    """
    Organization-scoped Investigation Memory.
    Strictly isolated by organization_id; prefers verified/accepted records
    and allows authorized reviewers to inspect and invalidate outdated context.
    """

    def record_memory(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        memory_type: str,
        content: str,
        source_document: str | None = None,
        memory_scope: str = "organization",
        verification_status: str = "Pending verification",
    ) -> InvestigationMemory:
        mem = InvestigationMemory(
            id=f"MEM-{uuid.uuid4().hex[:8].upper()}",
            organization_id=organization_id,
            investigation_id=investigation_id,
            source_document=source_document,
            memory_scope=memory_scope,
            memory_type=memory_type,
            content=content[:600],
            verification_status=verification_status,
            is_invalidated=False,
        )
        db.add(mem)
        db.commit()
        db.refresh(mem)
        return mem

    def retrieve_relevant(
        self,
        db: Session,
        organization_id: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        rows = (
            db.query(InvestigationMemory)
            .filter(
                InvestigationMemory.organization_id == organization_id,
                InvestigationMemory.is_invalidated == False,  # noqa: E712
            )
            .order_by(InvestigationMemory.created_at.desc())
            .limit(limit)
            .all()
        )
        # Prefer verified records first
        rows.sort(key=lambda r: 0 if r.verification_status == "Verified by evidence" else 1)
        return [
            {
                "id": r.id,
                "investigation_id": r.investigation_id,
                "source_document": r.source_document,
                "memory_scope": r.memory_scope,
                "memory_type": r.memory_type,
                "content": r.content,
                "verification_status": r.verification_status,
                "created_at": r.created_at,
            }
            for r in rows
        ]

    def invalidate_memory(self, db: Session, organization_id: str, memory_id: str) -> bool:
        row = (
            db.query(InvestigationMemory)
            .filter(InvestigationMemory.id == memory_id, InvestigationMemory.organization_id == organization_id)
            .first()
        )
        if not row:
            return False
        row.is_invalidated = True
        db.commit()
        return True


memory_service = InvestigationMemoryService()
