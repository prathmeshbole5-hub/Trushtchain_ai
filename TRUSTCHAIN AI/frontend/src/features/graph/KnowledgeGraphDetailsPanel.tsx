import React, { useEffect } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowRight,
  ExternalLink,
  FileText,
  GitBranch,
  Info,
  Layers,
  Tag,
  X,
} from 'lucide-react';
import { StatusBadge } from '../../components/StatusBadge';
import {
  getEntityPalette,
  KgClaimLookupItem,
  KgDocumentRecord,
  KgEntity,
  KgRelationship,
  KgSelection,
} from '../../types/knowledgeGraph';

interface KnowledgeGraphDetailsPanelProps {
  selection: KgSelection;
  documents: KgDocumentRecord[];
  entities: KgEntity[];
  relationships: KgRelationship[];
  claimsByText: Map<string, KgClaimLookupItem>;
  investigationNameById: Map<string, string>;
  onSelect: (sel: KgSelection) => void;
  onFilterByDocument: (filename: string, targetTab: 'entities' | 'relationships') => void;
}

function buildRelationshipExplanation(
  rel: KgRelationship,
  source: KgEntity | undefined,
  target: KgEntity | undefined
): string {
  const srcLabel = source ? `${source.name} (${source.entity_type})` : rel.source_entity_id;
  const tgtLabel = target ? `${target.name} (${target.entity_type})` : rel.target_entity_id;
  const matchCaveat = rel.is_possible_match
    ? 'Flagged as a possible automated match based on textual or identifier similarity; confirm against primary source documents before relying on it.'
    : 'Generated from automated investigation extraction linking entities within available document claims and context.';

  return `${srcLabel} is linked to ${tgtLabel} via "${rel.relationship_type}" (${Math.round(
    (rel.confidence || 0) * 100
  )}% extraction score). ${matchCaveat}`;
}

export const KnowledgeGraphDetailsPanel: React.FC<KnowledgeGraphDetailsPanelProps> = ({
  selection,
  documents,
  entities,
  relationships,
  claimsByText,
  investigationNameById,
  onSelect,
  onFilterByDocument,
}) => {
  useEffect(() => {
    if (!selection) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onSelect(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [selection, onSelect]);

  if (!selection) return null;

  const entityById = new Map(entities.map((e) => [e.id, e]));
  const docByFilename = new Map(documents.map((d) => [d.filename, d]));

  let title = 'Details';
  let subtitle = '';
  let content: React.ReactNode = null;

  if (selection.kind === 'document') {
    const doc = documents.find((d) => d.key === selection.key);
    if (!doc) return null;

    title = doc.filename;
    subtitle = 'Document Metadata & Graph Coverage';

    const docEntities = entities.filter((e) => e.source_documents?.includes(doc.filename));
    const docEntityIds = new Set(docEntities.map((e) => e.id));
    const docRels = relationships.filter(
      (r) => docEntityIds.has(r.source_entity_id) || docEntityIds.has(r.target_entity_id)
    );
    const sourceRefs = Array.from(
      new Set(docRels.map((r) => r.evidence_reference).filter((v): v is string => Boolean(v)))
    );

    content = (
      <div className="space-y-5">
        <div className="grid grid-cols-2 gap-3 rounded-xl border border-[#E7E2D8] bg-[#FAF8F4] p-3.5 text-xs">
          <div>
            <span className="text-[#526075]">Document Type</span>
            <p className="mt-0.5 font-semibold uppercase text-[#1B263B]">{doc.fileType || 'Unknown'}</p>
          </div>
          <div>
            <span className="text-[#526075]">Extraction Status</span>
            <div className="mt-1">
              <StatusBadge label={doc.processingStatus} size="sm" />
            </div>
          </div>
          <div>
            <span className="text-[#526075]">Pages / Claims</span>
            <p className="mt-0.5 font-semibold text-[#1B263B] tabular-nums">
              {doc.pageCount ?? '—'} pages / {doc.claimsCount} claims
            </p>
          </div>
          <div>
            <span className="text-[#526075]">Role / Assessment</span>
            <p className="mt-0.5 font-semibold text-[#1B263B]">
              {doc.assessment || doc.documentRole || 'Available'}
            </p>
          </div>
        </div>

        {doc.investigationNames.length > 0 && (
          <div>
            <h4 className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
              Investigations ({doc.investigationNames.length})
            </h4>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {doc.investigationNames.map((name) => (
                <span
                  key={name}
                  className="rounded-md border border-[#E7E2D8] bg-[#FCFBF8] px-2 py-1 text-xs font-medium text-[#1B263B]"
                >
                  {name}
                </span>
              ))}
            </div>
          </div>
        )}

        <div className="flex flex-wrap gap-2">
          {doc.auditId && (
            <Link
              to={`/audits/${doc.auditId}`}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#23354D] px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-[#19273A]"
            >
              Open Audit Results
              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          )}
          <button
            type="button"
            onClick={() => onFilterByDocument(doc.filename, 'entities')}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#D6D0C4] bg-white px-3 py-1.5 text-xs font-medium text-[#1B263B] hover:bg-[#F7F5EF]"
          >
            View in Entities ({docEntities.length})
          </button>
          <button
            type="button"
            onClick={() => onFilterByDocument(doc.filename, 'relationships')}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#D6D0C4] bg-white px-3 py-1.5 text-xs font-medium text-[#1B263B] hover:bg-[#F7F5EF]"
          >
            View Relationships ({docRels.length})
          </button>
        </div>

        <div>
          <h4 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[#526075]">
            <Tag className="h-3.5 w-3.5" aria-hidden="true" />
            Extracted Entities ({docEntities.length})
          </h4>
          {docEntities.length === 0 ? (
            <p className="mt-2 text-xs text-[#64748B]">
              No extracted knowledge graph entities recorded for this document in the current scope.
            </p>
          ) : (
            <ul className="mt-2 max-h-52 space-y-1.5 overflow-y-auto pr-1">
              {docEntities.slice(0, 40).map((ent) => {
                const pal = getEntityPalette(ent.entity_type);
                return (
                  <li key={ent.id}>
                    <button
                      type="button"
                      onClick={() => onSelect({ kind: 'entity', id: ent.id })}
                      className="flex w-full items-center justify-between gap-2 rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] px-2.5 py-2 text-left text-xs transition-colors hover:border-[#2E8B8B] hover:bg-white"
                    >
                      <span className="truncate font-medium text-[#1B263B]">{ent.name}</span>
                      <span className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold ${pal.badge}`}>
                        {ent.entity_type}
                      </span>
                    </button>
                  </li>
                );
              })}
              {docEntities.length > 40 && (
                <li className="pt-1 text-[11px] text-[#64748B]">
                  Showing 40 of {docEntities.length} entities. Use "View in Entities" to inspect all.
                </li>
              )}
            </ul>
          )}
        </div>

        <div>
          <h4 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[#526075]">
            <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
            Related Relationships ({docRels.length})
          </h4>
          {docRels.length === 0 ? (
            <p className="mt-2 text-xs text-[#64748B]">No relationships linked to entities in this document.</p>
          ) : (
            <ul className="mt-2 max-h-48 space-y-1.5 overflow-y-auto pr-1">
              {docRels.slice(0, 25).map((rel) => {
                const sName = entityById.get(rel.source_entity_id)?.name || rel.source_entity_id;
                const tName = entityById.get(rel.target_entity_id)?.name || rel.target_entity_id;
                return (
                  <li key={rel.id}>
                    <button
                      type="button"
                      onClick={() => onSelect({ kind: 'relationship', id: rel.id })}
                      className="w-full rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] px-2.5 py-2 text-left text-xs transition-colors hover:border-[#2E8B8B] hover:bg-white"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-[#2E8B8B]">{rel.relationship_type}</span>
                        <span className="text-[11px] text-[#526075] tabular-nums">
                          {Math.round((rel.confidence || 0) * 100)}%
                        </span>
                      </div>
                      <p className="mt-0.5 truncate text-[#1B263B]">
                        {sName} → {tName}
                      </p>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div>
          <h4 className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
            Available Source References ({sourceRefs.length})
          </h4>
          {sourceRefs.length === 0 ? (
            <p className="mt-1.5 text-xs text-[#64748B]">
              No explicit evidence references recorded on linked relationships.
            </p>
          ) : (
            <ul className="mt-1.5 max-h-36 space-y-1 overflow-y-auto text-xs text-[#334155]">
              {sourceRefs.slice(0, 15).map((ref) => (
                <li key={ref} className="rounded-md bg-[#FAF8F4] px-2.5 py-1.5 border border-[#E7E2D8]">
                  {ref}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    );
  } else if (selection.kind === 'entity') {
    const entity = entityById.get(selection.id);
    if (!entity) return null;

    title = entity.name;
    subtitle = `Entity Details · ${entity.entity_type}`;

    const pal = getEntityPalette(entity.entity_type);
    const invName = entity.investigation_id ? investigationNameById.get(entity.investigation_id) : undefined;
    const matchedClaim = claimsByText.get(entity.name.trim().toLowerCase());
    const touchingRels = relationships.filter(
      (r) => r.source_entity_id === entity.id || r.target_entity_id === entity.id
    );

    const connectedMap = new Map<string, { neighbor: KgEntity; relType: string; direction: 'outgoing' | 'incoming' }>();
    for (const rel of touchingRels) {
      if (rel.source_entity_id === entity.id) {
        const nb = entityById.get(rel.target_entity_id);
        if (nb && !connectedMap.has(`${nb.id}:${rel.relationship_type}:out`)) {
          connectedMap.set(`${nb.id}:${rel.relationship_type}:out`, {
            neighbor: nb,
            relType: rel.relationship_type,
            direction: 'outgoing',
          });
        }
      } else {
        const nb = entityById.get(rel.source_entity_id);
        if (nb && !connectedMap.has(`${nb.id}:${rel.relationship_type}:in`)) {
          connectedMap.set(`${nb.id}:${rel.relationship_type}:in`, {
            neighbor: nb,
            relType: rel.relationship_type,
            direction: 'incoming',
          });
        }
      }
    }
    const connectedEntities = Array.from(connectedMap.values());
    const evidenceRefs = Array.from(
      new Set(touchingRels.map((r) => r.evidence_reference).filter((v): v is string => Boolean(v)))
    );

    content = (
      <div className="space-y-5">
        <div className="flex flex-wrap items-center gap-2">
          <span className={`rounded-md px-2.5 py-1 text-xs font-semibold ${pal.badge}`}>
            {entity.entity_type}
          </span>
          {invName && (
            <span className="rounded-md border border-[#E7E2D8] bg-[#FAF8F4] px-2 py-1 text-xs text-[#526075]">
              {invName}
            </span>
          )}
        </div>

        <div className="rounded-xl border border-[#E7E2D8] bg-[#FAF8F4] p-3.5 text-xs space-y-2">
          <div className="flex items-start gap-2 text-[#526075]">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#4A6FA5]" aria-hidden="true" />
            <span>
              <strong className="text-[#1B263B]">Confidence:</strong> Not scored at the entity level by the
              extractor. Review confidence scores on connected relationships below.
            </span>
          </div>
          {matchedClaim && (
            <div className="border-t border-[#E7E2D8] pt-2 text-[#1B263B] space-y-1">
              <p>
                <span className="text-[#526075]">Matched Claim:</span>{' '}
                <strong>{matchedClaim.claim_code}</strong> ({matchedClaim.category})
              </p>
              <p>
                <span className="text-[#526075]">Claim Status:</span> {matchedClaim.status}
              </p>
              {matchedClaim.page_number != null && (
                <p>
                  <span className="text-[#526075]">Page Reference:</span> Page {matchedClaim.page_number} (
                  {matchedClaim.document_filename})
                </p>
              )}
            </div>
          )}
          {entity.metadata && Object.keys(entity.metadata).length > 0 && (
            <div className="border-t border-[#E7E2D8] pt-2">
              <span className="font-medium text-[#526075]">Extracted Metadata:</span>
              <dl className="mt-1 grid grid-cols-2 gap-1.5">
                {Object.entries(entity.metadata).map(([k, v]) => (
                  <div key={k}>
                    <dt className="text-[11px] text-[#64748B]">{k}</dt>
                    <dd className="font-medium text-[#1B263B] break-words">{String(v)}</dd>
                  </div>
                ))}
              </dl>
            </div>
          )}
        </div>

        <div>
          <h4 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[#526075]">
            <FileText className="h-3.5 w-3.5" aria-hidden="true" />
            Appears In Documents ({entity.source_documents?.length || 0})
          </h4>
          {!entity.source_documents || entity.source_documents.length === 0 ? (
            <p className="mt-2 text-xs text-[#64748B]">No source document listed for this entity.</p>
          ) : (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {entity.source_documents.map((docName) => {
                const matchedDoc = docByFilename.get(docName);
                return matchedDoc ? (
                  <button
                    key={docName}
                    type="button"
                    onClick={() => onSelect({ kind: 'document', key: matchedDoc.key })}
                    className="inline-flex items-center gap-1 rounded-lg border border-[#D6D0C4] bg-white px-2.5 py-1 text-xs font-medium text-[#1B263B] hover:border-[#2E8B8B]"
                  >
                    <FileText className="h-3 w-3 text-[#2E8B8B]" aria-hidden="true" />
                    {docName}
                  </button>
                ) : (
                  <span
                    key={docName}
                    className="rounded-lg border border-[#E7E2D8] bg-[#FAF8F4] px-2.5 py-1 text-xs text-[#334155]"
                  >
                    {docName}
                  </span>
                );
              })}
            </div>
          )}
        </div>

        <div>
          <h4 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[#526075]">
            <Layers className="h-3.5 w-3.5" aria-hidden="true" />
            Connected Entities ({connectedEntities.length})
          </h4>
          {connectedEntities.length === 0 ? (
            <p className="mt-2 text-xs text-[#64748B]">No connected entities in the current view.</p>
          ) : (
            <ul className="mt-2 max-h-48 space-y-1.5 overflow-y-auto pr-1">
              {connectedEntities.slice(0, 30).map(({ neighbor, relType, direction }) => (
                <li key={`${neighbor.id}-${relType}-${direction}`}>
                  <button
                    type="button"
                    onClick={() => onSelect({ kind: 'entity', id: neighbor.id })}
                    className="flex w-full items-center justify-between gap-2 rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] px-2.5 py-2 text-left text-xs transition-colors hover:border-[#2E8B8B] hover:bg-white"
                  >
                    <div className="min-w-0">
                      <p className="truncate font-medium text-[#1B263B]">{neighbor.name}</p>
                      <p className="text-[11px] text-[#526075]">
                        {direction === 'outgoing' ? `→ ${relType}` : `← ${relType}`} · {neighbor.entity_type}
                      </p>
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div>
          <h4 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[#526075]">
            <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
            Relationships ({touchingRels.length})
          </h4>
          {touchingRels.length === 0 ? (
            <p className="mt-2 text-xs text-[#64748B]">No relationships involve this entity.</p>
          ) : (
            <ul className="mt-2 max-h-48 space-y-1.5 overflow-y-auto pr-1">
              {touchingRels.map((rel) => {
                const sName = entityById.get(rel.source_entity_id)?.name || rel.source_entity_id;
                const tName = entityById.get(rel.target_entity_id)?.name || rel.target_entity_id;
                return (
                  <li key={rel.id}>
                    <button
                      type="button"
                      onClick={() => onSelect({ kind: 'relationship', id: rel.id })}
                      className="w-full rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] px-2.5 py-2 text-left text-xs transition-colors hover:border-[#2E8B8B] hover:bg-white"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-[#2E8B8B]">{rel.relationship_type}</span>
                        <span className="tabular-nums text-[11px] text-[#526075]">
                          {Math.round((rel.confidence || 0) * 100)}%
                        </span>
                      </div>
                      <p className="mt-0.5 truncate text-[#1B263B]">
                        {sName} → {tName}
                      </p>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div>
          <h4 className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
            Source Evidence &amp; Provenance
          </h4>
          {evidenceRefs.length === 0 && !matchedClaim ? (
            <p className="mt-1.5 text-xs text-[#64748B]">
              No explicit evidence excerpts recorded for this entity&apos;s links.
            </p>
          ) : (
            <ul className="mt-1.5 space-y-1.5 text-xs text-[#334155]">
              {matchedClaim && (
                <li className="rounded-md border border-[#E7E2D8] bg-[#FAF8F4] px-2.5 py-2">
                  {matchedClaim.document_filename}
                  {matchedClaim.page_number != null ? ` · Page ${matchedClaim.page_number}` : ''} —{' '}
                  {matchedClaim.text}
                </li>
              )}
              {evidenceRefs.map((ref) => (
                <li key={ref} className="rounded-md border border-[#E7E2D8] bg-[#FAF8F4] px-2.5 py-1.5">
                  {ref}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    );
  } else if (selection.kind === 'relationship') {
    const rel = relationships.find((r) => r.id === selection.id);
    if (!rel) return null;

    const source = entityById.get(rel.source_entity_id);
    const target = entityById.get(rel.target_entity_id);
    const pct = Math.round((rel.confidence || 0) * 100);
    const supportingDocs = Array.from(
      new Set([...(source?.source_documents || []), ...(target?.source_documents || [])])
    );

    title = rel.relationship_type;
    subtitle = 'Relationship & Evidence Inspector';

    content = (
      <div className="space-y-5">
        <div className="rounded-xl border border-[#E7E2D8] bg-[#FAF8F4] p-3.5 space-y-2.5">
          <div className="flex flex-col gap-2">
            {source ? (
              <button
                type="button"
                onClick={() => onSelect({ kind: 'entity', id: source.id })}
                className="rounded-lg border border-[#D6D0C4] bg-white px-3 py-2 text-left hover:border-[#2E8B8B]"
              >
                <span className="text-[10px] font-semibold uppercase tracking-wide text-[#526075]">
                  Source · {source.entity_type}
                </span>
                <p className="mt-0.5 text-xs font-bold text-[#1B263B]">{source.name}</p>
              </button>
            ) : (
              <div className="rounded-lg border border-[#E7E2D8] bg-white px-3 py-2 text-xs text-[#526075]">
                Source ID: {rel.source_entity_id}
              </div>
            )}

            <div className="flex items-center justify-center gap-2 text-xs font-semibold text-[#2E8B8B]">
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{rel.relationship_type}</span>
            </div>

            {target ? (
              <button
                type="button"
                onClick={() => onSelect({ kind: 'entity', id: target.id })}
                className="rounded-lg border border-[#D6D0C4] bg-white px-3 py-2 text-left hover:border-[#2E8B8B]"
              >
                <span className="text-[10px] font-semibold uppercase tracking-wide text-[#526075]">
                  Target · {target.entity_type}
                </span>
                <p className="mt-0.5 text-xs font-bold text-[#1B263B]">{target.name}</p>
              </button>
            ) : (
              <div className="rounded-lg border border-[#E7E2D8] bg-white px-3 py-2 text-xs text-[#526075]">
                Target ID: {rel.target_entity_id}
              </div>
            )}
          </div>
        </div>

        <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 space-y-2.5 text-xs">
          <div className="flex items-center justify-between gap-2">
            <span className="font-medium text-[#526075]">Extraction Confidence</span>
            <div className="flex items-center gap-2">
              {rel.is_possible_match && (
                <span className="rounded-full bg-[#FEF6E6] px-2 py-0.5 text-[11px] font-semibold text-[#9A5B13]">
                  Possible match
                </span>
              )}
              <span className="font-bold text-[#1B263B] tabular-nums">{pct}%</span>
            </div>
          </div>

          <div className="h-2 w-full overflow-hidden rounded-full bg-[#EEEAE0]">
            <div
              className={`h-full rounded-full ${
                pct >= 75 ? 'bg-[#2E8B8B]' : pct >= 45 ? 'bg-[#D49A35]' : 'bg-[#C8644B]'
              }`}
              style={{ width: `${Math.min(100, Math.max(4, pct))}%` }}
            />
          </div>

          <div className="flex items-start gap-2 rounded-lg border border-[#F2E4C8] bg-[#FFFBF2] px-2.5 py-2 text-[11px] text-[#7D4A10]">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              Confidence reflects automated extraction similarity only and does <strong>not</strong>{' '}
              represent independent verification. Verify against source documents before audit conclusions.
            </span>
          </div>
        </div>

        <div>
          <h4 className="text-xs font-semibold uppercase tracking-wider text-[#526075]">Explanation</h4>
          <p className="mt-1.5 text-xs leading-relaxed text-[#334155]">
            {buildRelationshipExplanation(rel, source, target)}
          </p>
        </div>

        <div>
          <h4 className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
            Supporting Documents ({supportingDocs.length})
          </h4>
          {supportingDocs.length === 0 ? (
            <p className="mt-1.5 text-xs text-[#64748B]">No supporting document associated.</p>
          ) : (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {supportingDocs.map((docName) => {
                const matchedDoc = docByFilename.get(docName);
                return matchedDoc ? (
                  <button
                    key={docName}
                    type="button"
                    onClick={() => onSelect({ kind: 'document', key: matchedDoc.key })}
                    className="inline-flex items-center gap-1 rounded-lg border border-[#D6D0C4] bg-white px-2.5 py-1 text-xs font-medium text-[#1B263B] hover:border-[#2E8B8B]"
                  >
                    <FileText className="h-3 w-3 text-[#2E8B8B]" aria-hidden="true" />
                    {docName}
                  </button>
                ) : (
                  <span
                    key={docName}
                    className="rounded-lg border border-[#E7E2D8] bg-[#FAF8F4] px-2.5 py-1 text-xs text-[#334155]"
                  >
                    {docName}
                  </span>
                );
              })}
            </div>
          )}
        </div>

        <div>
          <h4 className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
            Evidence Reference / Source Location
          </h4>
          <p className="mt-1.5 rounded-lg border border-[#E7E2D8] bg-[#FAF8F4] px-3 py-2 text-xs text-[#1B263B]">
            {rel.evidence_reference || 'No explicit source location or excerpt recorded for this link.'}
          </p>
        </div>
      </div>
    );
  }

  return (
    <>
      {/* Mobile / tablet backdrop when inspector overlays narrow viewports */}
      <div
        className="fixed inset-0 z-30 bg-[#0F172A]/35 backdrop-blur-[1px] xl:hidden"
        onClick={() => onSelect(null)}
        aria-hidden="true"
      />
      <aside
        aria-label="Details inspector"
        className="fixed inset-y-0 right-0 z-40 flex w-full max-w-md flex-col border-l border-[#E7E2D8] bg-white shadow-xl xl:static xl:z-auto xl:w-[390px] xl:shrink-0 xl:self-start xl:sticky xl:top-6 xl:max-h-[calc(100vh-3rem)] xl:rounded-2xl xl:border xl:shadow-sm"
      >
        <div className="flex items-start justify-between gap-3 border-b border-[#E7E2D8] bg-[#FCFBF8] px-5 py-4 xl:rounded-t-2xl">
          <div className="min-w-0">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-[#2E8B8B]">{subtitle}</p>
            <h3 className="mt-0.5 break-words text-base font-bold text-[#1B263B]">{title}</h3>
          </div>
          <button
            type="button"
            onClick={() => onSelect(null)}
            aria-label="Close details panel"
            className="shrink-0 rounded-lg border border-[#E7E2D8] bg-white p-1.5 text-[#526075] transition-colors hover:bg-[#F7F5EF] hover:text-[#1B263B]"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-5 py-4">{content}</div>
      </aside>
    </>
  );
};
