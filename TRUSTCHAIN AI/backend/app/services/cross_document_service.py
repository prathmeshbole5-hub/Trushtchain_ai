import re
from typing import Any
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy.orm import Session
from app.models.audit import Audit, Claim, DocumentChunk, MissingInformation, Source
from app.models.investigation import Investigation, InvestigationDocument, InvestigationFinding
from app.schemas.audit import EvidenceGraphOut, GraphEdgeOut, GraphNodeOut
from app.services.document_service import ExtractedChunk
from app.services.nli_verification_service import nli_verification_service
from app.services.risk_review_service import risk_review_service
from app.services.semantic_retrieval_service import semantic_retrieval_service
from app.services.claim_extraction_service import ExtractedClaimData


UNIT_MULTIPLIERS = {
    "thousand": 1e3,
    "k": 1e3,
    "lakh": 1e5,
    "lakhs": 1e5,
    "million": 1e6,
    "m": 1e6,
    "crore": 1e7,
    "crores": 1e7,
    "billion": 1e9,
    "bn": 1e9,
}

STOP_WORDS = {
    "the", "a", "an", "is", "are", "was", "were", "will", "be", "to", "of", "in",
    "for", "on", "with", "at", "by", "from", "as", "and", "or", "that", "this",
    "total", "estimated", "projected", "annual", "yearly", "report", "document",
}


class CrossDocumentService:
    """
    Performs cross-document claim comparison, unit-normalized numerical checks,
    cross-document semantic+NLI evidence matching, missing info checks, and
    multi-document evidence graph construction.
    """

    @staticmethod
    def _normalize_number(num_obj: dict[str, Any]) -> tuple[float | None, str]:
        val = num_obj.get("value")
        if val is None:
            return None, ""
        unit = (num_obj.get("unit") or "").lower().strip()
        cur = (num_obj.get("currency") or "").lower().strip()
        if unit in UNIT_MULTIPLIERS:
            return float(val) * UNIT_MULTIPLIERS[unit], cur or "amount"
        return float(val), f"{cur}:{unit}".strip(":")

    @staticmethod
    def _shared_tokens(t1: str, t2: str) -> list[str]:
        w1 = {w for w in re.findall(r"[a-z]{3,}", t1.lower()) if w not in STOP_WORDS}
        w2 = {w for w in re.findall(r"[a-z]{3,}", t2.lower()) if w not in STOP_WORDS}
        return sorted(w1.intersection(w2))

    async def analyze_cross_document(
        self,
        db: Session,
        investigation_id: str,
        doc_records: list[tuple[InvestigationDocument, Audit]],
    ) -> list[dict[str, Any]]:
        """
        Compares claims, numbers, evidence, and references across all documents
        in an investigation. Returns list of finding dicts to persist.
        """
        all_claims: list[tuple[Audit, Claim]] = []
        all_chunks: list[tuple[Audit, DocumentChunk]] = []
        all_sources: list[tuple[Audit, Source]] = []

        for _, audit in doc_records:
            for c in db.query(Claim).filter(Claim.audit_id == audit.id).all():
                all_claims.append((audit, c))
            for ch in db.query(DocumentChunk).filter(DocumentChunk.audit_id == audit.id).all():
                all_chunks.append((audit, ch))
            for s in db.query(Source).filter(Source.audit_id == audit.id).all():
                all_sources.append((audit, s))

        findings: list[dict[str, Any]] = []
        counter = 1

        # 1. Cross-document claim & numerical contradiction detection
        if len(all_claims) >= 2:
            texts = [c.text for _, c in all_claims]
            vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2))
            try:
                sim_mat = cosine_similarity(vec.fit_transform(texts))
            except ValueError:
                sim_mat = None

            seen_pairs: set[tuple[str, str]] = set()
            for i in range(len(all_claims)):
                for j in range(i + 1, len(all_claims)):
                    a1, c1 = all_claims[i]
                    a2, c2 = all_claims[j]
                    if a1.id == a2.id:
                        continue  # same document handled by single-doc pipeline
                    pair_key = (min(c1.id, c2.id), max(c1.id, c2.id))
                    if pair_key in seen_pairs:
                        continue

                    sim = float(sim_mat[i, j]) if sim_mat is not None else 0.0
                    shared = self._shared_tokens(c1.text, c2.text)
                    if sim < 0.20 and len(shared) < 2:
                        continue

                    # Skip comparison if explicit different years/quarters
                    if c1.dates and c2.dates and set(c1.dates) != set(c2.dates):
                        continue

                    conflict = self._find_normalized_conflict(c1.numerical_values or [], c2.numerical_values or [])
                    if conflict:
                        seen_pairs.add(pair_key)
                        is_fin = c1.category in ("Financial", "Compliance") or c2.category in ("Financial", "Compliance")
                        score, r_cat, r_rat = risk_review_service.score_finding(
                            "cross_doc_contradiction",
                            is_financial_or_compliance=is_fin,
                            evidence_weakness=70.0,
                            uncertainty=65.0,
                        )
                        findings.append(
                            {
                                "finding_code": f"INV-FND-{counter:03d}",
                                "finding_type": "cross_doc_contradiction",
                                "title": f"Cross-document discrepancy on {', '.join(shared[:3]) or c1.category.lower()}",
                                "description": (
                                    f"{a1.document_filename} (p.{c1.page_number or '?'}) states '{conflict['v1']}' "
                                    f"whereas {a2.document_filename} (p.{c2.page_number or '?'}) states '{conflict['v2']}'."
                                ),
                                "explanation": (
                                    f"Normalized unit comparison across {a1.document_filename} and {a2.document_filename} "
                                    f"detected conflicting figures on shared subject terms ({', '.join(shared[:4])})."
                                ),
                                "related_documents": [a1.document_filename, a2.document_filename],
                                "related_claims": [c1.claim_code, c2.claim_code],
                                "page_references": [
                                    {"document": a1.document_filename, "audit_id": a1.id, "page": c1.page_number},
                                    {"document": a2.document_filename, "audit_id": a2.id, "page": c2.page_number},
                                ],
                                "conflicting_values": [
                                    {"document": a1.document_filename, "claim_code": c1.claim_code, "page": c1.page_number, "value": conflict["v1"], "excerpt": c1.text},
                                    {"document": a2.document_filename, "claim_code": c2.claim_code, "page": c2.page_number, "value": conflict["v2"], "excerpt": c2.text},
                                ],
                                "risk_score": score,
                                "risk_category": r_cat,
                                "risk_rationale": r_rat,
                            }
                        )
                        counter += 1

        # 2. Cross-document evidence matching (evidence in doc B supporting/challenging/neutral vs claim in doc A)
        supported_claim_ids: set[str] = set()
        if all_claims and len(doc_records) >= 2:
            ext_chunks = [
                ExtractedChunk(
                    chunk_index=ch.chunk_index,
                    page_number=ch.page_number,
                    section_title=a.id,  # temporarily tag audit_id
                    text=ch.text,
                    char_count=ch.char_count,
                )
                for a, ch in all_chunks
            ]
            audit_name_by_id = {a.id: a.document_filename for _, a in doc_records}

            sample_claims = all_claims[:120]
            retrieved = semantic_retrieval_service.retrieve_for_claims(
                claim_texts=[c.text for _, c in sample_claims],
                chunks=ext_chunks,
                top_k=min(max(len(doc_records) * 2, 4), 10),
                min_hybrid_score=0.18,
            )

            neutral_emitted = 0
            for (claim_audit, claim), cands in zip(sample_claims, retrieved):
                seen_target_docs: set[str] = set()
                claim_matched_strong = False
                best_neutral: tuple[str, str, Any, Any] | None = None

                for cand in cands:
                    ev_audit_id = cand.chunk.section_title
                    if not ev_audit_id or ev_audit_id == claim_audit.id:
                        continue  # only cross-document matches here
                    if ev_audit_id in seen_target_docs:
                        continue
                    ev_doc_name = audit_name_by_id.get(ev_audit_id, "Other Document")
                    nli = await nli_verification_service.classify(
                        claim=ExtractedClaimData(
                            claim_code=claim.claim_code,
                            text=claim.text,
                            category=claim.category,
                            page_number=claim.page_number,
                            original_context=claim.original_context or claim.text,
                            numerical_values=claim.numerical_values or [],
                        ),
                        chunk=cand.chunk,
                        hybrid_score=cand.hybrid_score,
                    )
                    if nli.label in ("Entailment", "Contradiction"):
                        seen_target_docs.add(ev_audit_id)
                        claim_matched_strong = True
                        if nli.label == "Entailment":
                            supported_claim_ids.add(claim.id)
                        ftype = "cross_doc_contradiction" if nli.label == "Contradiction" else "cross_doc_evidence"
                        score, r_cat, r_rat = risk_review_service.score_finding(
                            ftype,
                            is_financial_or_compliance=claim.category in ("Financial", "Compliance"),
                            evidence_weakness=30.0 if nli.label == "Entailment" else 75.0,
                            uncertainty=40.0,
                        )
                        findings.append(
                            {
                                "finding_code": f"INV-FND-{counter:03d}",
                                "finding_type": ftype,
                                "title": f"Cross-doc {nli.label}: {claim.claim_code} ({claim_audit.document_filename}) vs {ev_doc_name}",
                                "description": (
                                    f"Evidence in {ev_doc_name} (p.{cand.chunk.page_number or '?'}) has NLI={nli.label} "
                                    f"relative to {claim.claim_code} in {claim_audit.document_filename} (p.{claim.page_number or '?'})."
                                ),
                                "explanation": nli.rationale,
                                "related_documents": [claim_audit.document_filename, ev_doc_name],
                                "related_claims": [claim.claim_code],
                                "page_references": [
                                    {"document": claim_audit.document_filename, "audit_id": claim_audit.id, "page": claim.page_number},
                                    {"document": ev_doc_name, "audit_id": ev_audit_id, "page": cand.chunk.page_number},
                                ],
                                "conflicting_values": [],
                                "risk_score": score,
                                "risk_category": r_cat,
                                "risk_rationale": r_rat,
                            }
                        )
                        counter += 1
                    elif nli.label == "Neutral" and cand.hybrid_score >= 0.22 and best_neutral is None:
                        best_neutral = (ev_audit_id, ev_doc_name, cand, nli)

                if not claim_matched_strong and best_neutral is not None and neutral_emitted < 12:
                    ev_audit_id, ev_doc_name, cand, nli = best_neutral
                    score, r_cat, r_rat = risk_review_service.score_finding(
                        "cross_doc_neutral",
                        is_financial_or_compliance=claim.category in ("Financial", "Compliance"),
                        evidence_weakness=55.0,
                        uncertainty=60.0,
                    )
                    findings.append(
                        {
                            "finding_code": f"INV-FND-{counter:03d}",
                            "finding_type": "cross_doc_neutral",
                            "title": f"Neutral cross-doc context: {claim.claim_code} ({claim_audit.document_filename}) in {ev_doc_name}",
                            "description": (
                                f"Topically related passage in {ev_doc_name} (p.{cand.chunk.page_number or '?'}, "
                                f"hybrid={cand.hybrid_score:.2f}) returned NLI=Neutral relative to {claim.claim_code}."
                            ),
                            "explanation": nli.rationale,
                            "related_documents": [claim_audit.document_filename, ev_doc_name],
                            "related_claims": [claim.claim_code],
                            "page_references": [
                                {"document": claim_audit.document_filename, "audit_id": claim_audit.id, "page": claim.page_number},
                                {"document": ev_doc_name, "audit_id": ev_audit_id, "page": cand.chunk.page_number},
                            ],
                            "conflicting_values": [],
                            "risk_score": score,
                            "risk_category": r_cat,
                            "risk_rationale": r_rat,
                        }
                    )
                    neutral_emitted += 1
                    counter += 1

        # 3. Cross-document missing information & unresolved single-doc gaps
        combined_text = " ".join(ch.text.lower() for _, ch in all_chunks)
        for keyword, label, why in [
            ("methodology", "Collection-wide Methodology", "No document in the collection explains the measurement or calculation methodology."),
            ("validated", "Independent Validation / Sign-Off", "No document in the collection contains independent QA or audit sign-off."),
        ]:
            if keyword not in combined_text:
                score, r_cat, r_rat = risk_review_service.score_finding(
                    "cross_doc_missing_info",
                    is_financial_or_compliance=True,
                    evidence_weakness=80.0,
                    uncertainty=70.0,
                )
                findings.append(
                    {
                        "finding_code": f"INV-FND-{counter:03d}",
                        "finding_type": "cross_doc_missing_info",
                        "title": f"Missing across entire investigation: {label}",
                        "description": f"{label} was not located in any of the {len(doc_records)} uploaded documents.",
                        "explanation": why,
                        "related_documents": [a.document_filename for _, a in doc_records],
                        "related_claims": [],
                        "page_references": [],
                        "conflicting_values": [],
                        "risk_score": score,
                        "risk_category": r_cat,
                        "risk_rationale": r_rat,
                    }
                )
                counter += 1

        audit_ids_all = [a.id for _, a in doc_records]
        if audit_ids_all:
            audit_map = {a.id: a for _, a in doc_records}
            seen_gap_titles: set[str] = set()
            doc_gaps = (
                db.query(MissingInformation)
                .filter(MissingInformation.audit_id.in_(audit_ids_all))
                .all()
            )
            for gap in doc_gaps:
                if gap.priority not in ("high", "critical"):
                    continue
                norm_title = gap.title.strip().lower()
                if norm_title in seen_gap_titles:
                    continue
                seen_gap_titles.add(norm_title)
                src_audit = audit_map.get(gap.audit_id)
                doc_name = src_audit.document_filename if src_audit else gap.audit_id
                score, r_cat, r_rat = risk_review_service.score_finding(
                    "cross_doc_missing_info",
                    is_financial_or_compliance=gap.category in ("Financial", "Compliance"),
                    evidence_weakness=75.0,
                    uncertainty=68.0,
                )
                findings.append(
                    {
                        "finding_code": f"INV-FND-{counter:03d}",
                        "finding_type": "cross_doc_missing_info",
                        "title": f"Information gap ({doc_name}): {gap.title}",
                        "description": gap.description,
                        "explanation": gap.why_it_matters,
                        "related_documents": [doc_name],
                        "related_claims": gap.related_claims or [],
                        "page_references": [
                            {"document": doc_name, "audit_id": gap.audit_id, "page": None}
                        ],
                        "conflicting_values": [],
                        "risk_score": score,
                        "risk_category": r_cat,
                        "risk_rationale": r_rat,
                    }
                )
                counter += 1
                if len(seen_gap_titles) >= 8:
                    break

        # 4. Unsupported claims across the entire investigation collection
        unsupported_emitted = 0
        for claim_audit, claim in all_claims:
            if claim.id in supported_claim_ids:
                continue
            if claim.status not in ("Unverified", "Insufficient evidence"):
                continue
            score, r_cat, r_rat = risk_review_service.score_finding(
                "unsupported_claim",
                is_financial_or_compliance=claim.category in ("Financial", "Compliance"),
                evidence_weakness=85.0,
                uncertainty=75.0,
            )
            findings.append(
                {
                    "finding_code": f"INV-FND-{counter:03d}",
                    "finding_type": "unsupported_claim",
                    "title": f"Unsupported {claim.category.lower()} claim: {claim.claim_code} ({claim_audit.document_filename})",
                    "description": f"Claim {claim.claim_code} remains unsupported across all {len(doc_records)} document(s): \"{claim.text[:220]}\"",
                    "explanation": "Neither single-document verification nor cross-document retrieval located entailing supporting evidence.",
                    "related_documents": [claim_audit.document_filename],
                    "related_claims": [claim.claim_code],
                    "page_references": [
                        {"document": claim_audit.document_filename, "audit_id": claim_audit.id, "page": claim.page_number}
                    ],
                    "conflicting_values": [],
                    "risk_score": score,
                    "risk_category": r_cat,
                    "risk_rationale": r_rat,
                }
            )
            counter += 1
            unsupported_emitted += 1
            if unsupported_emitted >= 12:
                break

        return findings

    def _find_normalized_conflict(self, nums1: list[dict], nums2: list[dict]) -> dict[str, str] | None:
        for n1 in nums1:
            v1, u1 = self._normalize_number(n1)
            if v1 is None:
                continue
            for n2 in nums2:
                v2, u2 = self._normalize_number(n2)
                if v2 is None:
                    continue
                if u1 == u2 and abs(v1 - v2) > 1e-4:
                    return {"v1": str(n1.get("raw", v1)), "v2": str(n2.get("raw", v2))}
        return None

    def build_investigation_graph(self, db: Session, investigation: Investigation) -> EvidenceGraphOut:
        doc_links = (
            db.query(InvestigationDocument)
            .filter(InvestigationDocument.investigation_id == investigation.id)
            .all()
        )
        findings = (
            db.query(InvestigationFinding)
            .filter(InvestigationFinding.investigation_id == investigation.id)
            .all()
        )

        nodes: list[GraphNodeOut] = []
        edges: list[GraphEdgeOut] = []

        inv_node_id = f"inv-{investigation.id}"
        nodes.append(
            GraphNodeOut(
                id=inv_node_id,
                node_type="report",
                label=investigation.name,
                subtitle=f"Investigation • {len(doc_links)} document(s)",
                data={"investigation_id": investigation.id},
            )
        )

        claim_node_by_code: dict[str, str] = {}
        for link in doc_links:
            audit = db.query(Audit).filter(Audit.id == link.audit_id).first()
            if not audit:
                continue
            doc_node_id = f"doc-{audit.id}"
            nodes.append(
                GraphNodeOut(
                    id=doc_node_id,
                    node_type="source",
                    label=audit.document_filename,
                    subtitle=f"{link.document_role} • {audit.page_count or '?'} pages",
                    data={"audit_id": audit.id, "filename": audit.document_filename},
                )
            )
            edges.append(
                GraphEdgeOut(
                    id=f"e-inv-doc-{audit.id}",
                    source=inv_node_id,
                    target=doc_node_id,
                    relationship="contains",
                    label="includes",
                    edge_type="contains",
                )
            )

            claims = db.query(Claim).filter(Claim.audit_id == audit.id).limit(8).all()
            for c in claims:
                c_node_id = f"claim-{c.id}"
                claim_node_by_code[c.claim_code] = c_node_id
                nodes.append(
                    GraphNodeOut(
                        id=c_node_id,
                        node_type="claim",
                        label=f"{c.claim_code} ({audit.document_filename[:18]})",
                        subtitle=c.text[:80],
                        data={
                            "claim_code": c.claim_code,
                            "category": c.category,
                            "page_number": c.page_number,
                            "full_text": c.text,
                        },
                    )
                )
                edges.append(
                    GraphEdgeOut(
                        id=f"e-doc-clm-{c.id}",
                        source=doc_node_id,
                        target=c_node_id,
                        relationship="contains",
                        label=f"p.{c.page_number or '?'}",
                        edge_type="contains",
                    )
                )

        for f in findings:
            ntype = (
                "contradiction"
                if f.finding_type == "cross_doc_contradiction"
                else "missing_info"
                if f.finding_type in ("cross_doc_missing_info", "unsupported_claim")
                else "evidence"
            )
            f_node_id = f"finding-{f.id}"
            nodes.append(
                GraphNodeOut(
                    id=f_node_id,
                    node_type=ntype,
                    label=f"{f.finding_code} ({f.risk_category})",
                    subtitle=f.title,
                    data={"description": f.description, "risk_score": f.risk_score},
                )
            )
            linked = False
            for code in f.related_claims or []:
                c_nid = claim_node_by_code.get(code)
                if c_nid:
                    edges.append(
                        GraphEdgeOut(
                            id=f"e-fnd-{f.id}-{code}",
                            source=f_node_id,
                            target=c_nid,
                            relationship=f.finding_type,
                            label=f.risk_category,
                            edge_type="contradicts" if ntype == "contradiction" else "supports",
                        )
                    )
                    linked = True
            if not linked:
                edges.append(
                    GraphEdgeOut(
                        id=f"e-fnd-inv-{f.id}",
                        source=inv_node_id,
                        target=f_node_id,
                        relationship=f.finding_type,
                        label=f.risk_category,
                        edge_type="missing",
                    )
                )

        ass_node_id = f"ass-{investigation.id}"
        nodes.append(
            GraphNodeOut(
                id=ass_node_id,
                node_type="assessment",
                label=investigation.assessment or "Pending Assessment",
                subtitle=f"Approval: {investigation.approval_status}",
                data={"assessment": investigation.assessment},
            )
        )
        edges.append(
            GraphEdgeOut(
                id=f"e-inv-ass-{investigation.id}",
                source=inv_node_id,
                target=ass_node_id,
                relationship="contributes_to",
                label="assessment",
                edge_type="contributes",
            )
        )

        return EvidenceGraphOut(
            audit_id=investigation.id,
            nodes=nodes,
            edges=edges,
            stats={"total_nodes": len(nodes), "total_edges": len(edges)},
        )


cross_document_service = CrossDocumentService()
