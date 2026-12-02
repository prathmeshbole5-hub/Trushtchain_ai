import difflib
import re
import uuid
from typing import Any
from sqlalchemy.orm import Session
from app.models.audit import Audit, Claim
from app.models.domain import (
    ContractObligation,
    KnowledgeEntity,
    KnowledgeRelationship,
)


class KnowledgeGraphService:
    """
    Extracts entities (Organization, Person, FinancialValue, Date, Regulation,
    Claim, Document) across documents in an investigation and links them.
    Uncertain similar names are preserved as separate nodes with 'possible_match'
    edges rather than being silently merged.
    """

    @staticmethod
    def _normalize(name: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", name.lower())).strip()

    def build_for_investigation(
        self,
        db: Session,
        organization_id: str,
        investigation_id: str,
        audits: list[Audit],
    ) -> dict[str, Any]:
        db.query(KnowledgeRelationship).filter(
            KnowledgeRelationship.investigation_id == investigation_id,
            KnowledgeRelationship.organization_id == organization_id,
        ).delete()
        db.query(KnowledgeEntity).filter(
            KnowledgeEntity.investigation_id == investigation_id,
            KnowledgeEntity.organization_id == organization_id,
        ).delete()

        entities_by_key: dict[tuple[str, str], KnowledgeEntity] = {}
        all_entities: list[KnowledgeEntity] = []
        relationships: list[KnowledgeRelationship] = []

        def get_or_create(etype: str, name: str, doc_name: str, meta: dict | None = None) -> KnowledgeEntity:
            norm = self._normalize(name)
            key = (etype, norm)
            if key in entities_by_key:
                ent = entities_by_key[key]
                docs = list(ent.source_documents or [])
                if doc_name not in docs:
                    docs.append(doc_name)
                    ent.source_documents = docs
                return ent
            ent = KnowledgeEntity(
                id=f"ENT-{uuid.uuid4().hex[:8].upper()}",
                organization_id=organization_id,
                investigation_id=investigation_id,
                entity_type=etype,
                name=name[:240],
                normalized_name=norm[:240],
                source_documents=[doc_name],
                metadata_json=meta or {},
            )
            db.add(ent)
            entities_by_key[key] = ent
            all_entities.append(ent)
            return ent

        def add_rel(src_id: str, tgt_id: str, rtype: str, conf: float = 1.0, possible_match: bool = False, ref: str = ""):
            rel = KnowledgeRelationship(
                id=str(uuid.uuid4()),
                organization_id=organization_id,
                investigation_id=investigation_id,
                source_entity_id=src_id,
                target_entity_id=tgt_id,
                relationship_type=rtype,
                confidence=conf,
                is_possible_match=possible_match,
                evidence_reference=ref[:240],
            )
            db.add(rel)
            relationships.append(rel)

        for audit in audits:
            doc_ent = get_or_create("Document", audit.document_filename, audit.document_filename, {"audit_id": audit.id})
            claims = db.query(Claim).filter(Claim.audit_id == audit.id).all()
            for c in claims:
                c_ent = get_or_create("Claim", f"{c.claim_code}: {c.text[:70]}", audit.document_filename, {"page": c.page_number})
                add_rel(c_ent.id, doc_ent.id, "Mentioned in", 1.0, False, f"p.{c.page_number or '?'}")

                for org_name in c.entities or []:
                    etype = "Regulation" if any(k in org_name.upper() for k in ("ISO", "GDPR", "SOC")) else "Organization"
                    o_ent = get_or_create(etype, org_name, audit.document_filename)
                    add_rel(c_ent.id, o_ent.id, "Related to", 0.85, False, c.claim_code)

                for nv in (c.numerical_values or [])[:2]:
                    f_ent = get_or_create("FinancialValue", str(nv.get("raw")), audit.document_filename)
                    add_rel(c_ent.id, f_ent.id, "Cites", 1.0, False, c.claim_code)

                for dt in (c.dates or [])[:2]:
                    d_ent = get_or_create("Date", dt, audit.document_filename)
                    add_rel(c_ent.id, d_ent.id, "Valid during", 0.9, False, c.claim_code)

            obligations = db.query(ContractObligation).filter(ContractObligation.audit_id == audit.id).all()
            for ob in obligations:
                ob_ent = get_or_create("Obligation", ob.description[:80], audit.document_filename)
                p_ent = get_or_create("Organization", ob.responsible_party, audit.document_filename)
                add_rel(p_ent.id, ob_ent.id, "Obligated to", 0.95, False, ob.source_clause)

        # Entity resolution: add 'possible_match' for similar Organization names without merging
        org_ents = [e for e in all_entities if e.entity_type == "Organization"]
        for i in range(len(org_ents)):
            for j in range(i + 1, len(org_ents)):
                e1, e2 = org_ents[i], org_ents[j]
                if e1.normalized_name == e2.normalized_name:
                    continue
                ratio = difflib.SequenceMatcher(None, e1.normalized_name, e2.normalized_name).ratio()
                if ratio >= 0.78:
                    add_rel(e1.id, e2.id, "Possible match", round(ratio, 2), True, "Name similarity")

        db.commit()
        return {
            "investigation_id": investigation_id,
            "entities_count": len(all_entities),
            "relationships_count": len(relationships),
        }


knowledge_graph_service = KnowledgeGraphService()
