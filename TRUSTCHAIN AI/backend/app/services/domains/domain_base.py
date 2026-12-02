from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any
from sqlalchemy.orm import Session
from app.models.audit import Audit


@dataclass
class DomainAnalysisOutput:
    engine_name: str
    domain_key: str
    findings_count: int
    summary: dict[str, Any] = field(default_factory=dict)
    findings: list[dict[str, Any]] = field(default_factory=list)


class DomainEngineBase(ABC):
    """Common interface for all TrustChain AI specialized domain engines."""

    domain_key: str = "general"
    engine_name: str = "BaseDomainEngine"
    description: str = ""
    supported_document_types: list[str] = []

    @abstractmethod
    async def analyze(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        audits: list[Audit],
    ) -> DomainAnalysisOutput:
        raise NotImplementedError
