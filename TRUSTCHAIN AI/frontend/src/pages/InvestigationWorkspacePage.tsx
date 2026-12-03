import React, { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { motion } from 'framer-motion';
import { downloadApiFile } from '../services/apiBase';
import {
  UploadCloud,
  Trash2,
  Play,
  Loader2,
  FileText,
  ShieldAlert,
  CheckCircle2,
  X,
  ArrowUpRight,
  Download,
} from 'lucide-react';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  Cell,
} from 'recharts';
import { api } from '../services/api';
import { investigationApi } from '../services/investigationApi';
import { EvidenceGraph, PageContent } from '../types/audit';
import {
  InvestigationFindingItem,
  InvestigationResults,
} from '../types/investigation';
import { StatusBadge } from '../components/StatusBadge';
import { EmptyState } from '../components/EmptyState';
import { AuditAssistantView } from '../features/assistant/AuditAssistantView';
import { DecisionTraceView } from '../features/trace/DecisionTraceView';

type InvTab = 'overview' | 'documents' | 'risks' | 'review' | 'assistant' | 'graph' | 'trace';

const RISK_COLORS: Record<string, string> = {
  Critical: '#C8644B',
  High: '#D49A35',
  Medium: '#4A6FA5',
  Low: '#2E8B8B',
  Informational: '#94A3B8',
};

export const InvestigationWorkspacePage: React.FC = () => {
  const { investigationId } = useParams<{ investigationId: string }>();
  const fileRef = useRef<HTMLInputElement | null>(null);

  const [results, setResults] = useState<InvestigationResults | null>(null);
  const [graph, setGraph] = useState<EvidenceGraph | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<InvTab>('overview');
  const [docRole, setDocRole] = useState('Project Proposal');
  const [uploading, setUploading] = useState(false);
  const [liveLog, setLiveLog] = useState<string[]>([]);
  const [pageModal, setPageModal] = useState<PageContent | null>(null);

  // Approval state
  const [approvalStatus, setApprovalStatus] = useState('In review');
  const [approvalComment, setApprovalComment] = useState('');
  const [approving, setApproving] = useState(false);

  const loadResults = async () => {
    if (!investigationId) return;
    try {
      const res = await investigationApi.getResults(investigationId);
      setResults(res);
      setApprovalStatus(res.investigation.approval_status);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load investigation.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadResults();
  }, [investigationId]);

  useEffect(() => {
    if (tab === 'graph' && investigationId && !graph) {
      investigationApi.getGraph(investigationId).then(setGraph).catch(() => {});
    }
  }, [tab, investigationId, graph]);

  const handleUploadFiles = async (files: FileList | null) => {
    if (!files || !investigationId) return;
    setUploading(true);
    try {
      for (const f of Array.from(files)) {
        await investigationApi.addDocument(investigationId, f, docRole);
      }
      await loadResults();
    } finally {
      setUploading(false);
    }
  };

  const handleAnalyze = async () => {
    if (!investigationId) return;
    setLiveLog(['Starting multi-document investigation pipeline...']);
    await investigationApi.analyzeInvestigation(investigationId);
    await loadResults();

    const es = new EventSource(investigationApi.getStreamUrl(investigationId), {
      withCredentials: true,
    });
    es.addEventListener('stage_started', (ev: MessageEvent) => {
      const p = JSON.parse(ev.data);
      setLiveLog((prev) => [`[Stage] ${p.data.stage_name}: ${p.data.message}`, ...prev]);
    });
    es.addEventListener('finding_discovered', (ev: MessageEvent) => {
      const p = JSON.parse(ev.data);
      setLiveLog((prev) => [`[${p.data.code}] ${p.data.title}`, ...prev]);
    });
    es.addEventListener('audit_completed', () => {
      es.close();
      setGraph(null);
      loadResults();
    });
    es.addEventListener('audit_failed', (ev: MessageEvent) => {
      const p = JSON.parse(ev.data);
      setLiveLog((prev) => [`[Error] ${p.data.error}`, ...prev]);
      es.close();
      loadResults();
    });
  };

  const handleOpenCitation = async (auditId: string, page: number) => {
    const content = await api.getPageContent(auditId, page);
    setPageModal(content);
  };

  const handleFindingReview = async (
    f: InvestigationFindingItem,
    newStatus: string,
    reviewer?: string,
    note?: string
  ) => {
    await investigationApi.reviewFinding(f.id, {
      review_status: newStatus,
      assigned_reviewer: reviewer ?? f.assigned_reviewer ?? 'Lead Reviewer',
      resolution_note: note ?? f.resolution_note ?? undefined,
    });
    await loadResults();
  };

  const handleRiskOverride = async (f: InvestigationFindingItem, newCat: string) => {
    const reason = window.prompt(`Enter justification for overriding ${f.finding_code} to ${newCat}:`);
    if (!reason || reason.trim().length < 3) return;
    await investigationApi.overrideRisk(f.id, newCat, reason.trim());
    await loadResults();
  };

  const handleRecordApproval = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!investigationId) return;
    setApproving(true);
    try {
      await investigationApi.recordApproval(investigationId, approvalStatus, approvalComment);
      setApprovalComment('');
      await loadResults();
    } finally {
      setApproving(false);
    }
  };

  if (loading) {
    return <div className="h-64 animate-pulse rounded-xl border border-[#E7E2D8] bg-white" />;
  }

  if (error || !results) {
    return (
      <EmptyState
        icon={FileText}
        title="Unable to load investigation"
        description={error || 'Investigation record not found.'}
        action={
          <Link
            to="/investigations"
            className="rounded-lg bg-[#23354D] px-4 py-2 text-sm font-semibold text-white"
          >
            Back to Investigations
          </Link>
        }
      />
    );
  }

  const { investigation, findings, approvals } = results;
  const riskCounts = ['Critical', 'High', 'Medium', 'Low', 'Informational'].map((cat) => ({
    category: cat,
    count: findings.filter((f) => f.risk_category === cat).length,
  }));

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
            <span className="font-mono text-xs font-semibold text-[#4A6FA5]">
              {investigation.id}
            </span>
            <StatusBadge label={investigation.assessment || investigation.processing_status} />
            <StatusBadge
              label={`Approval: ${investigation.approval_status}`}
              variant={
                investigation.approval_status === 'Approved'
                  ? 'success'
                  : investigation.approval_status === 'Rejected'
                  ? 'danger'
                  : 'warning'
              }
            />
          </div>
          <h1 className="mt-1.5 text-xl font-bold text-[#1B263B] sm:text-2xl">
            {investigation.name}
          </h1>
          {investigation.description && (
            <p className="mt-0.5 text-xs text-[#526075]">{investigation.description}</p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={() =>
              void downloadApiFile(
                `/api/investigations/${investigation.id}/export/pdf`,
                `investigation-${investigation.id}.pdf`
              )
            }
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#23354D] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#19273A]"
          >
            <Download className="h-3.5 w-3.5" /> PDF Report
          </button>
          <button
            type="button"
            onClick={() =>
              void downloadApiFile(
                `/api/investigations/${investigation.id}/export/json`,
                `investigation-${investigation.id}.json`
              )
            }
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#D8D1C4] bg-[#FCFBF8] px-3 py-2 text-xs font-semibold text-[#1B263B]"
          >
            <Download className="h-3.5 w-3.5" /> JSON
          </button>
          <button
            type="button"
            onClick={() =>
              void downloadApiFile(
                `/api/investigations/${investigation.id}/export/csv`,
                `investigation-${investigation.id}.csv`
              )
            }
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#D8D1C4] bg-[#FCFBF8] px-3 py-2 text-xs font-semibold text-[#1B263B]"
          >
            <Download className="h-3.5 w-3.5" /> CSV
          </button>
          <button
            onClick={handleAnalyze}
            disabled={investigation.documents.length === 0 || investigation.processing_status === 'processing'}
            className="inline-flex items-center gap-2 rounded-lg bg-[#2E8B8B] px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-[#257373] disabled:opacity-50"
          >
            {investigation.processing_status === 'processing' ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Play className="h-4 w-4" />
            )}
            {investigation.processing_status === 'processing'
              ? 'Analyzing Collection...'
              : 'Run Multi-Doc Analysis'}
          </button>
        </div>
      </div>

      {/* Live Log Banner when analyzing */}
      {liveLog.length > 0 && (
        <div className="rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] p-4 space-y-1.5">
          <p className="text-xs font-bold uppercase tracking-wider text-[#355A8A]">
            Live Investigation Activity
          </p>
          <div className="max-h-28 overflow-y-auto space-y-1 text-xs text-[#1B263B]">
            {liveLog.map((line, i) => (
              <p key={i} className="font-mono">
                {line}
              </p>
            ))}
          </div>
        </div>
      )}

      {/* Tabs */}
      <div className="flex gap-1 overflow-x-auto rounded-xl border border-[#E7E2D8] bg-white p-1.5 shadow-card">
        {(
          [
            { key: 'overview', label: `Findings (${findings.length})` },
            { key: 'documents', label: `Documents (${investigation.documents.length})` },
            { key: 'risks', label: 'Risk Intelligence' },
            { key: 'review', label: 'Review & Approval' },
            { key: 'assistant', label: 'AI Audit Assistant' },
            { key: 'graph', label: 'Cross-Doc Graph' },
            { key: 'trace', label: 'Audit Trail' },
          ] as { key: InvTab; label: string }[]
        ).map((t) => (
          <button
            key={t.key}
            onClick={() => setTab(t.key)}
            className={`shrink-0 rounded-lg px-3.5 py-2 text-xs font-semibold transition-all ${
              tab === t.key
                ? 'bg-[#23354D] text-white'
                : 'text-[#526075] hover:bg-[#F7F5EF] hover:text-[#1B263B]'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* DOCUMENTS TAB */}
      {tab === 'documents' && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
            <div className="flex flex-wrap items-center gap-3">
              <select
                value={docRole}
                onChange={(e) => setDocRole(e.target.value)}
                className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-xs font-medium"
              >
                <option value="Project Proposal">Project Proposal</option>
                <option value="Financial Report">Financial Report</option>
                <option value="Vendor Quotation">Vendor Quotation</option>
                <option value="Technical Feasibility">Technical Feasibility</option>
                <option value="Compliance Document">Compliance Document</option>
                <option value="Supporting Reference">Supporting Reference</option>
              </select>
              <input
                ref={fileRef}
                type="file"
                multiple
                accept=".pdf,.docx,.txt,.png,.jpg,.jpeg"
                className="hidden"
                onChange={(e) => handleUploadFiles(e.target.files)}
              />
              <button
                onClick={() => fileRef.current?.click()}
                disabled={uploading}
                className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-4 py-2 text-xs font-semibold text-white hover:bg-[#19273A]"
              >
                <UploadCloud className="h-4 w-4" />
                {uploading ? 'Uploading...' : 'Add Documents'}
              </button>
            </div>
            <span className="text-xs text-[#526075]">
              Upload multiple PDF, DOCX, TXT, or image reports
            </span>
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {investigation.documents.map((doc) => (
              <div
                key={doc.id}
                className="flex items-center justify-between gap-3 rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <FileText className="h-4 w-4 shrink-0 text-[#4A6FA5]" />
                    <p className="truncate text-sm font-semibold text-[#1B263B]">
                      {doc.document_filename}
                    </p>
                  </div>
                  <p className="mt-1 text-xs text-[#526075]">
                    {doc.document_role} &bull; {doc.claims_count} claims &bull;{' '}
                    <StatusBadge label={doc.assessment || doc.processing_status} />
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <Link
                    to={`/audits/${doc.audit_id}/results`}
                    className="inline-flex items-center gap-1 rounded-md border border-[#E0D9CC] px-2.5 py-1 text-xs font-semibold text-[#23354D] hover:bg-[#F7F5EF]"
                  >
                    Open <ArrowUpRight className="h-3 w-3" />
                  </Link>
                  {investigation.processing_status === 'draft' && (
                    <button
                      onClick={async () => {
                        await investigationApi.removeDocument(investigation.id, doc.id);
                        await loadResults();
                      }}
                      className="rounded-md p-1.5 text-[#64748B] hover:text-[#C8644B]"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* OVERVIEW & FINDINGS TAB */}
      {tab === 'overview' && (
        <div className="space-y-4">
          {findings.length > 0 ? (
            findings.map((f) => (
              <div
                key={f.id}
                className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-bold text-[#4A6FA5]">
                      {f.finding_code}
                    </span>
                    <StatusBadge
                      label={`${f.risk_category} (${f.risk_score})`}
                      variant={
                        f.risk_category === 'Critical' || f.risk_category === 'High'
                          ? 'danger'
                          : f.risk_category === 'Medium'
                          ? 'warning'
                          : 'info'
                      }
                    />
                    <StatusBadge label={f.review_status} />
                  </div>
                  <span className="text-xs text-[#526075]">
                    Docs: {f.related_documents.join(' vs ')}
                  </span>
                </div>
                <h3 className="text-base font-semibold text-[#1B263B]">{f.title}</h3>
                <p className="text-sm text-[#526075]">{f.description}</p>
                <p className="text-xs text-[#64748B]">{f.explanation}</p>
                {f.page_references.length > 0 && (
                  <div className="flex flex-wrap gap-2 pt-1">
                    {f.page_references.map((pr, idx) => (
                      <button
                        key={idx}
                        onClick={() => pr.page && handleOpenCitation(pr.audit_id, pr.page)}
                        className="rounded bg-[#EAF1F8] px-2 py-0.5 text-xs font-semibold text-[#355A8A] hover:bg-[#DCE8F5]"
                      >
                        {pr.document} (p.{pr.page ?? '?'})
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ))
          ) : (
            <div className="rounded-xl border border-dashed border-[#E7E2D8] bg-[#FCFBF8] p-10 text-center text-sm text-[#64748B]">
              {investigation.processing_status === 'draft'
                ? 'Add documents in the Documents tab and click "Run Multi-Doc Analysis" to generate cross-document findings.'
                : 'No cross-document contradictions or gaps were flagged.'}
            </div>
          )}
        </div>
      )}

      {/* RISK INTELLIGENCE TAB */}
      {tab === 'risks' && (
        <div className="space-y-6">
          <div className="rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] p-4 text-xs text-[#355A8A]">
            <span className="font-semibold">Transparent Risk Formula: </span>
            Risk Score = 0.30*Impact + 0.25*Severity + 0.20*EvidenceWeakness + 0.15*Uncertainty + 0.10*DecisionRelevance (0-100 scale). Prioritizes reviewer attention; does not represent truth probability.
          </div>

          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
            <h3 className="text-base font-semibold text-[#1B263B]">Risk Distribution</h3>
            <div className="mt-4 h-56">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={riskCounts}>
                  <XAxis dataKey="category" tick={{ fontSize: 12, fill: '#526075' }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 12, fill: '#526075' }} />
                  <Tooltip />
                  <Bar dataKey="count" radius={[6, 6, 0, 0]} maxBarSize={56}>
                    {riskCounts.map((e) => (
                      <Cell key={e.category} fill={RISK_COLORS[e.category]} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="space-y-3">
            {findings.map((f) => (
              <div
                key={f.id}
                className="flex flex-col justify-between gap-3 rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card sm:flex-row sm:items-center"
              >
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-xs font-bold text-[#4A6FA5]">
                      {f.finding_code}
                    </span>
                    <StatusBadge label={`${f.risk_category} (${f.risk_score})`} />
                  </div>
                  <p className="text-sm font-semibold text-[#1B263B]">{f.title}</p>
                  <p className="text-xs text-[#526075]">
                    {f.risk_override_reason || f.risk_rationale}
                  </p>
                </div>
                <select
                  value={f.risk_category}
                  onChange={(e) => handleRiskOverride(f, e.target.value)}
                  className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-1.5 text-xs font-semibold text-[#1B263B]"
                >
                  {['Critical', 'High', 'Medium', 'Low', 'Informational'].map((c) => (
                    <option key={c} value={c}>
                      Override: {c}
                    </option>
                  ))}
                </select>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* REVIEW & APPROVAL TAB */}
      {tab === 'review' && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          <div className="space-y-3 lg:col-span-7">
            <h3 className="text-base font-semibold text-[#1B263B]">Findings Review Queue</h3>
            {findings.map((f) => (
              <div
                key={f.id}
                className="rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card space-y-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-bold text-[#4A6FA5]">
                    {f.finding_code} &bull; {f.risk_category}
                  </span>
                  <StatusBadge label={f.review_status} />
                </div>
                <p className="text-sm font-semibold text-[#1B263B]">{f.title}</p>
                <div className="flex flex-wrap items-center gap-2">
                  {['Open', 'Under review', 'Resolved', 'Rejected', 'Escalated'].map((st) => (
                    <button
                      key={st}
                      onClick={() => handleFindingReview(f, st)}
                      className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                        f.review_status === st
                          ? 'border-[#23354D] bg-[#23354D] text-white'
                          : 'border-[#E0D9CC] bg-[#FCFBF8] text-[#526075] hover:bg-[#F0ECE3]'
                      }`}
                    >
                      {st}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </div>

          <div className="space-y-4 lg:col-span-5">
            <form
              onSubmit={handleRecordApproval}
              className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4"
            >
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-[#2E8B8B]" />
                <h3 className="text-base font-semibold text-[#1B263B]">
                  Human Investigation Approval
                </h3>
              </div>
              <p className="text-xs text-[#526075]">
                Approvals are strictly human decisions recorded in the immutable audit trail (Local Reviewer mode).
              </p>
              <select
                value={approvalStatus}
                onChange={(e) => setApprovalStatus(e.target.value)}
                className="w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
              >
                <option value="Pending review">Pending review</option>
                <option value="In review">In review</option>
                <option value="Approved">Approved</option>
                <option value="Approval with conditions">Approval with conditions</option>
                <option value="Rejected">Rejected</option>
              </select>
              <textarea
                rows={3}
                value={approvalComment}
                onChange={(e) => setApprovalComment(e.target.value)}
                placeholder="Approval rationale or conditions..."
                className="w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
              />
              <button
                type="submit"
                disabled={approving}
                className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-[#23354D] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A]"
              >
                <CheckCircle2 className="h-4 w-4" />
                {approving ? 'Recording...' : 'Record Approval Decision'}
              </button>
            </form>

            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-2.5">
              <h4 className="text-sm font-semibold text-[#1B263B]">Approval History</h4>
              {approvals.length > 0 ? (
                approvals.map((ap) => (
                  <div key={ap.id} className="rounded-lg bg-[#FCFBF8] p-3 text-xs">
                    <p className="font-semibold text-[#1B263B]">
                      {ap.previous_status} &rarr; {ap.new_status}
                    </p>
                    {ap.comment && <p className="mt-0.5 text-[#526075]">{ap.comment}</p>}
                    <p className="mt-1 text-[11px] text-[#64748B]">
                      {ap.reviewer} &bull; {new Date(ap.created_at).toLocaleString()}
                    </p>
                  </div>
                ))
              ) : (
                <p className="text-xs text-[#64748B]">No approval decisions recorded yet.</p>
              )}
            </div>
          </div>
        </div>
      )}

      {/* AI AUDIT ASSISTANT TAB */}
      {tab === 'assistant' && (
        <AuditAssistantView
          scopeType="investigation"
          scopeId={investigation.id}
          documents={investigation.documents.map((d) => ({
            audit_id: d.audit_id,
            document_filename: d.document_filename,
          }))}
          onOpenCitation={handleOpenCitation}
        />
      )}

      {/* CROSS-DOC GRAPH TAB */}
      {tab === 'graph' && (
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
          <h3 className="text-base font-semibold text-[#1B263B]">
            Cross-Document Relationship Graph
          </h3>
          <p className="text-xs text-[#526075]">
            {graph
              ? `${graph.nodes.length} nodes and ${graph.edges.length} cross-document relationships`
              : 'Loading graph...'}
          </p>
          {graph && (
            <div className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {graph.nodes.map((n) => (
                <div
                  key={n.id}
                  className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3 text-xs"
                >
                  <StatusBadge label={n.node_type} />
                  <p className="mt-1 font-semibold text-[#1B263B]">{n.label}</p>
                  {n.subtitle && <p className="mt-0.5 text-[#526075]">{n.subtitle}</p>}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* AUDIT TRAIL TAB */}
      {tab === 'trace' && <DecisionTraceView auditId={investigation.id} />}

      {/* Page Content Modal */}
      {pageModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
          <div className="max-h-[80vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-[#E7E2D8] bg-white p-6 shadow-xl">
            <div className="flex items-center justify-between border-b border-[#F0ECE3] pb-3">
              <h3 className="text-lg font-bold text-[#1B263B]">
                Source Page {pageModal.page_number}
              </h3>
              <button
                onClick={() => setPageModal(null)}
                className="rounded-lg p-1 text-[#526075] hover:bg-[#F7F5EF]"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="mt-4 space-y-3">
              {pageModal.chunks.map((ch) => (
                <div key={ch.chunk_index} className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3 text-sm">
                  {ch.text}
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </motion.div>
  );
};
