import React, { Suspense, lazy, useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  Download,
  ChevronDown,
  ChevronUp,
  FileText,
  GitCompareArrows,
  HelpCircle,
  ListChecks,
  FileSearch,
  Lightbulb,
  Info,
  X,
} from 'lucide-react';
import {
  ResponsiveContainer,
  PieChart,
  Pie,
  Cell,
  Tooltip,
} from 'recharts';
import { api } from '../services/api';
import { cachedFetchJson, downloadApiFile } from '../services/apiBase';
import { AuditIssueItem, AuditResults, ClaimItem, PageContent } from '../types/audit';
import { StatusBadge } from '../components/StatusBadge';
import { EmptyState } from '../components/EmptyState';
import { PageLoadingFallback } from '../components/PageLoadingFallback';

const EvidenceGraphView = lazy(() =>
  import('../features/graph/EvidenceGraphView').then((m) => ({ default: m.EvidenceGraphView }))
);
const SourceProvenanceView = lazy(() =>
  import('../features/provenance/SourceProvenanceView').then((m) => ({
    default: m.SourceProvenanceView,
  }))
);
const DecisionTraceView = lazy(() =>
  import('../features/trace/DecisionTraceView').then((m) => ({ default: m.DecisionTraceView }))
);
const AuditFeedbackView = lazy(() =>
  import('../features/feedback/AuditFeedbackView').then((m) => ({ default: m.AuditFeedbackView }))
);
const AuditAssistantView = lazy(() =>
  import('../features/assistant/AuditAssistantView').then((m) => ({
    default: m.AuditAssistantView,
  }))
);

type TabKey =
  | 'overview'
  | 'claims'
  | 'evidence'
  | 'issues'
  | 'missing'
  | 'recommendations'
  | 'graph'
  | 'provenance'
  | 'trace'
  | 'feedback'
  | 'assistant';

const CLAIM_STATUS_COLORS: Record<string, string> = {
  'Supported by available evidence': '#3A8E6B',
  'Partially supported': '#D49A35',
  'Contradicted by available evidence': '#C8644B',
  'Needs review': '#5B8DBE',
  Unverified: '#94A3B8',
};

export const AuditResultsPage: React.FC = () => {
  const { auditId } = useParams<{ auditId: string }>();
  const [data, setData] = useState<AuditResults | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<TabKey>('overview');

  const [expandedClaims, setExpandedClaims] = useState<Record<string, boolean>>({});
  const [claimCategoryFilter, setClaimCategoryFilter] = useState('all');
  const [claimStatusFilter, setClaimStatusFilter] = useState('all');
  const [selectedIssue, setSelectedIssue] = useState<AuditIssueItem | null>(null);
  const [pageModal, setPageModal] = useState<PageContent | null>(null);
  const [pageLoading, setPageLoading] = useState(false);
  const [qualitySummary, setQualitySummary] = useState<any>(null);

  const openPageContent = async (page: number) => {
    if (!auditId) return;
    setPageLoading(true);
    try {
      const content = await api.getPageContent(auditId, page);
      setPageModal(content);
    } catch {
      setPageModal({ audit_id: auditId, page_number: page, chunks: [] });
    } finally {
      setPageLoading(false);
    }
  };

  useEffect(() => {
    if (!auditId) return;
    let active = true;
    setLoading(true);
    api
      .getAuditResults(auditId)
      .then((res) => {
        if (active) {
          setData(res);
          setError(null);
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Failed to load audit results');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    cachedFetchJson<any>(`/api/audits/${auditId}/quality-summary`, { ttlMs: 30_000 })
      .then((qs) => {
        if (active && qs) setQualitySummary(qs);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [auditId]);

  const evidenceByClaim = useMemo(() => {
    const map: Record<string, AuditResults['evidence']> = {};
    if (!data) return map;
    for (const ev of data.evidence) {
      if (!map[ev.claim_id]) map[ev.claim_id] = [];
      map[ev.claim_id].push(ev);
    }
    return map;
  }, [data]);

  const claimCategories = useMemo(() => {
    if (!data) return [];
    return Array.from(new Set(data.claims.map((c) => c.category)));
  }, [data]);

  const filteredClaims = useMemo(() => {
    if (!data) return [];
    return data.claims.filter((c) => {
      if (claimCategoryFilter !== 'all' && c.category !== claimCategoryFilter) return false;
      if (claimStatusFilter !== 'all' && c.status !== claimStatusFilter) return false;
      return true;
    });
  }, [data, claimCategoryFilter, claimStatusFilter]);

  const summary = (data?.audit.summary_data || {}) as Record<string, number | string>;
  const pieData = useMemo(
    () =>
      [
        { name: 'Supported by available evidence', value: Number(summary.supported_claims || 0) },
        { name: 'Partially supported', value: Number(summary.partially_supported_claims || 0) },
        { name: 'Contradicted by available evidence', value: Number(summary.contradicted_claims || 0) },
        { name: 'Needs review', value: Number(summary.needs_review_claims || 0) },
        { name: 'Unverified', value: Number(summary.unverified_claims || 0) },
      ].filter((d) => d.value > 0),
    [
      summary.supported_claims,
      summary.partially_supported_claims,
      summary.contradicted_claims,
      summary.needs_review_claims,
      summary.unverified_claims,
    ]
  );

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-28 animate-pulse rounded-xl border border-[#E7E2D8] bg-white" />
        <div className="h-80 animate-pulse rounded-xl border border-[#E7E2D8] bg-white" />
      </div>
    );
  }

  if (error || !data) {
    return (
      <EmptyState
        icon={FileText}
        title="Unable to load audit results"
        description={error || 'Audit record not found.'}
        action={
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="rounded-lg border border-[#D8D1C4] bg-white px-4 py-2 text-sm font-semibold text-[#23354D] hover:bg-[#FCFBF8]"
            >
              Retry
            </button>
            <Link
              to="/"
              className="rounded-lg bg-[#23354D] px-4 py-2 text-sm font-semibold text-white"
            >
              Back to Dashboard
            </Link>
          </div>
        }
      />
    );
  }

  const { audit, claims, evidence, issues, missing_information } = data;

  const toggleClaim = (id: string) => {
    setExpandedClaims((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const tabs: { key: TabKey; label: string; count?: number }[] = [
    { key: 'overview', label: 'Overview' },
    { key: 'claims', label: 'Claims', count: claims.length },
    { key: 'evidence', label: 'Evidence', count: evidence.length },
    { key: 'issues', label: 'Issues', count: issues.length },
    { key: 'missing', label: 'Missing Information', count: missing_information.length },
    { key: 'recommendations', label: 'Recommendations', count: audit.recommendations.length },
    { key: 'graph', label: 'Evidence Graph' },
    { key: 'provenance', label: 'Source Provenance' },
    { key: 'trace', label: 'Decision Trace' },
    { key: 'feedback', label: 'Feedback' },
    { key: 'assistant', label: 'AI Assistant' },
  ];

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      {/* Header */}
      <div className="flex flex-col justify-between gap-4 rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card sm:flex-row sm:items-center">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs font-semibold text-[#526075]">{audit.id}</span>
            <span className="text-[#D8D1C4]">&bull;</span>
            <span className="text-xs text-[#526075]">
              {new Date(audit.upload_timestamp).toLocaleString()}
            </span>
            <span className="text-[#D8D1C4]">&bull;</span>
            <span className="text-xs uppercase text-[#526075]">
              {audit.file_type} ({audit.page_count || '?'} pages)
            </span>
            {audit.analysis_mode === 'heuristic_fallback' && (
              <span className="rounded-full bg-[#FBF3E2] px-2.5 py-0.5 text-[11px] font-medium text-[#9A6A16]">
                Heuristic Fallback Mode
              </span>
            )}
          </div>
          <h1 className="mt-1.5 text-xl font-bold text-[#1B263B] sm:text-2xl">
            {audit.document_filename}
          </h1>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <StatusBadge label={audit.assessment || audit.processing_status} size="md" />
          <button
            type="button"
            onClick={() => void downloadApiFile(`/api/audits/${audit.id}/export/pdf`, `audit-${audit.id}.pdf`)}
            className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-3.5 py-2 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-[#19273A]"
          >
            <Download className="h-4 w-4" />
            Export PDF
          </button>
          <button
            type="button"
            onClick={() => void downloadApiFile(`/api/audits/${audit.id}/export`, `audit-${audit.id}.json`)}
            className="inline-flex items-center gap-2 rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3.5 py-2 text-xs font-semibold text-[#23354D] transition-colors hover:bg-[#F0ECE3]"
          >
            <Download className="h-4 w-4" />
            Export JSON
          </button>
          <button
            type="button"
            onClick={() => void downloadApiFile(`/api/audits/${audit.id}/export/csv`, `audit-${audit.id}.csv`)}
            className="inline-flex items-center gap-2 rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3.5 py-2 text-xs font-semibold text-[#23354D] transition-colors hover:bg-[#F0ECE3]"
          >
            <Download className="h-4 w-4" />
            Export CSV
          </button>
        </div>
      </div>

      {/* Navigation Tabs */}
      <div className="flex gap-1 overflow-x-auto rounded-xl border border-[#E7E2D8] bg-white p-1.5 shadow-card">
        {tabs.map((tab) => {
          const isActive = activeTab === tab.key;
          return (
            <button
              key={tab.key}
              onClick={() => setActiveTab(tab.key)}
              className={`inline-flex shrink-0 items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-semibold transition-all ${
                isActive
                  ? 'bg-[#23354D] text-white shadow-sm'
                  : 'text-[#526075] hover:bg-[#F7F5EF] hover:text-[#1B263B]'
              }`}
            >
              <span>{tab.label}</span>
              {tab.count !== undefined && (
                <span
                  className={`rounded-full px-1.5 py-0.5 text-[10px] tabular-nums ${
                    isActive ? 'bg-white/20 text-white' : 'bg-[#EFEAE0] text-[#526075]'
                  }`}
                >
                  {tab.count}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {/* OVERVIEW TAB */}
      {activeTab === 'overview' && (
        <div className="space-y-6">
          {/* Summary KPI Strip */}
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
            {[
              { label: 'Total Claims', value: claims.length, color: 'text-[#1B263B]' },
              { label: 'Supported', value: Number(summary.supported_claims || 0), color: 'text-[#3A8E6B]' },
              { label: 'Contradictions', value: issues.length, color: 'text-[#C8644B]' },
              { label: 'Missing Info', value: missing_information.length, color: 'text-[#D49A35]' },
              {
                label: 'Evidence Coverage',
                value: `${Number(summary.evidence_coverage_pct || 0)}%`,
                color: 'text-[#2E8B8B]',
              },
            ].map((item) => (
              <div
                key={item.label}
                className="rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card"
              >
                <p className="text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
                  {item.label}
                </p>
                <p className={`mt-1.5 text-2xl font-bold tabular-nums ${item.color}`}>
                  {item.value}
                </p>
              </div>
            ))}
          </div>

          {/* Explainable Quality Summary */}
          {qualitySummary && (
            <div className="rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] p-4 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-xs font-bold uppercase tracking-wider text-[#23354D]">
                  Explainable Investigation Quality &amp; Provenance Summary
                </h3>
                <span className="text-[11px] text-[#526075]">
                  Duration: {qualitySummary.processing_duration_seconds ?? 'N/A'}s &bull; Est. Cost: ${qualitySummary.estimated_cost_usd?.toFixed(4)}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-6">
                <div className="rounded-lg bg-white p-2.5 border border-[#E7E2D8]">
                  <span className="text-[#526075]">AI-Generated</span>
                  <p className="font-bold text-[#1B263B] tabular-nums">{qualitySummary.finding_provenance?.ai_generated ?? 0}</p>
                </div>
                <div className="rounded-lg bg-white p-2.5 border border-[#E7E2D8]">
                  <span className="text-[#526075]">Evidence-Supported</span>
                  <p className="font-bold text-[#3A8E6B] tabular-nums">{qualitySummary.finding_provenance?.evidence_supported ?? 0}</p>
                </div>
                <div className="rounded-lg bg-white p-2.5 border border-[#E7E2D8]">
                  <span className="text-[#526075]">Indep. Verified</span>
                  <p className="font-bold text-[#2E8B8B] tabular-nums">{qualitySummary.finding_provenance?.independently_verified ?? 0}</p>
                </div>
                <div className="rounded-lg bg-white p-2.5 border border-[#E7E2D8]">
                  <span className="text-[#526075]">Human-Confirmed</span>
                  <p className="font-bold text-[#4A6FA5] tabular-nums">{qualitySummary.finding_provenance?.human_confirmed ?? 0}</p>
                </div>
                <div className="rounded-lg bg-white p-2.5 border border-[#E7E2D8]">
                  <span className="text-[#526075]">Unresolved</span>
                  <p className="font-bold text-[#D49A35] tabular-nums">{qualitySummary.finding_provenance?.unresolved ?? 0}</p>
                </div>
                <div className="rounded-lg bg-white p-2.5 border border-[#E7E2D8]">
                  <span className="text-[#526075]">Rejected</span>
                  <p className="font-bold text-[#C8644B] tabular-nums">{qualitySummary.finding_provenance?.rejected ?? 0}</p>
                </div>
              </div>
              <p className="text-[11px] text-[#526075]">{qualitySummary.limitations_note}</p>
            </div>
          )}

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
            {/* Claim Status Breakdown */}
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
              <h3 className="text-base font-semibold text-[#1B263B]">Claim Evidence Alignment</h3>
              <p className="text-xs text-[#526075]">Evidence-relative status distribution</p>
              <div className="mt-4 h-56">
                {pieData.length > 0 ? (
                  <ResponsiveContainer width="100%" height="100%">
                    <PieChart>
                      <Pie
                        data={pieData}
                        dataKey="value"
                        nameKey="name"
                        innerRadius={50}
                        outerRadius={80}
                        paddingAngle={3}
                      >
                        {pieData.map((entry) => (
                          <Cell
                            key={entry.name}
                            fill={CLAIM_STATUS_COLORS[entry.name] || '#4A6FA5'}
                          />
                        ))}
                      </Pie>
                      <Tooltip />
                    </PieChart>
                  </ResponsiveContainer>
                ) : (
                  <div className="flex h-full items-center justify-center text-xs text-[#64748B]">
                    No claims extracted.
                  </div>
                )}
              </div>
              <div className="mt-2 space-y-1.5">
                {pieData.map((d) => (
                  <div key={d.name} className="flex items-center justify-between text-xs">
                    <span className="flex items-center gap-2 text-[#526075]">
                      <span
                        className="h-2.5 w-2.5 rounded-full"
                        style={{ backgroundColor: CLAIM_STATUS_COLORS[d.name] }}
                      />
                      {d.name}
                    </span>
                    <span className="font-semibold text-[#1B263B] tabular-nums">{d.value}</span>
                  </div>
                ))}
              </div>
            </div>

            {/* Explainability & Key Concerns */}
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card lg:col-span-2 space-y-4">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <h3 className="text-base font-semibold text-[#1B263B]">
                    Audit Assessment & Methodology
                  </h3>
                  <p className="mt-1 text-xs text-[#526075]">
                    {String(
                      summary.methodology_note ||
                        'Statuses reflect internal evidence alignment within the uploaded document only.'
                    )}
                  </p>
                </div>
                <StatusBadge label={audit.assessment || 'Review required'} size="md" />
              </div>

              <div className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-4">
                <p className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
                  Document Extraction &amp; Model Engines
                </p>
                <div className="mt-2 flex flex-wrap gap-2 text-xs">
                  <span className="rounded-md bg-[#EAF1F8] px-2.5 py-1 font-medium text-[#355A8A]">
                    Retrieval: {audit.embedding_model || 'tfidf'}
                  </span>
                  <span className="rounded-md bg-[#E6F3F3] px-2.5 py-1 font-medium text-[#2E8B8B]">
                    NLI: {audit.nli_model || 'heuristic'}
                  </span>
                  <span className="rounded-md bg-[#EFEAE0] px-2.5 py-1 font-medium text-[#1B263B]">
                    OCR: {audit.extraction_quality?.ocr_used ? `Active (${String(audit.extraction_quality.ocr_engine || 'OCR')})` : 'Text-native / Not required'}
                  </span>
                </div>
                {Array.isArray(audit.extraction_quality?.warnings) &&
                  (audit.extraction_quality?.warnings as string[]).length > 0 && (
                    <p className="mt-2 text-xs text-[#9A6A16]">
                      Extraction Warning: {(audit.extraction_quality?.warnings as string[])[0]}
                    </p>
                  )}
              </div>

              <div className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-4">
                <p className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
                  Key Concerns & Priority Findings
                </p>
                {issues.length > 0 ? (
                  <ul className="mt-2.5 space-y-2">
                    {issues.slice(0, 4).map((iss) => (
                      <li key={iss.id} className="flex items-start gap-2.5 text-sm">
                        <GitCompareArrows className="mt-0.5 h-4 w-4 shrink-0 text-[#C8644B]" />
                        <div>
                          <span className="font-semibold text-[#1B263B]">{iss.title}: </span>
                          <span className="text-[#526075]">{iss.description}</span>
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="mt-2 text-sm text-[#526075]">
                    No internal numerical or timeline contradictions were detected across pages.
                  </p>
                )}
              </div>

              <div className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-4">
                <p className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
                  Top Review Recommendations
                </p>
                <ul className="mt-2.5 space-y-2">
                  {audit.recommendations.slice(0, 3).map((rec, i) => (
                    <li key={i} className="flex items-start gap-2.5 text-sm">
                      <Lightbulb className="mt-0.5 h-4 w-4 shrink-0 text-[#D49A35]" />
                      <div>
                        <span className="font-semibold text-[#1B263B]">{rec.title} — </span>
                        <span className="text-[#526075]">{rec.action}</span>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* CLAIMS TAB */}
      {activeTab === 'claims' && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card">
            <div className="flex flex-wrap items-center gap-3">
              <select
                value={claimCategoryFilter}
                onChange={(e) => setClaimCategoryFilter(e.target.value)}
                className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-1.5 text-xs font-medium text-[#1B263B]"
              >
                <option value="all">All Categories</option>
                {claimCategories.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>
              <select
                value={claimStatusFilter}
                onChange={(e) => setClaimStatusFilter(e.target.value)}
                className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-1.5 text-xs font-medium text-[#1B263B]"
              >
                <option value="all">All Statuses</option>
                <option value="Supported by available evidence">Supported by available evidence</option>
                <option value="Partially supported">Partially supported</option>
                <option value="Contradicted by available evidence">Contradicted by available evidence</option>
                <option value="Needs review">Needs review</option>
                <option value="Unverified">Unverified</option>
              </select>
            </div>
            <span className="text-xs text-[#526075]">
              Showing {filteredClaims.length} of {claims.length} claims
            </span>
          </div>

          {filteredClaims.length > 0 ? (
            <div className="space-y-3">
              {filteredClaims.map((claim: ClaimItem) => {
                const isExpanded = !!expandedClaims[claim.id];
                const linkedEvidence = evidenceByClaim[claim.id] || [];
                return (
                  <div
                    key={claim.id}
                    className="rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card transition-shadow hover:shadow-cardHover"
                  >
                    <div
                      onClick={() => toggleClaim(claim.id)}
                      className="flex cursor-pointer items-start justify-between gap-4"
                    >
                      <div className="space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs font-bold text-[#4A6FA5]">
                            {claim.claim_code}
                          </span>
                          <StatusBadge label={claim.category} variant="default" />
                          <StatusBadge label={claim.status} />
                          <StatusBadge label={`Priority: ${claim.priority}`} variant={claim.priority === 'high' ? 'danger' : 'neutral'} />
                          {claim.page_number ? (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                openPageContent(claim.page_number!);
                              }}
                              className="rounded bg-[#EAF1F8] px-2 py-0.5 text-xs font-semibold text-[#355A8A] hover:bg-[#DCE8F5]"
                            >
                              Page {claim.page_number}
                            </button>
                          ) : (
                            <span className="text-xs text-[#526075]">Page ?</span>
                          )}
                          <span className="text-xs text-[#526075]">
                            &bull; {claim.evidence_count} evidence match(es)
                          </span>
                        </div>
                        <p className="text-sm font-medium leading-relaxed text-[#1B263B]">
                          {claim.text}
                        </p>
                      </div>
                      <button className="mt-1 rounded-md p-1 text-[#526075] hover:bg-[#F7F5EF]">
                        {isExpanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                      </button>
                    </div>

                    {isExpanded && (
                      <div className="mt-4 space-y-3 border-t border-[#F0ECE3] pt-4 text-xs">
                        {claim.explanation && (
                          <div className="rounded-lg bg-[#FCFBF8] p-3 text-[#526075]">
                            <span className="font-semibold text-[#1B263B]">Explainability: </span>
                            {claim.explanation}
                          </div>
                        )}
                        {claim.original_context && (
                          <div>
                            <span className="font-semibold text-[#1B263B]">Original Context: </span>
                            <p className="mt-1 rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-2.5 italic text-[#526075]">
                              "{claim.original_context}"
                            </p>
                          </div>
                        )}
                        {claim.numerical_values.length > 0 && (
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-semibold text-[#1B263B]">Extracted Figures:</span>
                            {claim.numerical_values.map((nv, idx) => (
                              <span
                                key={idx}
                                className="rounded-md bg-[#EAF1F8] px-2 py-0.5 font-mono text-[11px] font-semibold text-[#355A8A]"
                              >
                                {nv.raw}
                              </span>
                            ))}
                          </div>
                        )}
                        {linkedEvidence.length > 0 && (
                          <div className="space-y-2 pt-1">
                            <span className="font-semibold text-[#1B263B]">
                              Matched Evidence ({linkedEvidence.length}):
                            </span>
                            {linkedEvidence.map((ev) => (
                              <div
                                key={ev.id}
                                className="rounded-lg border border-[#E7E2D8] bg-white p-3"
                              >
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <span className="font-mono font-semibold text-[#526075]">
                                    {ev.evidence_code} &bull; Page {ev.page_number ?? '?'} &bull; Hybrid{' '}
                                    {((ev.hybrid_score ?? ev.similarity_score) * 100).toFixed(0)}%
                                  </span>
                                  <div className="flex items-center gap-1.5">
                                    {ev.nli_label && (
                                      <StatusBadge
                                        label={`NLI: ${ev.nli_label}`}
                                        variant={
                                          ev.nli_label === 'Entailment'
                                            ? 'success'
                                            : ev.nli_label === 'Contradiction'
                                            ? 'danger'
                                            : 'neutral'
                                        }
                                      />
                                    )}
                                    <StatusBadge label={ev.relationship_type} />
                                  </div>
                                </div>
                                <p className="mt-1.5 text-[#1B263B]">{ev.evidence_text}</p>
                                {ev.rationale && (
                                  <p className="mt-1 text-[11px] text-[#64748B]">{ev.rationale}</p>
                                )}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          ) : (
            <EmptyState
              icon={ListChecks}
              title="No matching claims"
              description="Try clearing the category or status filters to see all extracted claims."
            />
          )}
        </div>
      )}

      {/* EVIDENCE TAB */}
      {activeTab === 'evidence' && (
        <div className="space-y-4">
          {evidence.length > 0 ? (
            evidence.map((ev) => (
              <div
                key={ev.id}
                className="rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-bold text-[#2E8B8B]">
                      {ev.evidence_code}
                    </span>
                    <StatusBadge label={ev.relationship_type} />
                    {ev.nli_label && (
                      <StatusBadge
                        label={`NLI: ${ev.nli_label}`}
                        variant={
                          ev.nli_label === 'Entailment'
                            ? 'success'
                            : ev.nli_label === 'Contradiction'
                            ? 'danger'
                            : 'neutral'
                        }
                      />
                    )}
                    <span className="text-xs text-[#526075]">
                      Page {ev.page_number ?? '?'} &bull; Hybrid {((ev.hybrid_score ?? ev.similarity_score) * 100).toFixed(0)}%
                      {ev.semantic_score !== null && ev.semantic_score !== undefined
                        ? ` (TF-IDF ${((ev.tfidf_score ?? 0) * 100).toFixed(0)}% / Sem ${(ev.semantic_score * 100).toFixed(0)}%)`
                        : ''}
                    </span>
                  </div>
                  <span className="text-[11px] font-medium text-[#64748B]">
                    {ev.retrieval_method || ev.verification_status}
                  </span>
                </div>
                {ev.claim_text && (
                  <p className="mt-2 rounded-md bg-[#F7F5EF] px-3 py-1.5 text-xs text-[#526075]">
                    <span className="font-semibold text-[#1B263B]">{ev.claim_code}: </span>
                    {ev.claim_text}
                  </p>
                )}
                <p className="mt-2.5 text-sm leading-relaxed text-[#1B263B]">{ev.evidence_text}</p>
                {ev.rationale && (
                  <p className="mt-2 flex items-center gap-1.5 text-xs text-[#526075]">
                    <Info className="h-3.5 w-3.5 shrink-0 text-[#4A6FA5]" />
                    {ev.rationale}
                  </p>
                )}
              </div>
            ))
          ) : (
            <EmptyState
              icon={FileSearch}
              title="No evidence matches recorded"
              description="No internal chunks met the retrieval similarity threshold for the extracted claims."
            />
          )}
        </div>
      )}

      {/* ISSUES / CONTRADICTIONS TAB */}
      {activeTab === 'issues' && (
        <div className="space-y-4">
          {issues.length > 0 ? (
            issues.map((iss) => (
              <div
                key={iss.id}
                onClick={() => setSelectedIssue(iss)}
                className="cursor-pointer rounded-xl border border-[#E7E2D8] border-l-4 border-l-[#C8644B] bg-white p-5 shadow-card transition-all hover:shadow-cardHover"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5">
                    <span className="font-mono text-xs font-bold text-[#C8644B]">
                      {iss.issue_code}
                    </span>
                    <StatusBadge label={iss.issue_type} variant="danger" />
                    <StatusBadge label={iss.priority} />
                  </div>
                  <span className="text-xs font-medium text-[#526075]">
                    Pages: {iss.page_references.join(', ') || 'N/A'}
                  </span>
                </div>
                <h3 className="mt-2 text-base font-semibold text-[#1B263B]">{iss.title}</h3>
                <p className="mt-1 text-sm text-[#526075]">{iss.description}</p>
                <p className="mt-2 text-xs text-[#64748B]">{iss.explanation}</p>

                {iss.conflicting_values.length > 0 && (
                  <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
                    {iss.conflicting_values.map((cv, idx) => (
                      <div
                        key={idx}
                        className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3 text-xs"
                      >
                        <div className="flex items-center justify-between font-semibold text-[#1B263B]">
                          <span>{cv.claim_code} (Page {cv.page ?? '?'})</span>
                          <span className="rounded bg-[#FCECE8] px-2 py-0.5 font-mono text-[#A84832]">
                            {cv.value}
                          </span>
                        </div>
                        <p className="mt-1.5 text-[#526075]">{cv.excerpt}</p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))
          ) : (
            <EmptyState
              icon={GitCompareArrows}
              title="No contradictions detected"
              description="TrustChain AI did not detect conflicting numerical values, dates, or statements across pages."
            />
          )}
        </div>
      )}

      {/* MISSING INFORMATION TAB */}
      {activeTab === 'missing' && (
        <div className="space-y-4">
          {missing_information.length > 0 ? (
            missing_information.map((gap) => (
              <div
                key={gap.id}
                className="rounded-xl border border-[#E7E2D8] border-l-4 border-l-[#D49A35] bg-white p-5 shadow-card"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-xs font-bold text-[#9A6A16]">
                      {gap.gap_code}
                    </span>
                    <StatusBadge label={gap.category} variant="warning" />
                    <StatusBadge label={`Priority: ${gap.priority}`} />
                  </div>
                  <span className="text-xs italic text-[#64748B]">{gap.availability_note}</span>
                </div>
                <h3 className="mt-2 text-base font-semibold text-[#1B263B]">{gap.title}</h3>
                <p className="mt-1 text-sm text-[#526075]">{gap.description}</p>
                <div className="mt-3 rounded-lg bg-[#FCFBF8] p-3 text-xs text-[#526075]">
                  <span className="font-semibold text-[#1B263B]">Why it matters: </span>
                  {gap.why_it_matters}
                </div>
              </div>
            ))
          ) : (
            <EmptyState
              icon={HelpCircle}
              title="No major information gaps flagged"
              description="The analyzed document covered the baseline methodology, calculation, reference, and validation checks."
            />
          )}
        </div>
      )}

      {/* RECOMMENDATIONS TAB */}
      {activeTab === 'recommendations' && (
        <div className="space-y-3">
          {audit.recommendations.map((rec, idx) => (
            <div
              key={idx}
              className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <StatusBadge label={rec.category} variant="info" />
                  <StatusBadge label={`Priority: ${rec.priority}`} />
                </div>
                {rec.page_references?.length > 0 && (
                  <span className="text-xs text-[#526075]">
                    Pages: {rec.page_references.join(', ')}
                  </span>
                )}
              </div>
              <h3 className="mt-2 text-base font-semibold text-[#1B263B]">{rec.title}</h3>
              <p className="mt-1 text-sm text-[#526075]">{rec.action}</p>
            </div>
          ))}
        </div>
      )}

      {/* PHASE 2 TABS */}
      {(activeTab === 'graph' ||
        activeTab === 'provenance' ||
        activeTab === 'trace' ||
        activeTab === 'feedback' ||
        activeTab === 'assistant') && (
        <Suspense fallback={<PageLoadingFallback label="Loading audit view..." compact />}>
          {activeTab === 'graph' && (
            <EvidenceGraphView auditId={audit.id} onOpenPage={openPageContent} />
          )}
          {activeTab === 'provenance' && (
            <SourceProvenanceView auditId={audit.id} onOpenPage={openPageContent} />
          )}
          {activeTab === 'trace' && <DecisionTraceView auditId={audit.id} />}
          {activeTab === 'feedback' && <AuditFeedbackView results={data} />}
          {activeTab === 'assistant' && (
            <AuditAssistantView
              scopeType="audit"
              scopeId={audit.id}
              onOpenCitation={(_, page) => openPageContent(page)}
            />
          )}
        </Suspense>
      )}

      {/* Page Content Inspector Modal */}
      {(pageModal || pageLoading) && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
          <div className="max-h-[80vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-[#E7E2D8] bg-white p-6 shadow-xl">
            <div className="flex items-center justify-between border-b border-[#F0ECE3] pb-3">
              <div>
                <span className="font-mono text-xs font-semibold text-[#2E8B8B]">
                  {audit.document_filename}
                </span>
                <h3 className="text-lg font-bold text-[#1B263B]">
                  Source Content — Page {pageModal?.page_number ?? '...'}
                </h3>
              </div>
              <button
                onClick={() => setPageModal(null)}
                className="rounded-lg p-1 text-[#526075] hover:bg-[#F7F5EF]"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="mt-4 space-y-3">
              {pageLoading ? (
                <div className="h-32 animate-pulse rounded-lg bg-[#F7F5EF]" />
              ) : pageModal && pageModal.chunks.length > 0 ? (
                pageModal.chunks.map((ch) => (
                  <div
                    key={ch.chunk_index}
                    className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3.5 text-sm leading-relaxed text-[#1B263B]"
                  >
                    <p className="mb-1 font-mono text-[11px] font-semibold text-[#526075]">
                      Chunk #{ch.chunk_index}
                      {ch.section_title ? ` • ${ch.section_title}` : ''}
                    </p>
                    <p>{ch.text}</p>
                  </div>
                ))
              ) : (
                <p className="text-sm text-[#526075]">
                  No extracted text chunks were stored for this page.
                </p>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Issue Inspection Modal */}
      {selectedIssue && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
          <div className="w-full max-w-2xl rounded-2xl border border-[#E7E2D8] bg-white p-6 shadow-xl">
            <div className="flex items-start justify-between gap-4">
              <div>
                <span className="font-mono text-xs font-bold text-[#C8644B]">
                  {selectedIssue.issue_code} &bull; {selectedIssue.issue_type}
                </span>
                <h3 className="mt-1 text-lg font-bold text-[#1B263B]">{selectedIssue.title}</h3>
              </div>
              <button
                onClick={() => setSelectedIssue(null)}
                className="rounded-lg p-1 text-[#526075] hover:bg-[#F7F5EF]"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <p className="mt-3 text-sm text-[#526075]">{selectedIssue.explanation}</p>
            {selectedIssue.what_to_review && (
              <div className="mt-4 rounded-lg border border-[#DCE5EE] bg-[#F7FAFC] p-3.5 text-xs text-[#1B263B]">
                <span className="font-semibold">Recommended Reviewer Action: </span>
                {selectedIssue.what_to_review}
              </div>
            )}
            <div className="mt-5 flex justify-end">
              <button
                onClick={() => setSelectedIssue(null)}
                className="rounded-lg bg-[#23354D] px-4 py-2 text-xs font-semibold text-white"
              >
                Close Inspector
              </button>
            </div>
          </div>
        </div>
      )}
    </motion.div>
  );
};
