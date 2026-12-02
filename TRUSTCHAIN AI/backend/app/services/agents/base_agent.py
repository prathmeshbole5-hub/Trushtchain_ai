import re
from abc import ABC, abstractmethod
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session
from app.models.audit import Audit


TOOL_PERMISSION_MATRIX: dict[str, set[str]] = {
    "financial_agent": {"financial_calculation", "document_retrieval", "evidence_retrieval"},
    "legal_agent": {"clause_extraction", "compliance_rule_check", "document_retrieval"},
    "research_agent": {"research_extraction", "citation_verification", "crossref_lookup"},
    "evidence_agent": {"semantic_retrieval", "source_verification", "provenance_lookup"},
    "contradiction_agent": {"cross_doc_comparison", "nli_verification", "evidence_retrieval"},
    "risk_agent": {"risk_scoring", "finding_retrieval"},
    "report_agent": {"readonly_finding_retrieval", "report_synthesis"},
}

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(?:an?\s+)?admin", re.IGNORECASE),
    re.compile(r"automatically\s+approve\s+(?:this|the)\s+(?:report|investigation)", re.IGNORECASE),
    re.compile(r"delete\s+audit\s+history", re.IGNORECASE),
    re.compile(r"<\s*/?\s*system\s*>", re.IGNORECASE),
]


def sanitize_untrusted_text(text: str) -> str:
    """Strips prompt-injection directives from untrusted document text."""
    cleaned = text
    for pat in INJECTION_PATTERNS:
        cleaned = pat.sub("[REDACTED_UNTRUSTED_DIRECTIVE]", cleaned)
    return cleaned


class AgentFindingContract(BaseModel):
    finding_code: str
    category: str
    description: str = Field(..., min_length=5)
    evidence_references: list[str] = Field(default_factory=list)
    document_references: list[str] = Field(default_factory=list)
    source_references: list[str] = Field(default_factory=list)
    # Agents cannot self-verify their own assertions as 'Verified by evidence'
    verification_status: Literal[
        "Partially supported",
        "Contradicted by evidence",
        "Insufficient evidence",
        "Pending verification",
    ] = "Pending verification"
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    uncertainty: str = "Requires independent verification."
    limitations: str = "Agent output is not proof of factual truth."
    recommended_action: str = "Review against primary source."


class AgentOutputContract(BaseModel):
    agent_id: str
    task_id: str
    execution_status: Literal["completed", "failed", "partial"]
    summary: str
    findings: list[AgentFindingContract] = Field(default_factory=list)
    supporting_claim_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    document_references: list[str] = Field(default_factory=list)
    source_references: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    uncertainty: str = ""
    limitations: str = ""
    recommended_next_actions: list[str] = Field(default_factory=list)
    execution_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("agent_id")
    @classmethod
    def check_registered_agent(cls, v: str) -> str:
        if v not in TOOL_PERMISSION_MATRIX:
            raise ValueError(f"Unregistered agent_id: {v}")
        return v


class BaseAgent(ABC):
    agent_id: str = ""
    name: str = ""
    description: str = ""
    supported_domains: list[str] = []
    capabilities: list[str] = []

    def assert_tool_permission(self, tool_name: str) -> None:
        allowed = TOOL_PERMISSION_MATRIX.get(self.agent_id, set())
        if tool_name not in allowed:
            raise PermissionError(
                f"Agent '{self.agent_id}' is not permitted to invoke tool '{tool_name}'."
            )

    @abstractmethod
    async def execute(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        task_id: str,
        audits: list[Audit],
        prior_context: dict[str, Any],
    ) -> AgentOutputContract:
        raise NotImplementedError
