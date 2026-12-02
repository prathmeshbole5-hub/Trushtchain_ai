from sqlalchemy.orm import Session
from app.models.audit import (
    Audit,
    AuditIssue,
    Claim,
    Evidence,
    MissingInformation,
    Source,
)
from app.schemas.audit import EvidenceGraphOut, GraphEdgeOut, GraphNodeOut


class GraphService:
    """
    Constructs an interactive evidence relationship graph from persisted
    audit database records (Report, Claims, Evidence, Sources, Contradictions,
    Missing Information, and Audit Assessment).
    """

    def build_graph(self, db: Session, audit: Audit) -> EvidenceGraphOut:
        claims = db.query(Claim).filter(Claim.audit_id == audit.id).order_by(Claim.claim_code).all()
        evidence_items = db.query(Evidence).filter(Evidence.audit_id == audit.id).order_by(Evidence.evidence_code).all()
        issues = db.query(AuditIssue).filter(AuditIssue.audit_id == audit.id).order_by(AuditIssue.issue_code).all()
        missing_items = db.query(MissingInformation).filter(MissingInformation.audit_id == audit.id).order_by(MissingInformation.gap_code).all()
        sources = db.query(Source).filter(Source.audit_id == audit.id).order_by(Source.source_code).all()

        nodes: list[GraphNodeOut] = []
        edges: list[GraphEdgeOut] = []

        report_node_id = f"report-{audit.id}"
        nodes.append(
            GraphNodeOut(
                id=report_node_id,
                node_type="report",
                label=audit.document_filename,
                subtitle=f"{audit.file_type.upper()} • {audit.page_count or '?'} pages",
                data={
                    "audit_id": audit.id,
                    "filename": audit.document_filename,
                    "page_count": audit.page_count,
                    "status": audit.processing_status,
                },
            )
        )

        # Sources (if none persisted yet, synthesize primary internal document source)
        primary_source_node_id = f"source-primary-{audit.id}"
        if sources:
            for idx, src in enumerate(sources):
                s_node_id = f"source-{src.id}"
                if idx == 0:
                    primary_source_node_id = s_node_id
                nodes.append(
                    GraphNodeOut(
                        id=s_node_id,
                        node_type="source",
                        label=src.name,
                        subtitle=f"{src.category} • {src.verification_status}",
                        data={
                            "source_code": src.source_code,
                            "category": src.category,
                            "verification_status": src.verification_status,
                            "page_references": src.page_references or [],
                        },
                    )
                )
        else:
            nodes.append(
                GraphNodeOut(
                    id=primary_source_node_id,
                    node_type="source",
                    label=audit.document_filename,
                    subtitle="Internal document • Not independently verified",
                    data={
                        "source_code": "SRC-001",
                        "category": "Internal document",
                        "verification_status": "Not independently verified",
                        "page_references": list(range(1, (audit.page_count or 1) + 1)),
                    },
                )
            )

        claim_node_by_id: dict[str, str] = {}
        claim_node_by_code: dict[str, str] = {}

        for claim in claims:
            c_node_id = f"claim-{claim.id}"
            claim_node_by_id[claim.id] = c_node_id
            claim_node_by_code[claim.claim_code] = c_node_id
            short_text = claim.text if len(claim.text) <= 85 else f"{claim.text[:82]}..."
            nodes.append(
                GraphNodeOut(
                    id=c_node_id,
                    node_type="claim",
                    label=f"{claim.claim_code}: {claim.category}",
                    subtitle=short_text,
                    data={
                        "claim_id": claim.id,
                        "claim_code": claim.claim_code,
                        "category": claim.category,
                        "status": claim.status,
                        "page_number": claim.page_number,
                        "priority": claim.priority,
                        "full_text": claim.text,
                    },
                )
            )
            edges.append(
                GraphEdgeOut(
                    id=f"e-rep-{claim.id}",
                    source=report_node_id,
                    target=c_node_id,
                    relationship="contains",
                    label="contains",
                    edge_type="contains",
                )
            )
            edges.append(
                GraphEdgeOut(
                    id=f"e-src-{claim.id}",
                    source=c_node_id,
                    target=primary_source_node_id,
                    relationship="references",
                    label=f"p.{claim.page_number or '?'}",
                    edge_type="references",
                )
            )

        # Evidence nodes & edges
        for ev in evidence_items:
            ev_node_id = f"evidence-{ev.id}"
            rel = ev.relationship_type
            short_ev = ev.evidence_text if len(ev.evidence_text) <= 85 else f"{ev.evidence_text[:82]}..."
            nodes.append(
                GraphNodeOut(
                    id=ev_node_id,
                    node_type="evidence",
                    label=f"{ev.evidence_code} (p.{ev.page_number or '?'})",
                    subtitle=short_ev,
                    data={
                        "evidence_id": ev.id,
                        "evidence_code": ev.evidence_code,
                        "relationship_type": rel,
                        "similarity_score": ev.similarity_score,
                        "page_number": ev.page_number,
                        "source_document": ev.source_document,
                        "verification_status": ev.verification_status,
                        "full_text": ev.evidence_text,
                    },
                )
            )
            c_node_id = claim_node_by_id.get(ev.claim_id)
            if c_node_id:
                edge_type = (
                    "supports"
                    if rel == "Supporting"
                    else "contradicts"
                    if rel == "Contradicting"
                    else "references"
                )
                edges.append(
                    GraphEdgeOut(
                        id=f"e-ev-{ev.id}",
                        source=ev_node_id,
                        target=c_node_id,
                        relationship=rel,
                        label=rel,
                        edge_type=edge_type,
                    )
                )

        # Contradiction nodes
        for iss in issues:
            iss_node_id = f"issue-{iss.id}"
            nodes.append(
                GraphNodeOut(
                    id=iss_node_id,
                    node_type="contradiction",
                    label=f"{iss.issue_code}: {iss.issue_type}",
                    subtitle=iss.title,
                    data={
                        "issue_id": iss.id,
                        "issue_code": iss.issue_code,
                        "priority": iss.priority,
                        "page_references": iss.page_references or [],
                        "description": iss.description,
                    },
                )
            )
            for code in iss.related_claims or []:
                c_node_id = claim_node_by_code.get(code)
                if c_node_id:
                    edges.append(
                        GraphEdgeOut(
                            id=f"e-iss-{iss.id}-{code}",
                            source=iss_node_id,
                            target=c_node_id,
                            relationship="contradicts",
                            label="flags conflict",
                            edge_type="contradicts",
                        )
                    )

        # Missing information nodes
        for gap in missing_items:
            gap_node_id = f"missing-{gap.id}"
            nodes.append(
                GraphNodeOut(
                    id=gap_node_id,
                    node_type="missing_info",
                    label=f"{gap.gap_code}: {gap.category}",
                    subtitle=gap.title,
                    data={
                        "gap_id": gap.id,
                        "gap_code": gap.gap_code,
                        "priority": gap.priority,
                        "availability_note": gap.availability_note,
                        "why_it_matters": gap.why_it_matters,
                    },
                )
            )
            linked = False
            for code in (gap.related_claims or [])[:3]:
                c_node_id = claim_node_by_code.get(code)
                if c_node_id:
                    edges.append(
                        GraphEdgeOut(
                            id=f"e-gap-{gap.id}-{code}",
                            source=c_node_id,
                            target=gap_node_id,
                            relationship="has_missing_info",
                            label="missing gap",
                            edge_type="missing",
                        )
                    )
                    linked = True
            if not linked:
                edges.append(
                    GraphEdgeOut(
                        id=f"e-gap-rep-{gap.id}",
                        source=report_node_id,
                        target=gap_node_id,
                        relationship="has_missing_info",
                        label="missing gap",
                        edge_type="missing",
                    )
                )

        # Final Assessment Node
        assessment_node_id = f"assessment-{audit.id}"
        nodes.append(
            GraphNodeOut(
                id=assessment_node_id,
                node_type="assessment",
                label=audit.assessment or "Pending Assessment",
                subtitle=f"{len(claims)} claims • {len(issues)} conflicts • {len(missing_items)} gaps",
                data={
                    "assessment": audit.assessment,
                    "status": audit.processing_status,
                },
            )
        )
        for claim in claims:
            c_node_id = claim_node_by_id[claim.id]
            edges.append(
                GraphEdgeOut(
                    id=f"e-ass-{claim.id}",
                    source=c_node_id,
                    target=assessment_node_id,
                    relationship="contributes_to",
                    label="contributes",
                    edge_type="contributes",
                )
            )

        return EvidenceGraphOut(
            audit_id=audit.id,
            nodes=nodes,
            edges=edges,
            stats={
                "total_nodes": len(nodes),
                "total_edges": len(edges),
                "claims": len(claims),
                "evidence": len(evidence_items),
                "contradictions": len(issues),
                "missing_info": len(missing_items),
            },
        )


graph_service = GraphService()
