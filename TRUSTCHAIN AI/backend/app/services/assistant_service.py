import uuid
from typing import Any, Optional
from sqlalchemy.orm import Session
from app.core.llm_provider import llm_provider
from app.models.audit import Audit, AuditIssue, Claim, DocumentChunk, MissingInformation
from app.models.investigation import (
    ChatConversation,
    ChatMessage,
    InvestigationDocument,
    InvestigationFinding,
)
from app.services.document_service import ExtractedChunk
from app.services.semantic_retrieval_service import semantic_retrieval_service


class AssistantService:
    """
    TrustChain Audit Assistant:
    Grounded conversational RAG assistant for single audits or multi-document investigations.
    Reuses SemanticRetrievalService and LLMProvider, returning clickable citations
    and explicitly stating when evidence is insufficient.
    """

    def get_or_create_conversation(
        self,
        db: Session,
        scope_type: str,
        scope_id: str,
    ) -> ChatConversation:
        conv = (
            db.query(ChatConversation)
            .filter(ChatConversation.scope_type == scope_type, ChatConversation.scope_id == scope_id)
            .first()
        )
        if not conv:
            conv = ChatConversation(
                id=str(uuid.uuid4()),
                scope_type=scope_type,
                scope_id=scope_id,
                title=f"TrustChain Assistant — {scope_id}",
            )
            db.add(conv)
            db.commit()
            db.refresh(conv)
        return conv

    def clear_conversation(self, db: Session, scope_type: str, scope_id: str) -> None:
        conv = (
            db.query(ChatConversation)
            .filter(ChatConversation.scope_type == scope_type, ChatConversation.scope_id == scope_id)
            .first()
        )
        if conv:
            db.query(ChatMessage).filter(ChatMessage.conversation_id == conv.id).delete()
            db.commit()

    async def ask(
        self,
        db: Session,
        scope_type: str,
        scope_id: str,
        question: str,
        audit_id_filter: Optional[str] = None,
    ) -> ChatConversation:
        conv = self.get_or_create_conversation(db, scope_type, scope_id)

        user_msg = ChatMessage(
            id=str(uuid.uuid4()),
            conversation_id=conv.id,
            role="user",
            content=question.strip(),
            citations=[],
        )
        db.add(user_msg)
        db.commit()

        # Gather scoped audits
        audit_ids: list[str] = []
        if scope_type == "audit":
            audit_ids = [scope_id]
        else:
            links = (
                db.query(InvestigationDocument)
                .filter(InvestigationDocument.investigation_id == scope_id)
                .all()
            )
            audit_ids = [lnk.audit_id for lnk in links]
            if audit_id_filter and audit_id_filter in audit_ids:
                audit_ids = [audit_id_filter]

        audits = db.query(Audit).filter(Audit.id.in_(audit_ids)).all() if audit_ids else []
        audit_name_map = {a.id: a.document_filename for a in audits}

        chunks = (
            db.query(DocumentChunk).filter(DocumentChunk.audit_id.in_(audit_ids)).all()
            if audit_ids
            else []
        )
        claims = (
            db.query(Claim).filter(Claim.audit_id.in_(audit_ids)).all()
            if audit_ids
            else []
        )
        issues = (
            db.query(AuditIssue).filter(AuditIssue.audit_id.in_(audit_ids)).all()
            if audit_ids
            else []
        )
        missing = (
            db.query(MissingInformation).filter(MissingInformation.audit_id.in_(audit_ids)).all()
            if audit_ids
            else []
        )
        inv_findings = (
            db.query(InvestigationFinding)
            .filter(InvestigationFinding.investigation_id == scope_id)
            .all()
            if scope_type == "investigation"
            else []
        )

        # Retrieve top chunks relevant to the question
        ext_chunks = [
            ExtractedChunk(
                chunk_index=ch.chunk_index,
                page_number=ch.page_number,
                section_title=ch.audit_id,  # carry audit_id
                text=ch.text,
                char_count=ch.char_count,
            )
            for ch in chunks
        ]
        retrieved = (
            semantic_retrieval_service.retrieve_for_claims(
                claim_texts=[question],
                chunks=ext_chunks,
                top_k=5,
                min_hybrid_score=0.06,
            )[0]
            if ext_chunks
            else []
        )

        citations: list[dict[str, Any]] = []
        for cand in retrieved:
            a_id = cand.chunk.section_title or ""
            citations.append(
                {
                    "audit_id": a_id,
                    "document_name": audit_name_map.get(a_id, "Document"),
                    "page_number": cand.chunk.page_number,
                    "relevance_score": cand.hybrid_score,
                    "excerpt": cand.chunk.text[:280],
                }
            )

        answer_text, limitations = await self._synthesize_answer(
            question=question,
            citations=citations,
            claims=claims,
            issues=issues,
            missing=missing,
            inv_findings=inv_findings,
            audit_name_map=audit_name_map,
        )

        assistant_msg = ChatMessage(
            id=str(uuid.uuid4()),
            conversation_id=conv.id,
            role="assistant",
            content=answer_text,
            citations=citations,
            limitations=limitations,
        )
        db.add(assistant_msg)
        db.commit()
        db.refresh(conv)
        return conv

    async def _synthesize_answer(
        self,
        question: str,
        citations: list[dict[str, Any]],
        claims: list[Claim],
        issues: list[AuditIssue],
        missing: list[MissingInformation],
        inv_findings: list[InvestigationFinding],
        audit_name_map: dict[str, str],
    ) -> tuple[str, str]:
        if llm_provider.is_ai_available and (citations or claims or issues or inv_findings):
            ctx_parts = []
            if citations:
                ctx_parts.append(
                    "RETRIEVED EXCERPTS:\n"
                    + "\n".join(
                        f"- [{c['document_name']}, Page {c['page_number']}] {c['excerpt']}"
                        for c in citations
                    )
                )
            if claims:
                ctx_parts.append(
                    "CLAIMS:\n"
                    + "\n".join(
                        f"- [{c.claim_code} | {audit_name_map.get(c.audit_id, '')} p.{c.page_number} | {c.status}] {c.text}"
                        for c in claims[:15]
                    )
                )
            if issues or inv_findings:
                iss_lines = [f"- [{i.issue_code}] {i.title}: {i.description}" for i in issues[:8]]
                iss_lines += [f"- [{f.finding_code} | {f.risk_category}] {f.title}: {f.description}" for f in inv_findings[:8]]
                ctx_parts.append("CONTRADICTIONS & FINDINGS:\n" + "\n".join(iss_lines))
            if missing:
                ctx_parts.append(
                    "MISSING INFORMATION:\n"
                    + "\n".join(f"- [{m.gap_code}] {m.title}: {m.description}" for m in missing[:6])
                )

            system_prompt = (
                "You are TrustChain Audit Assistant. Answer the user's question strictly using the provided "
                "claims, retrieved excerpts, contradictions, and missing information. "
                "Cite document names and page numbers. If the evidence is insufficient to answer, state that clearly "
                "without inventing facts. Return JSON: {answer: string, limitations: string}."
            )
            res = await llm_provider.generate_json(
                system_prompt,
                f"QUESTION: {question}\n\n" + "\n\n".join(ctx_parts),
            )
            if res and res.get("answer"):
                return str(res["answer"]), str(
                    res.get("limitations")
                    or "Grounded strictly in analyzed document content; external verification is separate."
                )

        # Grounded heuristic synthesis fallback when no LLM API key is configured
        q_low = question.lower()
        lines: list[str] = []

        if not citations and not claims and not issues and not inv_findings:
            return (
                "There is insufficient analyzed evidence in this workspace to answer your question. "
                "Please upload and analyze at least one document first.",
                "No analyzed chunks or claims were available for retrieval.",
            )

        if any(w in q_low for w in ("issue", "conflict", "contradict", "biggest", "risk", "problem")):
            if inv_findings:
                lines.append(f"Found {len(inv_findings)} prioritized cross-document finding(s):")
                for f in inv_findings[:4]:
                    lines.append(f"• [{f.finding_code} | {f.risk_category}] {f.title}: {f.description}")
            if issues:
                lines.append(f"Found {len(issues)} internal contradiction(s):")
                for i in issues[:4]:
                    lines.append(f"• [{i.issue_code}] {i.title}: {i.description}")
            if not inv_findings and not issues:
                lines.append("No internal or cross-document contradictions were flagged in the analyzed documents.")

        if any(w in q_low for w in ("missing", "gap", "absent", "incomplete")):
            if missing:
                lines.append(f"Identified {len(missing)} information gap(s) not located in the analyzed text:")
                for m in missing[:4]:
                    lines.append(f"• [{m.gap_code}] {m.title}: {m.description}")
            else:
                lines.append("No major checklist information gaps were flagged.")

        if any(w in q_low for w in ("unverified", "review", "approve", "before approving")):
            unv = [c for c in claims if c.status in ("Unverified", "Needs review", "Contradicted by available evidence")]
            if unv:
                lines.append(f"{len(unv)} claim(s) require reviewer attention:")
                for c in unv[:4]:
                    lines.append(f"• [{c.claim_code}, {audit_name_map.get(c.audit_id, '')} p.{c.page_number or '?'}] ({c.status}): {c.text}")

        if citations and (not lines or any(w in q_low for w in ("cost", "saving", "evidence", "support", "compare", "what"))):
            lines.append("Most relevant retrieved passages:")
            for c in citations[:3]:
                lines.append(f"• [{c['document_name']}, Page {c['page_number'] or '?'}]: \"{c['excerpt']}\"")

        if not lines:
            return (
                "Insufficient evidence in the analyzed documents to directly answer that specific question.",
                "No matching claims, contradictions, or high-relevance excerpts were retrieved.",
            )

        return (
            "\n".join(lines),
            "Generated using grounded retrieval & structured findings (Heuristic Assistant mode — configure an LLM key in Settings for richer synthesis).",
        )


assistant_service = AssistantService()
