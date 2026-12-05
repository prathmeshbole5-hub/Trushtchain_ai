import React, { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  AlertCircle,
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  FileText,
  GitBranch,
  Layers,
  Loader2,
  Network,
  RefreshCw,
  RotateCcw,
  Search,
  Tag,
} from 'lucide-react';
import { api } from '../services/api';
import { cachedFetchJson, getApiBaseUrl } from '../services/apiBase';
import { investigationApi } from '../services/investigationApi';
import { AuditSummary } from '../types/audit';
import { InvestigationItem } from '../types/investigation';
import { StatusBadge } from '../components/StatusBadge';
import {
  COMMON_ENTITY_TYPES,
  getEntityPalette,
  KgClaimLookupItem,
  KgDocumentRecord,
  KgEntity,
  KgRelationship,
  KgSelection,
  KgTabKey,
} from '../types/knowledgeGraph';
import { KnowledgeGraphDetailsPanel } from '../features/graph/KnowledgeGraphDetailsPanel';

const KnowledgeGraphCanvas = React.lazy(() => import('../features/graph/KnowledgeGraphCanvas'));

const API_BASE = getApiBaseUrl();

const TAB_ITEMS: { key: KgTabKey; label: string; icon: React.FC<{ className?: string }> }[] = [
  { key: 'documents', label: 'Documents', icon: FileText },
  { key: 'entities', label: 'Entities', icon: Tag },
  { key: 'relationships', label: 'Relationships', icon: GitBranch },
];

type ConfidenceFilter = 'all' | 'high' | 'medium' | 'low' | 'possible_match';

function inferTypeFromFilename(filename: string): string {
  const parts = filename.split('.');
  return parts.length > 1 ? parts[parts.length - 1].toLowerCase() : 'document';
}

export const KnowledgeGraphPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialInvParam = searchParams.get('investigationId') || searchParams.get('investigation_id') || 'all';

  const [selectedInvId, setSelectedInvId] = useState<string>(initialInvParam);
  const [investigations, setInvestigations] = useState<InvestigationItem[]>([]);
  const [audits, setAudits] = useState<AuditSummary[]>([]);
  const [entities, setEntities] = useState<KgEntity[]>([]);
  const [relationships, setRelationships] = useState<KgRelationship[]>([]);
  const [claims, setClaims] = useState<KgClaimLookupItem[]>([]);

  const [activeTab, setActiveTab] = useState<KgTabKey>('documents');
  const [selection, setSelection] = useState<KgSelection>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Documents tab filters
  const [docSearch, setDocSearch] = useState('');
  const [docTypeFilter, setDocTypeFilter] = useState('all');
  const [docStatusFilter, setDocStatusFilter] = useState('all');

  // Entities tab filters
  const [entitySearch, setEntitySearch] = useState('');
  const [entityTypeFilter, setEntityTypeFilter] = useState('all');
  const [entityDocFilter, setEntityDocFilter] = useState('all');

  // Relationships tab filters + graph toggle
  const [relSearch, setRelSearch] = useState('');
  const [relTypeFilter, setRelTypeFilter] = useState('all');
  const [relConfidenceFilter, setRelConfidenceFilter] = useState<ConfidenceFilter>('all');
  const [showVisualGraph, setShowVisualGraph] = useState(true);

  const loadSeqRef = useRef(0);
  const investigationsRef = useRef<InvestigationItem[]>([]);
  const tabButtonRefs = useRef<(HTMLButtonElement | null)[]>([]);

  // Keep investigation selector synced cleanly
  useEffect(() => {
    let active = true;
    investigationApi
      .listInvestigations()
      .then((rawRows) => {
        if (!active) return;
        const rows = Array.isArray(rawRows) ? rawRows : [];
        investigationsRef.current = rows;
        setInvestigations(rows);
        if (selectedInvId !== 'all' && rows.length > 0 && !rows.some((r) => r.id === selectedInvId)) {
          setSelectedInvId('all');
        }
      })
      .catch(() => {
        // Non-fatal: page still supports org-wide KG entities/relationships
      });
    return () => {
      active = false;
    };
  }, []);

  const loadData = useCallback(async (scopeId: string, forceRefresh = false) => {
    const seq = ++loadSeqRef.current;
    setLoading(true);
    setError(null);

    try {
      if (scopeId === 'all') {
        const cachedInvs = investigationsRef.current;
        const [entData, relData, rawAuditRows, rawInvRows] = await Promise.all([
          cachedFetchJson<KgEntity[]>(`${API_BASE}/knowledge-graph/entities`, {
            ttlMs: 15_000,
            forceRefresh,
          }),
          cachedFetchJson<KgRelationship[]>(`${API_BASE}/knowledge-graph/relationships`, {
            ttlMs: 15_000,
            forceRefresh,
          }),
          api.listAudits().catch(() => [] as AuditSummary[]),
          cachedInvs.length > 0 && !forceRefresh
            ? Promise.resolve(cachedInvs)
            : investigationApi.listInvestigations().catch(() => [] as InvestigationItem[]),
        ]);

        let finalEntities = Array.isArray(entData) ? entData : [];
        let finalRels = Array.isArray(relData) ? relData : [];
        const auditRows = Array.isArray(rawAuditRows) ? rawAuditRows : [];
        const invRows = Array.isArray(rawInvRows) ? rawInvRows : [];

        // Backend /entities caps at 100 and /relationships at 150 org-wide.
        // If capped and investigations exist, supplement with per-investigation KG endpoints cleanly.
        if ((finalEntities.length >= 100 || finalRels.length >= 150) && invRows.length > 0) {
          const perInvGraphs = await Promise.all(
            invRows.map((inv) =>
              cachedFetchJson<{
                investigation_id: string;
                entities: KgEntity[];
                relationships: KgRelationship[];
              }>(`${API_BASE}/knowledge-graph/investigations/${inv.id}`, {
                ttlMs: 15_000,
                forceRefresh,
              }).catch(() => null)
            )
          );

          const entityById = new Map<string, KgEntity>();
          for (const e of finalEntities) entityById.set(e.id, e);
          const relById = new Map<string, KgRelationship>();
          for (const r of finalRels) relById.set(r.id, r);

          for (const g of perInvGraphs) {
            if (!g) continue;
            for (const e of Array.isArray(g.entities) ? g.entities : []) {
              if (!entityById.has(e.id)) {
                entityById.set(e.id, { ...e, investigation_id: g.investigation_id });
              }
            }
            for (const r of Array.isArray(g.relationships) ? g.relationships : []) {
              if (!relById.has(r.id)) {
                relById.set(r.id, { ...r, investigation_id: g.investigation_id });
              }
            }
          }
          finalEntities = Array.from(entityById.values());
          finalRels = Array.from(relById.values());
        }

        if (seq !== loadSeqRef.current) return;
        if (invRows.length > 0) {
          investigationsRef.current = invRows;
          setInvestigations(invRows);
        }
        setAudits(auditRows);
        setEntities(finalEntities);
        setRelationships(finalRels);
        setClaims([]);
      } else {
        const [kgPayload, invResults] = await Promise.all([
          cachedFetchJson<{
            investigation_id: string;
            entities: KgEntity[];
            relationships: KgRelationship[];
          }>(`${API_BASE}/knowledge-graph/investigations/${scopeId}`, {
            ttlMs: 15_000,
            forceRefresh,
          }),
          investigationApi.getResults(scopeId, forceRefresh).catch(() => null),
        ]);

        if (seq !== loadSeqRef.current) return;
        const scopedEnts = Array.isArray(kgPayload?.entities) ? kgPayload.entities : [];
        const scopedRels = Array.isArray(kgPayload?.relationships) ? kgPayload.relationships : [];
        setEntities(
          scopedEnts.map((e) => ({
            ...e,
            investigation_id: e.investigation_id || scopeId,
          }))
        );
        setRelationships(
          scopedRels.map((r) => ({
            ...r,
            investigation_id: r.investigation_id || scopeId,
          }))
        );
        setClaims(Array.isArray(invResults?.claims) ? invResults.claims : []);
      }
    } catch (err) {
      if (seq !== loadSeqRef.current) return;
      setError(err instanceof Error ? err.message : 'Unable to load Knowledge Graph data.');
    } finally {
      if (seq === loadSeqRef.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadData(selectedInvId, false);
  }, [selectedInvId, loadData]);

  const handleInvestigationChange = (nextInvId: string) => {
    setSelectedInvId(nextInvId);
    setSelection(null);
    setEntityDocFilter('all');
    if (nextInvId === 'all') {
      searchParams.delete('investigationId');
      searchParams.delete('investigation_id');
    } else {
      searchParams.set('investigationId', nextInvId);
    }
    setSearchParams(searchParams, { replace: true });
  };

  const investigationNameById = useMemo(() => {
    const map = new Map<string, string>();
    for (const inv of investigations) {
      map.set(inv.id, inv.name);
    }
    return map;
  }, [investigations]);

  const entityById = useMemo(() => {
    const map = new Map<string, KgEntity>();
    for (const e of entities) map.set(e.id, e);
    return map;
  }, [entities]);

  const relCountByEntityId = useMemo(() => {
    const counts = new Map<string, number>();
    for (const r of relationships) {
      counts.set(r.source_entity_id, (counts.get(r.source_entity_id) || 0) + 1);
      counts.set(r.target_entity_id, (counts.get(r.target_entity_id) || 0) + 1);
    }
    return counts;
  }, [relationships]);

  const claimsByText = useMemo(() => {
    const map = new Map<string, KgClaimLookupItem>();
    for (const c of claims) {
      if (c.text) map.set(c.text.trim().toLowerCase(), c);
    }
    return map;
  }, [claims]);

  // Unified Documents list built from workspace audits, investigation documents, and entity source_documents
  const documents = useMemo<KgDocumentRecord[]>(() => {
    const docMap = new Map<string, KgDocumentRecord>();

    const upsertDoc = (filename: string, patch: Partial<KgDocumentRecord>) => {
      const existing = docMap.get(filename);
      if (!existing) {
        docMap.set(filename, {
          key: patch.auditId || `doc:${filename}`,
          auditId: patch.auditId ?? null,
          filename,
          fileType: patch.fileType || inferTypeFromFilename(filename),
          pageCount: patch.pageCount ?? null,
          processingStatus: patch.processingStatus || 'completed',
          assessment: patch.assessment ?? null,
          claimsCount: patch.claimsCount ?? 0,
          documentRole: patch.documentRole ?? null,
          investigationIds: patch.investigationIds || [],
          investigationNames: patch.investigationNames || [],
          addedOrUploadedAt: patch.addedOrUploadedAt ?? null,
          entityCount: 0,
          relationshipCount: 0,
        });
      } else {
        if (patch.auditId && !existing.auditId) {
          existing.auditId = patch.auditId;
          existing.key = patch.auditId;
        }
        if (patch.fileType && !existing.fileType) existing.fileType = patch.fileType;
        if (patch.pageCount != null && existing.pageCount == null) existing.pageCount = patch.pageCount;
        if (patch.processingStatus) existing.processingStatus = patch.processingStatus;
        if (patch.assessment && !existing.assessment) existing.assessment = patch.assessment;
        if (patch.claimsCount && patch.claimsCount > existing.claimsCount) existing.claimsCount = patch.claimsCount;
        if (patch.documentRole && !existing.documentRole) existing.documentRole = patch.documentRole;
        if (patch.investigationIds) {
          for (const invId of patch.investigationIds) {
            if (!existing.investigationIds.includes(invId)) existing.investigationIds.push(invId);
          }
        }
        if (patch.investigationNames) {
          for (const invName of patch.investigationNames) {
            if (!existing.investigationNames.includes(invName)) existing.investigationNames.push(invName);
          }
        }
      }
    };

    const scopedInvestigations =
      selectedInvId === 'all' ? investigations : investigations.filter((i) => i.id === selectedInvId);

    for (const inv of scopedInvestigations) {
      for (const doc of inv.documents || []) {
        upsertDoc(doc.document_filename, {
          auditId: doc.audit_id,
          fileType: doc.file_type,
          pageCount: doc.page_count,
          processingStatus: doc.processing_status,
          assessment: doc.assessment,
          claimsCount: doc.claims_count,
          documentRole: doc.document_role,
          investigationIds: [inv.id],
          investigationNames: [inv.name],
          addedOrUploadedAt: doc.added_at,
        });
      }
    }

    if (selectedInvId === 'all') {
      for (const audit of audits) {
        upsertDoc(audit.document_filename, {
          auditId: audit.id,
          fileType: audit.file_type,
          pageCount: audit.page_count,
          processingStatus: audit.processing_status,
          assessment: audit.assessment,
          claimsCount: audit.claims_count,
          addedOrUploadedAt: audit.upload_timestamp,
        });
      }
    }

    // Ensure every source document mentioned on KG entities or Document nodes is accounted for
    for (const entity of entities) {
      const refs = new Set<string>(entity.source_documents || []);
      if (entity.entity_type === 'Document') refs.add(entity.name);
      for (const fname of refs) {
        if (!fname) continue;
        const invName = entity.investigation_id ? investigationNameById.get(entity.investigation_id) : undefined;
        upsertDoc(fname, {
          investigationIds: entity.investigation_id ? [entity.investigation_id] : [],
          investigationNames: invName ? [invName] : [],
        });
      }
    }

    // Compute exact KG entity + relationship counts per document
    const docEntitySets = new Map<string, Set<string>>();
    for (const entity of entities) {
      for (const fname of entity.source_documents || []) {
        if (!docEntitySets.has(fname)) docEntitySets.set(fname, new Set());
        docEntitySets.get(fname)!.add(entity.id);
      }
      if (entity.entity_type === 'Document') {
        if (!docEntitySets.has(entity.name)) docEntitySets.set(entity.name, new Set());
        docEntitySets.get(entity.name)!.add(entity.id);
      }
    }

    for (const doc of docMap.values()) {
      const eSet = docEntitySets.get(doc.filename);
      doc.entityCount = eSet ? eSet.size : 0;
      if (eSet && eSet.size > 0) {
        let relHits = 0;
        for (const r of relationships) {
          if (eSet.has(r.source_entity_id) || eSet.has(r.target_entity_id)) {
            relHits += 1;
          }
        }
        doc.relationshipCount = relHits;
      }
    }

    return Array.from(docMap.values()).sort((a, b) => {
      if (b.entityCount !== a.entityCount) return b.entityCount - a.entityCount;
      return a.filename.localeCompare(b.filename);
    });
  }, [audits, entities, investigations, investigationNameById, relationships, selectedInvId]);

  // Distinct dropdown filter options
  const availableDocTypes = useMemo(() => {
    return Array.from(new Set(documents.map((d) => d.fileType.toLowerCase()).filter(Boolean))).sort();
  }, [documents]);

  const availableDocStatuses = useMemo(() => {
    return Array.from(new Set(documents.map((d) => d.processingStatus.toLowerCase()).filter(Boolean))).sort();
  }, [documents]);

  const availableEntityTypes = useMemo(() => {
    const present = new Set(entities.map((e) => e.entity_type).filter(Boolean));
    for (const t of COMMON_ENTITY_TYPES) present.add(t);
    return Array.from(present);
  }, [entities]);

  const availableEntityDocs = useMemo(() => {
    const set = new Set<string>();
    for (const e of entities) {
      for (const fname of e.source_documents || []) set.add(fname);
    }
    for (const d of documents) set.add(d.filename);
    return Array.from(set).sort();
  }, [documents, entities]);

  const availableRelationshipTypes = useMemo(() => {
    return Array.from(new Set(relationships.map((r) => r.relationship_type).filter(Boolean))).sort();
  }, [relationships]);

  // Filtered lists per tab
  const filteredDocuments = useMemo(() => {
    const q = docSearch.trim().toLowerCase();
    return documents.filter((doc) => {
      if (q && !doc.filename.toLowerCase().includes(q) && !doc.investigationNames.some((n) => n.toLowerCase().includes(q))) {
        return false;
      }
      if (docTypeFilter !== 'all' && doc.fileType.toLowerCase() !== docTypeFilter) {
        return false;
      }
      if (docStatusFilter !== 'all' && doc.processingStatus.toLowerCase() !== docStatusFilter) {
        return false;
      }
      return true;
    });
  }, [documents, docSearch, docTypeFilter, docStatusFilter]);

  const filteredEntities = useMemo(() => {
    const q = entitySearch.trim().toLowerCase();
    return entities.filter((e) => {
      if (q && !e.name.toLowerCase().includes(q) && !e.entity_type.toLowerCase().includes(q)) {
        return false;
      }
      if (entityTypeFilter !== 'all' && e.entity_type !== entityTypeFilter) {
        return false;
      }
      if (entityDocFilter !== 'all' && !(e.source_documents || []).includes(entityDocFilter)) {
        return false;
      }
      return true;
    });
  }, [entities, entitySearch, entityTypeFilter, entityDocFilter]);

  const filteredRelationships = useMemo(() => {
    const q = relSearch.trim().toLowerCase();
    return relationships.filter((r) => {
      const src = entityById.get(r.source_entity_id);
      const tgt = entityById.get(r.target_entity_id);
      const srcName = (src?.name || r.source_entity_id).toLowerCase();
      const tgtName = (tgt?.name || r.target_entity_id).toLowerCase();
      const evRef = (r.evidence_reference || '').toLowerCase();

      if (
        q &&
        !srcName.includes(q) &&
        !tgtName.includes(q) &&
        !r.relationship_type.toLowerCase().includes(q) &&
        !evRef.includes(q)
      ) {
        return false;
      }

      if (relTypeFilter !== 'all' && r.relationship_type !== relTypeFilter) {
        return false;
      }

      if (relConfidenceFilter === 'high' && r.confidence < 0.75) return false;
      if (relConfidenceFilter === 'medium' && (r.confidence < 0.45 || r.confidence >= 0.75)) return false;
      if (relConfidenceFilter === 'low' && r.confidence >= 0.45) return false;
      if (relConfidenceFilter === 'possible_match' && !r.is_possible_match) return false;

      return true;
    });
  }, [relationships, entityById, relSearch, relTypeFilter, relConfidenceFilter]);

  // Entities participating in the currently filtered relationships (for interactive graph)
  const graphEntities = useMemo(() => {
    const connectedIds = new Set<string>();
    for (const r of filteredRelationships) {
      connectedIds.add(r.source_entity_id);
      connectedIds.add(r.target_entity_id);
    }
    if (connectedIds.size === 0) return entities;
    return entities.filter((e) => connectedIds.has(e.id));
  }, [entities, filteredRelationships]);

  const handleFilterByDocument = (filename: string, targetTab: 'entities' | 'relationships') => {
    setActiveTab(targetTab);
    if (targetTab === 'entities') {
      setEntityDocFilter(filename);
    } else {
      setRelSearch(filename);
    }
  };

  const handleTabKeyDown = (e: React.KeyboardEvent, idx: number) => {
    let nextIdx: number | null = null;
    if (e.key === 'ArrowRight') nextIdx = (idx + 1) % TAB_ITEMS.length;
    else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + TAB_ITEMS.length) % TAB_ITEMS.length;
    else if (e.key === 'Home') nextIdx = 0;
    else if (e.key === 'End') nextIdx = TAB_ITEMS.length - 1;

    if (nextIdx !== null) {
      e.preventDefault();
      const targetTab = TAB_ITEMS[nextIdx];
      setActiveTab(targetTab.key);
      tabButtonRefs.current[nextIdx]?.focus();
    }
  };

  const hasDocFilters = docSearch !== '' || docTypeFilter !== 'all' || docStatusFilter !== 'all';
  const hasEntityFilters = entitySearch !== '' || entityTypeFilter !== 'all' || entityDocFilter !== 'all';
  const hasRelFilters = relSearch !== '' || relTypeFilter !== 'all' || relConfidenceFilter !== 'all';

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[#1B263B]">Knowledge Graph Explorer</h1>
          <p className="mt-1 text-sm text-[#526075]">
            Explore connected documents, extracted entities, and evidence relationships across your investigations.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex items-center gap-2">
            <label htmlFor="kg-investigation-select" className="text-xs font-semibold text-[#526075]">
              Scope
            </label>
            <select
              id="kg-investigation-select"
              value={selectedInvId}
              onChange={(e) => handleInvestigationChange(e.target.value)}
              className="rounded-lg border border-[#D6D0C4] bg-white px-3 py-2 text-xs font-medium text-[#1B263B] shadow-sm focus:border-[#2E8B8B] focus:outline-none focus:ring-2 focus:ring-[#2E8B8B]/20"
            >
              <option value="all">All Investigations</option>
              {investigations.map((inv) => (
                <option key={inv.id} value={inv.id}>
                  {inv.name} ({inv.documents?.length || 0} docs)
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            onClick={() => void loadData(selectedInvId, true)}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#D6D0C4] bg-white px-3 py-2 text-xs font-medium text-[#1B263B] shadow-sm transition-colors hover:bg-[#FAF8F4] disabled:opacity-60"
          >
            {loading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-[#2E8B8B]" aria-hidden="true" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5 text-[#2E8B8B]" aria-hidden="true" />
            )}
            Refresh
          </button>
        </div>
      </div>

      {/* Error banner */}
      {error && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-xl border border-[#F0C8BE] bg-[#FDF2EF] px-4 py-3 text-sm text-[#A9442E]"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={() => void loadData(selectedInvId, true)}
            className="rounded-md bg-white px-2.5 py-1 text-xs font-semibold text-[#A9442E] border border-[#E7B6AA] hover:bg-[#FAF8F4]"
          >
            Retry
          </button>
        </div>
      )}

      {/* Top 3 Dynamic Summary Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <button
          type="button"
          onClick={() => setActiveTab('documents')}
          className={`group rounded-2xl border p-5 text-left transition-all ${
            activeTab === 'documents'
              ? 'border-[#2E8B8B] bg-white shadow-sm ring-1 ring-[#2E8B8B]/20'
              : 'border-[#E7E2D8] bg-white hover:border-[#C8C0B0]'
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider text-[#526075]">Documents</span>
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#F1F4F8] text-[#23354D]">
              <FileText className="h-4 w-4" aria-hidden="true" />
            </span>
          </div>
          <p className="mt-2.5 text-3xl font-bold text-[#1B263B] tabular-nums">{documents.length}</p>
          <p className="mt-1 text-xs text-[#64748B]">
            {hasDocFilters ? `${filteredDocuments.length} matching current filters` : 'Source files & audit uploads'}
          </p>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('entities')}
          className={`group rounded-2xl border p-5 text-left transition-all ${
            activeTab === 'entities'
              ? 'border-[#2E8B8B] bg-white shadow-sm ring-1 ring-[#2E8B8B]/20'
              : 'border-[#E7E2D8] bg-white hover:border-[#C8C0B0]'
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider text-[#526075]">Entities</span>
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#E6F4F4] text-[#2E8B8B]">
              <Tag className="h-4 w-4" aria-hidden="true" />
            </span>
          </div>
          <p className="mt-2.5 text-3xl font-bold text-[#1B263B] tabular-nums">{entities.length}</p>
          <p className="mt-1 text-xs text-[#64748B]">
            {hasEntityFilters ? `${filteredEntities.length} matching current filters` : 'Extracted concepts, claims & parties'}
          </p>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('relationships')}
          className={`group rounded-2xl border p-5 text-left transition-all ${
            activeTab === 'relationships'
              ? 'border-[#2E8B8B] bg-white shadow-sm ring-1 ring-[#2E8B8B]/20'
              : 'border-[#E7E2D8] bg-white hover:border-[#C8C0B0]'
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider text-[#526075]">Relationships</span>
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#EEF3FA] text-[#4A6FA5]">
              <GitBranch className="h-4 w-4" aria-hidden="true" />
            </span>
          </div>
          <p className="mt-2.5 text-3xl font-bold text-[#1B263B] tabular-nums">{relationships.length}</p>
          <p className="mt-1 text-xs text-[#64748B]">
            {hasRelFilters ? `${filteredRelationships.length} matching current filters` : 'Cross-entity links & possible matches'}
          </p>
        </button>
      </div>

      {/* Main Tabbed Workspace + Right Details Panel */}
      <div className="flex flex-col gap-5 xl:flex-row xl:items-start">
        <div className="min-w-0 flex-1 rounded-2xl border border-[#E7E2D8] bg-white shadow-sm">
          {/* Accessible Tablist */}
          <div
            role="tablist"
            aria-label="Knowledge Graph Explorer sections"
            className="flex overflow-x-auto border-b border-[#E7E2D8] px-4 pt-2"
          >
            {TAB_ITEMS.map((tabItem, idx) => {
              const isSelected = activeTab === tabItem.key;
              const Icon = tabItem.icon;
              const tabCount =
                tabItem.key === 'documents'
                  ? documents.length
                  : tabItem.key === 'entities'
                    ? entities.length
                    : relationships.length;

              return (
                <button
                  key={tabItem.key}
                  ref={(el) => {
                    tabButtonRefs.current[idx] = el;
                  }}
                  type="button"
                  role="tab"
                  id={`kg-tab-${tabItem.key}`}
                  aria-selected={isSelected}
                  tabIndex={isSelected ? 0 : -1}
                  onClick={() => setActiveTab(tabItem.key)}
                  onKeyDown={(e) => handleTabKeyDown(e, idx)}
                  className={`relative flex shrink-0 items-center gap-2 border-b-2 px-4 py-3 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2E8B8B] ${
                    isSelected
                      ? 'border-[#2E8B8B] text-[#1B263B]'
                      : 'border-transparent text-[#526075] hover:text-[#1B263B]'
                  }`}
                >
                  <Icon className={`h-4 w-4 ${isSelected ? 'text-[#2E8B8B]' : 'text-[#64748B]'}`} aria-hidden="true" />
                  <span>{tabItem.label}</span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[11px] font-semibold tabular-nums ${
                      isSelected ? 'bg-[#E6F4F4] text-[#1D6B6B]' : 'bg-[#F3F0EA] text-[#526075]'
                    }`}
                  >
                    {tabCount}
                  </span>
                </button>
              );
            })}
          </div>

          {/* Active Tab Panel Content (only selected tab main content displayed) */}
          <div
            role="tabpanel"
            id={`kg-panel-${activeTab}`}
            aria-labelledby={`kg-tab-${activeTab}`}
            tabIndex={0}
            className="p-5 focus:outline-none"
          >
            {loading && entities.length === 0 && documents.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-16 text-sm text-[#526075]">
                <Loader2 className="h-6 w-6 animate-spin text-[#2E8B8B]" aria-hidden="true" />
                <p className="mt-2">Loading Knowledge Graph workspace...</p>
              </div>
            ) : activeTab === 'documents' ? (
              <div className="space-y-4">
                {/* Documents Filter Bar */}
                <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
                  <div className="md:col-span-2">
                    <label htmlFor="kg-doc-search" className="block text-xs font-medium text-[#526075]">
                      Search documents
                    </label>
                    <div className="relative mt-1">
                      <Search
                        className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#64748B]"
                        aria-hidden="true"
                      />
                      <input
                        id="kg-doc-search"
                        type="search"
                        value={docSearch}
                        onChange={(e) => setDocSearch(e.target.value)}
                        placeholder="Search by document name or investigation..."
                        className="w-full rounded-lg border border-[#D6D0C4] bg-[#FCFBF8] py-2 pl-9 pr-3 text-xs text-[#1B263B] focus:border-[#2E8B8B] focus:bg-white focus:outline-none"
                      />
                    </div>
                  </div>

                  <div>
                    <label htmlFor="kg-doc-type" className="block text-xs font-medium text-[#526075]">
                      Document type
                    </label>
                    <select
                      id="kg-doc-type"
                      value={docTypeFilter}
                      onChange={(e) => setDocTypeFilter(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#D6D0C4] bg-[#FCFBF8] px-3 py-2 text-xs text-[#1B263B] focus:border-[#2E8B8B] focus:bg-white focus:outline-none"
                    >
                      <option value="all">All types</option>
                      {availableDocTypes.map((t) => (
                        <option key={t} value={t}>
                          {t.toUpperCase()}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label htmlFor="kg-doc-status" className="block text-xs font-medium text-[#526075]">
                      Extraction status
                    </label>
                    <select
                      id="kg-doc-status"
                      value={docStatusFilter}
                      onChange={(e) => setDocStatusFilter(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#D6D0C4] bg-[#FCFBF8] px-3 py-2 text-xs text-[#1B263B] focus:border-[#2E8B8B] focus:bg-white focus:outline-none"
                    >
                      <option value="all">All statuses</option>
                      {availableDocStatuses.map((s) => (
                        <option key={s} value={s}>
                          {s.charAt(0).toUpperCase() + s.slice(1)}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                {hasDocFilters && (
                  <div className="flex items-center justify-between text-xs text-[#526075]">
                    <span>
                      Showing <strong className="text-[#1B263B]">{filteredDocuments.length}</strong> of{' '}
                      {documents.length} documents
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        setDocSearch('');
                        setDocTypeFilter('all');
                        setDocStatusFilter('all');
                      }}
                      className="inline-flex items-center gap-1 font-medium text-[#2E8B8B] hover:underline"
                    >
                      <RotateCcw className="h-3 w-3" aria-hidden="true" />
                      Clear filters
                    </button>
                  </div>
                )}

                {filteredDocuments.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-[#D6D0C4] bg-[#FAF8F4] px-6 py-12 text-center text-sm text-[#526075]">
                    No documents found for the current scope and filters.
                  </div>
                ) : (
                  <div
                    tabIndex={0}
                    role="region"
                    aria-labelledby="kg-docs-table-caption"
                    className="kg-table-wrapper rounded-xl border border-[#E7E2D8]"
                  >
                    <table className="kg-table text-left text-xs">
                      <caption id="kg-docs-table-caption" className="sr-only">
                        Knowledge Graph documents and extraction coverage
                      </caption>
                      <thead className="bg-[#FAF8F4] text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
                        <tr>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Document
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Type
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Status
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3 text-right">
                            Entities
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3 text-right">
                            Relationships
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Assessment
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#F0ECE3] bg-white">
                        {filteredDocuments.map((doc) => {
                          const isSelected = selection?.kind === 'document' && selection.key === doc.key;
                          return (
                            <tr
                              key={doc.key}
                              onClick={() => setSelection({ kind: 'document', key: doc.key })}
                              className={`cursor-pointer transition-colors ${
                                isSelected ? 'bg-[#EBF6F6]' : 'hover:bg-[#FAF8F4]'
                              }`}
                            >
                              <td data-primary="true" className="px-4 py-3 font-medium text-[#1B263B]">
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setSelection({ kind: 'document', key: doc.key });
                                  }}
                                  className="text-left font-semibold text-[#1B263B] hover:text-[#2E8B8B] focus:outline-none focus:underline"
                                >
                                  {doc.filename}
                                </button>
                                {doc.investigationNames.length > 0 && (
                                  <p className="mt-0.5 text-[11px] font-normal text-[#64748B]">
                                    {doc.investigationNames.join(', ')}
                                  </p>
                                )}
                              </td>
                              <td data-label="Type" className="px-4 py-3 uppercase text-[#526075]">
                                {doc.fileType || '—'}
                              </td>
                              <td data-label="Status" className="px-4 py-3">
                                <StatusBadge label={doc.processingStatus} size="sm" />
                              </td>
                              <td data-label="Entities" className="px-4 py-3 text-right font-semibold tabular-nums text-[#1B263B]">
                                {doc.entityCount}
                              </td>
                              <td data-label="Relationships" className="px-4 py-3 text-right font-semibold tabular-nums text-[#1B263B]">
                                {doc.relationshipCount}
                              </td>
                              <td data-label="Assessment" className="px-4 py-3 text-[#526075]">
                                {doc.assessment || doc.documentRole || '—'}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            ) : activeTab === 'entities' ? (
              <div className="space-y-4">
                {/* Entities Filter Bar */}
                <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
                  <div className="md:col-span-2">
                    <label htmlFor="kg-entity-search" className="block text-xs font-medium text-[#526075]">
                      Search entities
                    </label>
                    <div className="relative mt-1">
                      <Search
                        className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#64748B]"
                        aria-hidden="true"
                      />
                      <input
                        id="kg-entity-search"
                        type="search"
                        value={entitySearch}
                        onChange={(e) => setEntitySearch(e.target.value)}
                        placeholder="Search extracted entity name or type..."
                        className="w-full rounded-lg border border-[#D6D0C4] bg-[#FCFBF8] py-2 pl-9 pr-3 text-xs text-[#1B263B] focus:border-[#2E8B8B] focus:bg-white focus:outline-none"
                      />
                    </div>
                  </div>

                  <div>
                    <label htmlFor="kg-entity-type" className="block text-xs font-medium text-[#526075]">
                      Entity type
                    </label>
                    <select
                      id="kg-entity-type"
                      value={entityTypeFilter}
                      onChange={(e) => setEntityTypeFilter(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#D6D0C4] bg-[#FCFBF8] px-3 py-2 text-xs text-[#1B263B] focus:border-[#2E8B8B] focus:bg-white focus:outline-none"
                    >
                      <option value="all">All types</option>
                      {availableEntityTypes.map((t) => (
                        <option key={t} value={t}>
                          {t}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label htmlFor="kg-entity-doc" className="block text-xs font-medium text-[#526075]">
                      Associated document
                    </label>
                    <select
                      id="kg-entity-doc"
                      value={entityDocFilter}
                      onChange={(e) => setEntityDocFilter(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#D6D0C4] bg-[#FCFBF8] px-3 py-2 text-xs text-[#1B263B] focus:border-[#2E8B8B] focus:bg-white focus:outline-none"
                    >
                      <option value="all">All documents</option>
                      {availableEntityDocs.map((docName) => (
                        <option key={docName} value={docName}>
                          {docName}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                {hasEntityFilters && (
                  <div className="flex items-center justify-between text-xs text-[#526075]">
                    <span>
                      Showing <strong className="text-[#1B263B]">{filteredEntities.length}</strong> of{' '}
                      {entities.length} entities
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        setEntitySearch('');
                        setEntityTypeFilter('all');
                        setEntityDocFilter('all');
                      }}
                      className="inline-flex items-center gap-1 font-medium text-[#2E8B8B] hover:underline"
                    >
                      <RotateCcw className="h-3 w-3" aria-hidden="true" />
                      Clear filters
                    </button>
                  </div>
                )}

                {filteredEntities.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-[#D6D0C4] bg-[#FAF8F4] px-6 py-12 text-center text-sm text-[#526075]">
                    No entities match your current search or filter criteria.
                  </div>
                ) : (
                  <div
                    tabIndex={0}
                    role="region"
                    aria-labelledby="kg-entities-table-caption"
                    className="kg-table-wrapper rounded-xl border border-[#E7E2D8]"
                  >
                    <table className="kg-table text-left text-xs">
                      <caption id="kg-entities-table-caption" className="sr-only">
                        Extracted Knowledge Graph entities
                      </caption>
                      <thead className="bg-[#FAF8F4] text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
                        <tr>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Entity Name
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Type
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Associated Documents
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3 text-right">
                            Relationships
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Confidence
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#F0ECE3] bg-white">
                        {filteredEntities.map((ent) => {
                          const isSelected = selection?.kind === 'entity' && selection.id === ent.id;
                          const pal = getEntityPalette(ent.entity_type);
                          const relCount = relCountByEntityId.get(ent.id) || 0;
                          const docs = ent.source_documents || [];

                          return (
                            <tr
                              key={ent.id}
                              onClick={() => setSelection({ kind: 'entity', id: ent.id })}
                              className={`cursor-pointer transition-colors ${
                                isSelected ? 'bg-[#EBF6F6]' : 'hover:bg-[#FAF8F4]'
                              }`}
                            >
                              <td data-primary="true" className="px-4 py-3 font-medium text-[#1B263B]">
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setSelection({ kind: 'entity', id: ent.id });
                                  }}
                                  className="text-left font-semibold text-[#1B263B] hover:text-[#2E8B8B] focus:outline-none focus:underline"
                                >
                                  {ent.name}
                                </button>
                              </td>
                              <td data-label="Type" className="px-4 py-3">
                                <span className={`inline-block rounded px-2 py-0.5 text-[11px] font-semibold ${pal.badge}`}>
                                  {ent.entity_type}
                                </span>
                              </td>
                              <td data-label="Documents" className="px-4 py-3">
                                {docs.length === 0 ? (
                                  <span className="text-[#64748B]">—</span>
                                ) : (
                                  <div className="flex flex-wrap justify-end gap-1 sm:justify-start">
                                    {docs.slice(0, 2).map((d) => (
                                      <span
                                        key={d}
                                        className="max-w-[180px] truncate rounded border border-[#E7E2D8] bg-[#FCFBF8] px-2 py-0.5 text-[11px] text-[#334155]"
                                        title={d}
                                      >
                                        {d}
                                      </span>
                                    ))}
                                    {docs.length > 2 && (
                                      <span className="rounded bg-[#F3F0EA] px-1.5 py-0.5 text-[11px] text-[#526075]">
                                        +{docs.length - 2} more
                                      </span>
                                    )}
                                  </div>
                                )}
                              </td>
                              <td
                                data-label="Relationships"
                                className="px-4 py-3 text-right font-semibold tabular-nums text-[#1B263B]"
                              >
                                {relCount}
                              </td>
                              <td
                                data-label="Confidence"
                                className="px-4 py-3 text-[#64748B]"
                                title="Backend entity records do not store per-entity confidence scores; check individual relationship links."
                              >
                                Not scored
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            ) : (
              /* Relationships Tab */
              <div className="space-y-5">
                {/* Relationships Filter Bar */}
                <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
                  <div className="md:col-span-2">
                    <label htmlFor="kg-rel-search" className="block text-xs font-medium text-[#526075]">
                      Search relationships
                    </label>
                    <div className="relative mt-1">
                      <Search
                        className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#64748B]"
                        aria-hidden="true"
                      />
                      <input
                        id="kg-rel-search"
                        type="search"
                        value={relSearch}
                        onChange={(e) => setRelSearch(e.target.value)}
                        placeholder="Search entity, relation type, or evidence reference..."
                        className="w-full rounded-lg border border-[#D6D0C4] bg-[#FCFBF8] py-2 pl-9 pr-3 text-xs text-[#1B263B] focus:border-[#2E8B8B] focus:bg-white focus:outline-none"
                      />
                    </div>
                  </div>

                  <div>
                    <label htmlFor="kg-rel-type" className="block text-xs font-medium text-[#526075]">
                      Relationship type
                    </label>
                    <select
                      id="kg-rel-type"
                      value={relTypeFilter}
                      onChange={(e) => setRelTypeFilter(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#D6D0C4] bg-[#FCFBF8] px-3 py-2 text-xs text-[#1B263B] focus:border-[#2E8B8B] focus:bg-white focus:outline-none"
                    >
                      <option value="all">All relationship types</option>
                      {availableRelationshipTypes.map((t) => (
                        <option key={t} value={t}>
                          {t}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label htmlFor="kg-rel-conf" className="block text-xs font-medium text-[#526075]">
                      Confidence / Review
                    </label>
                    <select
                      id="kg-rel-conf"
                      value={relConfidenceFilter}
                      onChange={(e) => setRelConfidenceFilter(e.target.value as ConfidenceFilter)}
                      className="mt-1 w-full rounded-lg border border-[#D6D0C4] bg-[#FCFBF8] px-3 py-2 text-xs text-[#1B263B] focus:border-[#2E8B8B] focus:bg-white focus:outline-none"
                    >
                      <option value="all">All scores</option>
                      <option value="high">High (75%+)</option>
                      <option value="medium">Medium (45%–74%)</option>
                      <option value="low">Low (&lt;45%)</option>
                      <option value="possible_match">Possible match only</option>
                    </select>
                  </div>
                </div>

                {/* Guardrail Notice: High confidence != verified */}
                <div className="flex items-start gap-2.5 rounded-xl border border-[#F2E4C8] bg-[#FFFBF2] px-3.5 py-2.5 text-xs text-[#7D4A10]">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>
                    Relationship confidence scores reflect automated extraction strength only and are{' '}
                    <strong>never treated as independent verification</strong>. Inspect the source document or
                    evidence reference before finalizing audit findings.
                  </span>
                </div>

                {hasRelFilters && (
                  <div className="flex items-center justify-between text-xs text-[#526075]">
                    <span>
                      Showing <strong className="text-[#1B263B]">{filteredRelationships.length}</strong> of{' '}
                      {relationships.length} relationships
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        setRelSearch('');
                        setRelTypeFilter('all');
                        setRelConfidenceFilter('all');
                      }}
                      className="inline-flex items-center gap-1 font-medium text-[#2E8B8B] hover:underline"
                    >
                      <RotateCcw className="h-3 w-3" aria-hidden="true" />
                      Clear filters
                    </button>
                  </div>
                )}

                {filteredRelationships.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-[#D6D0C4] bg-[#FAF8F4] px-6 py-12 text-center text-sm text-[#526075]">
                    No relationships match your current criteria.
                  </div>
                ) : (
                  <div
                    tabIndex={0}
                    role="region"
                    aria-labelledby="kg-rels-table-caption"
                    className="kg-table-wrapper rounded-xl border border-[#E7E2D8]"
                  >
                    <table className="kg-table text-left text-xs">
                      <caption id="kg-rels-table-caption" className="sr-only">
                        Knowledge Graph relationships and evidence references
                      </caption>
                      <thead className="bg-[#FAF8F4] text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
                        <tr>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Source Entity
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Relationship Type
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Target Entity
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Confidence
                          </th>
                          <th scope="col" className="border-b border-[#E7E2D8] px-4 py-3">
                            Source Document / Evidence Reference
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#F0ECE3] bg-white">
                        {filteredRelationships.map((rel) => {
                          const isSelected = selection?.kind === 'relationship' && selection.id === rel.id;
                          const src = entityById.get(rel.source_entity_id);
                          const tgt = entityById.get(rel.target_entity_id);
                          const pct = Math.round((rel.confidence || 0) * 100);
                          const sourceRefText =
                            rel.evidence_reference ||
                            src?.source_documents?.[0] ||
                            tgt?.source_documents?.[0] ||
                            '—';

                          return (
                            <tr
                              key={rel.id}
                              onClick={() => setSelection({ kind: 'relationship', id: rel.id })}
                              className={`cursor-pointer transition-colors ${
                                isSelected ? 'bg-[#EBF6F6]' : 'hover:bg-[#FAF8F4]'
                              }`}
                            >
                              <td data-primary="true" className="px-4 py-3 font-medium text-[#1B263B]">
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setSelection({ kind: 'relationship', id: rel.id });
                                  }}
                                  className="text-left font-semibold text-[#1B263B] hover:text-[#2E8B8B] focus:outline-none focus:underline"
                                >
                                  {src?.name || rel.source_entity_id}
                                </button>
                                {src && (
                                  <span className="ml-1.5 text-[10px] font-normal text-[#64748B]">
                                    ({src.entity_type})
                                  </span>
                                )}
                              </td>
                              <td data-label="Relationship" className="px-4 py-3">
                                <div className="flex flex-wrap items-center justify-end gap-1.5 sm:justify-start">
                                  <span className="rounded bg-[#EBF6F6] px-2 py-0.5 text-[11px] font-semibold text-[#1D6B6B]">
                                    {rel.relationship_type}
                                  </span>
                                  {rel.is_possible_match && (
                                    <span className="rounded bg-[#FEF6E6] px-1.5 py-0.5 text-[10px] font-semibold text-[#9A5B13]">
                                      Possible match
                                    </span>
                                  )}
                                </div>
                              </td>
                              <td data-label="Target Entity" className="px-4 py-3 font-medium text-[#1B263B]">
                                <span>{tgt?.name || rel.target_entity_id}</span>
                                {tgt && (
                                  <span className="ml-1.5 text-[10px] font-normal text-[#64748B]">
                                    ({tgt.entity_type})
                                  </span>
                                )}
                              </td>
                              <td data-label="Confidence" className="px-4 py-3">
                                <div className="inline-flex items-center gap-2">
                                  <span className="h-1.5 w-12 overflow-hidden rounded-full bg-[#EEEAE0]">
                                    <span
                                      className={`block h-full rounded-full ${
                                        pct >= 75
                                          ? 'bg-[#2E8B8B]'
                                          : pct >= 45
                                            ? 'bg-[#D49A35]'
                                            : 'bg-[#C8644B]'
                                      }`}
                                      style={{ width: `${Math.min(100, Math.max(5, pct))}%` }}
                                    />
                                  </span>
                                  <span className="font-semibold text-[#1B263B] tabular-nums">{pct}%</span>
                                </div>
                              </td>
                              <td data-label="Evidence Ref" className="px-4 py-3 text-[#526075]">
                                <span className="line-clamp-2" title={sourceRefText}>
                                  {sourceRefText}
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}

                {/* Collapsible Interactive Visual Knowledge Graph Section */}
                <section className="rounded-xl border border-[#E7E2D8] bg-[#FCFBF8] p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-[#E6F4F4] text-[#2E8B8B]">
                        <Network className="h-4 w-4" aria-hidden="true" />
                      </span>
                      <div>
                        <h2 className="text-sm font-bold text-[#1B263B]">Interactive Knowledge Graph</h2>
                        <p className="text-xs text-[#526075]">
                          Zoom, pan, and click any node or edge to inspect connected entities and provenance.
                        </p>
                      </div>
                    </div>

                    <button
                      type="button"
                      aria-expanded={showVisualGraph}
                      onClick={() => setShowVisualGraph((prev) => !prev)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-[#D6D0C4] bg-white px-3 py-1.5 text-xs font-medium text-[#1B263B] hover:bg-[#F7F5EF]"
                    >
                      <Layers className="h-3.5 w-3.5 text-[#2E8B8B]" aria-hidden="true" />
                      {showVisualGraph ? 'Hide graph view' : 'Show graph view'}
                      {showVisualGraph ? (
                        <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                    </button>
                  </div>

                  {showVisualGraph && (
                    <div className="mt-4">
                      <Suspense
                        fallback={
                          <div className="flex h-64 items-center justify-center rounded-xl border border-[#E7E2D8] bg-white text-xs text-[#526075]">
                            <Loader2 className="mr-2 h-4 w-4 animate-spin text-[#2E8B8B]" aria-hidden="true" />
                            Loading interactive graph canvas...
                          </div>
                        }
                      >
                        <KnowledgeGraphCanvas
                          entities={graphEntities}
                          relationships={filteredRelationships}
                          selection={selection}
                          onSelectEntity={(entityId) => setSelection({ kind: 'entity', id: entityId })}
                          onSelectRelationship={(relId) => setSelection({ kind: 'relationship', id: relId })}
                          onClearSelection={() => setSelection(null)}
                        />
                      </Suspense>
                    </div>
                  )}
                </section>
              </div>
            )}
          </div>
        </div>

        {/* Details Panel (Document / Entity / Relationship Inspector) */}
        <KnowledgeGraphDetailsPanel
          selection={selection}
          documents={documents}
          entities={entities}
          relationships={relationships}
          claimsByText={claimsByText}
          investigationNameById={investigationNameById}
          onSelect={setSelection}
          onFilterByDocument={handleFilterByDocument}
        />
      </div>
    </div>
  );
};
