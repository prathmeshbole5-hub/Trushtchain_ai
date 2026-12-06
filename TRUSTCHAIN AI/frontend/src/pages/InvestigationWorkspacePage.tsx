import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { motion } from 'framer-motion';
import { downloadApiFile } from '../services/apiBase';
import {
  UploadCloud,
  Trash2,
  Play,
  Pause,
  RotateCcw,
  Square,
  Loader2,
  FileText,
  ShieldAlert,
  ShieldCheck,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Bot,
  X,
  ArrowUpRight,
  Download,
  Eye,
  Cpu,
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
import { subscribeSseStream } from '../services/sseClient';
import { EvidenceGraph, PageContent } from '../types/audit';
import {
  InvestigationFindingItem,
  InvestigationResults,
} from '../types/investigation';
import { StatusBadge } from '../components/StatusBadge';
import { EmptyState } from '../components/EmptyState';
import { AuditAssistantView } from '../features/assistant/AuditAssistantView';
import { DecisionTraceView } from '../features/trace/DecisionTraceView';
import { FindingDetailsDialog } from '../features/findings/FindingDetailsDialog';

type InvTab = 'overview' | 'orchestrator' | 'documents' | 'risks' | 'review' | 'assistant' | 'graph' | 'trace';
type FindingFilter = 'all' | 'cross_doc_contradiction' | 'cross_doc_evidence' | 'cross_doc_neutral' | 'cross_doc_missing_info' | 'unsupported_claim';

const RISK_COLORS: Record<string, string> = {
  Critical: '#C8644B',
  High: '#D49A35',
  Medium: '#4A6FA5',
  Low: '#2E8B8B',
  Informational: '#94A3B8',
};

export const InvestigationWorkspacePage: React.FC = () => {
  const { investigationId } = useParams<{ investigationId: string }>();
  const [searchParams] = useSearchParams();
  const fileRef = useRef<HTMLInputElement | null>(null);
  const pageDialogRef = useRef<HTMLDialogElement | null>(null);
  const pageModalTitleId = useId();

  const initialTab = searchParams.get('tab') === 'orchestrator' ? 'orchestrator' : 'overview';

  const [results, setResults] = useState<InvestigationResults | null>(null);
  const [graph, setGraph] = useState<EvidenceGraph | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [tab, setTab] = useState<InvTab>(initialTab);
  const [findingFilter, setFindingFilter] = useState<FindingFilter>('all');
  const [docRole, setDocRole] = useState('Project Proposal');
  const [uploading, setUploading] = useState(false);
  const [orchBusy, setOrchBusy] = useState(false);
  const [liveLog, setLiveLog] = useState<string[]>([]);
  const [pageModal, setPageModal] = useState<PageContent | null>(null);
  const [pageLoading, setPageLoading] = useState(false);
  const [pageError, setPageError] = useState<string | null>(null);
  const [selectedFindingId, setSelectedFindingId] = useState<string | null>(null);

  const sseCleanupRef = useRef<(() => void) | null>(null);
  const sseActiveForRef = useRef<string | null>(null);

  // Approval state
  const [approvalStatus, setApprovalStatus] = useState('In review');
  const [approvalComment, setApprovalComment] = useState('');
  const [approving, setApproving] = useState(false);

  const loadResults = useCallback(async (forceRefresh = false) => {
    if (!investigationId) return null;
    try {
      const res = await investigationApi.getResults(investigationId, forceRefresh);
      setResults(res);
      setApprovalStatus(res.investigation.approval_status);
      setError(null);
      return res;
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load investigation.');
      return null;
    } finally {
      setLoading(false);
    }
  }, [investigationId]);

  const startLiveStream = useCallback((targetInvId: string) => {
    if (sseActiveForRef.current === targetInvId && sseCleanupRef.current) {
      return;
    }
    sseCleanupRef.current?.();
    sseActiveForRef.current = targetInvId;
    sseCleanupRef.current = subscribeSseStream({
      url: investigationApi.getStreamUrl(targetInvId),
      onEvent: (eventName, payload) => {
        const d = payload?.data || {};
        if (eventName === 'stage_started') {
          setLiveLog((prev) => [`[Stage] ${d.stage_name}: ${d.message}`, ...prev].slice(0, 40));
        } else if (eventName === 'stage_completed') {
          setLiveLog((prev) => [`[Done] ${d.stage_name}: ${d.message}`, ...prev].slice(0, 40));
          void loadResults(true);
        } else if (eventName === 'document_processing_started') {
          setLiveLog((prev) => [`[Doc Start] Processing ${d.filename}`, ...prev].slice(0, 40));
        } else if (eventName === 'document_processed') {
          setLiveLog((prev) => [`[Doc Ready] ${d.filename} (${d.assessment || d.status})`, ...prev].slice(0, 40));
          void loadResults(true);
        } else if (eventName === 'document_failed') {
          setLiveLog((prev) => [`[Doc Error] ${d.filename}: ${d.error}`, ...prev].slice(0, 40));
        } else if (eventName === 'finding_discovered') {
          setLiveLog((prev) => [`[${d.code}] ${d.title}`, ...prev].slice(0, 40));
        } else if (eventName === 'investigation_plan_created') {
          setLiveLog((prev) => [`[Orchestrator] Plan ${d.plan_id} (${d.mode}) created`, ...prev].slice(0, 40));
          void loadResults(true);
        } else if (eventName === 'agent_task_started') {
          setLiveLog((prev) => [`[Agent Start] ${d.task_name || d.agent_id}`, ...prev].slice(0, 40));
          void loadResults(true);
        } else if (eventName === 'agent_finding_created') {
          setLiveLog((prev) => [`[Agent Finding] [${d.code}] ${d.agent_id}: ${d.description}`, ...prev].slice(0, 40));
        } else if (eventName === 'verification_completed') {
          setLiveLog((prev) => [`[Verified] Finding ${d.finding_id}: ${d.outcome}`, ...prev].slice(0, 40));
        } else if (eventName === 'disagreement_detected') {
          setLiveLog((prev) => [`[Disagreement] ${d.description}`, ...prev].slice(0, 40));
        } else if (eventName === 'agent_task_completed') {
          setLiveLog((prev) => [`[Agent Done] ${d.agent_id}: ${d.summary}`, ...prev].slice(0, 40));
          void loadResults(true);
        } else if (eventName === 'agent_task_failed') {
          setLiveLog((prev) => [`[Agent Failed] ${d.task_id}: ${d.error}`, ...prev].slice(0, 40));
          void loadResults(true);
        } else if (
          eventName === 'audit_completed' ||
          eventName === 'investigation_completed' ||
          eventName === 'investigation_cancelled'
        ) {
          setLiveLog((prev) => [`[Completed] ${d.assessment || d.status || 'Investigation finished.'}`, ...prev].slice(0, 40));
          sseActiveForRef.current = null;
          setGraph(null);
          void loadResults(true);
        } else if (eventName === 'audit_failed' || eventName === 'investigation_failed') {
          const errTxt = d.error || 'Investigation execution failed.';
          setLiveLog((prev) => [`[Failed] ${errTxt}`, ...prev].slice(0, 40));
          setActionError(errTxt);
          sseActiveForRef.current = null;
          void loadResults(true);
        }
      },
      onPollFallback: async () => {
        const fresh = await loadResults(true);
        if (!fresh) return false;
        const invStatus = fresh.investigation.processing_status;
        const planStatus = fresh.orchestration?.plan?.status;
        const invActive = invStatus === 'processing';
        const planActive = planStatus === 'running' || planStatus === 'approved';
        const done = !invActive && !planActive;
        if (done) {
          sseActiveForRef.current = null;
        }
        return done;
      },
      onFatalError: (msg) => {
        setActionError(msg);
        sseActiveForRef.current = null;
      },
    });
  }, [loadResults]);

  useEffect(() => {
    setLoading(true);
    setLiveLog([]);
    setActionError(null);
    sseCleanupRef.current?.();
    sseCleanupRef.current = null;
    sseActiveForRef.current = null;
    void loadResults(true);
    return () => {
      sseCleanupRef.current?.();
      sseCleanupRef.current = null;
      sseActiveForRef.current = null;
    };
  }, [investigationId, loadResults]);

  useEffect(() => {
    if (!investigationId || !results) return;
    const invRunning = results.investigation.processing_status === 'processing';
    const planSt = results.orchestration?.plan?.status;
    const planRunning = planSt === 'running' || planSt === 'approved';
    if (invRunning || planRunning) {
      startLiveStream(investigationId);
    }
  }, [investigationId, results, startLiveStream]);

  useEffect(() => {
    if (tab === 'graph' && investigationId && !graph) {
      investigationApi.getGraph(investigationId).then(setGraph).catch(() => {});
    }
  }, [tab, investigationId, graph]);

  const handleUploadFiles = async (files: FileList | null) => {
    if (!files || !investigationId) return;
    setActionError(null);
    setUploading(true);
    try {
      for (const f of Array.from(files)) {
        await investigationApi.addDocument(investigationId, f, docRole);
      }
      await loadResults(true);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to upload document.');
    } finally {
      setUploading(false);
    }
  };

  const handleAnalyze = async () => {
    if (!investigationId) return;
    setActionError(null);
    setLiveLog(['Starting multi-document investigation pipeline...']);
    try {
      const execMode =
        (results?.investigation.summary_data?.execution_mode as 'assisted' | 'autonomous' | undefined) || 'assisted';
      await investigationApi.analyzeInvestigation(investigationId, {
        mode: execMode,
        run_domain_engines: true,
        create_assisted_plan: execMode === 'assisted' && !results?.orchestration?.plan,
      });
      sseActiveForRef.current = null;
      startLiveStream(investigationId);
      await loadResults(true);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to start investigation analysis.');
    }
  };

  const handleCreatePlan = async (planMode: 'assisted' | 'autonomous') => {
    if (!investigationId || orchBusy) return;
    setActionError(null);
    setOrchBusy(true);
    try {
      if (planMode === 'autonomous') {
        setLiveLog((prev) => [`Creating & launching ${planMode} multi-agent plan...`, ...prev]);
      }
      await investigationApi.createOrchestratorPlan(investigationId, { mode: planMode });
      if (planMode === 'autonomous') {
        sseActiveForRef.current = null;
        startLiveStream(investigationId);
      }
      await loadResults(true);
      setTab('orchestrator');
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to create orchestration plan.');
    } finally {
      setOrchBusy(false);
    }
  };

  const handleOrchControl = async (action: 'start' | 'pause' | 'resume' | 'cancel') => {
    if (!investigationId || orchBusy) return;
    setActionError(null);
    setOrchBusy(true);
    try {
      await investigationApi.controlOrchestratorPlan(investigationId, action);
      if (action === 'start' || action === 'resume') {
        setLiveLog((prev) => [`[Orchestrator] Plan ${action} requested...`, ...prev]);
        sseActiveForRef.current = null;
        startLiveStream(investigationId);
      }
      await loadResults(true);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : `Failed to ${action} orchestration plan.`);
    } finally {
      setOrchBusy(false);
    }
  };

  const handleVerifyAgentFinding = async (findingId: string) => {
    setActionError(null);
    try {
      await investigationApi.verifyAgentFinding(findingId);
      await loadResults(true);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Verification failed.');
    }
  };

  const handleReviewAgentFinding = async (findingId: string, status: 'Accepted' | 'Rejected') => {
    setActionError(null);
    try {
      await investigationApi.reviewAgentFinding(findingId, status);
      await loadResults(true);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to record finding review.');
    }
  };

  const handleResolveDisagreement = async (disagreementId: string) => {
    const note = window.prompt('Enter resolution justification for this disagreement:');
    if (!note || note.trim().length < 3) return;
    setActionError(null);
    try {
      await investigationApi.resolveDisagreement(disagreementId, note.trim());
      await loadResults(true);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to resolve disagreement.');
    }
  };

  const handleOpenCitation = async (auditId: string, page: number) => {
    setPageError(null);
    setPageLoading(true);
    setPageModal({ audit_id: auditId, page_number: page, chunks: [] });
    try {
      const content = await api.getPageContent(auditId, page);
      setPageModal(content);
    } catch (err) {
      setPageError(err instanceof Error ? err.message : 'Unable to load source page content.');
    } finally {
      setPageLoading(false);
    }
  };

  useEffect(() => {
    const dialog = pageDialogRef.current;
    if (!dialog) return;
    if (pageModal) {
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [pageModal]);

  useEffect(() => {
    const dialog = pageDialogRef.current;
    if (!dialog || 'closedBy' in HTMLDialogElement.prototype) return;

    const handleClick = (event: MouseEvent) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const inside =
        event.clientX >= rect.left &&
        event.clientX <= rect.right &&
        event.clientY >= rect.top &&
        event.clientY <= rect.bottom;
      if (!inside) {
        dialog.close();
      }
    };
    dialog.addEventListener('click', handleClick);
    return () => dialog.removeEventListener('click', handleClick);
  }, []);

  const selectedFinding = useMemo(
    () => results?.findings.find((f) => f.id === selectedFindingId) ?? null,
    [results?.findings, selectedFindingId]
  );

  const handleFindingUpdated = async (updated: InvestigationFindingItem) => {
    setResults((prev) =>
      prev
        ? {
            ...prev,
            findings: prev.findings.map((item) => (item.id === updated.id ? updated : item)),
          }
        : prev
    );
    await loadResults();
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

  const { investigation, findings, approvals, domain_runs = [], orchestration = null } = results;
  const summaryData = (investigation.summary_data || {}) as Record<string, any>;
  const filteredFindings =
    findingFilter === 'all' ? findings : findings.filter((f) => f.finding_type === findingFilter);
  const riskCounts = ['Critical', 'High', 'Medium', 'Low', 'Informational'].map((cat) => ({
    category: cat,
    count: findings.filter((f) => f.risk_category === cat).length,
  }));

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="min-w-0 space-y-6"
    >
      {/* Header */}
      <div className="flex flex-col justify-between gap-4 rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card sm:flex-row sm:items-center">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs font-semibold text-[#4A6FA5]">
              {investigation.id}
            </span>
            {summaryData.execution_mode && (
              <StatusBadge
                label={summaryData.execution_mode === 'autonomous' ? 'Multi-Agent Orchestrated' : 'Assisted Multi-Doc'}
                variant="info"
              />
            )}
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

      {/* Failure Alert Banner */}
      {(actionError || investigation.processing_status === 'failed' || investigation.error_message) && (
        <div className="flex items-start gap-2.5 rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-4 text-xs text-[#A84832]">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <div className="space-y-0.5">
            <p className="font-semibold">Execution Notice</p>
            <p>{actionError || investigation.error_message}</p>
          </div>
        </div>
      )}

      {/* Live Log Banner when analyzing or streaming */}
      {(liveLog.length > 0 || investigation.processing_status === 'processing') && (
        <div className="rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] p-4 space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <p className="text-xs font-bold uppercase tracking-wider text-[#355A8A]">
              Live Investigation Activity
            </p>
            {investigation.processing_status === 'processing' && (
              <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#2E8B8B]">
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> Streaming backend updates...
              </span>
            )}
          </div>
          <div className="max-h-28 overflow-y-auto space-y-1 text-xs text-[#1B263B]">
            {liveLog.length > 0 ? (
              liveLog.map((line, i) => (
                <p key={i} className="font-mono">
                  {line}
                </p>
              ))
            ) : (
              <p className="font-mono text-[#526075]">Connected to SSE execution stream...</p>
            )}
          </div>
        </div>
      )}

      {/* Tabs */}
      <div className="flex gap-1 overflow-x-auto rounded-xl border border-[#E7E2D8] bg-white p-1.5 shadow-card">
        {(
          [
            { key: 'overview', label: `Findings (${findings.length})` },
            {
              key: 'orchestrator',
              label: orchestration?.findings?.length
                ? `Agents & Plan (${orchestration.findings.length})`
                : 'Agents & Plan',
            },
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

      {/* ORCHESTRATOR & ASSISTED PLAN TAB */}
      {tab === 'orchestrator' && (
        <div className="space-y-5">
          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <Bot className="h-4 w-4 text-[#2E8B8B]" />
                  <h3 className="text-base font-semibold text-[#1B263B]">
                    Multi-Agent Orchestration &amp; Assisted Execution Plan
                  </h3>
                  {orchestration?.plan && (
                    <>
                      <StatusBadge label={`Mode: ${orchestration.plan.mode}`} variant="info" />
                      <StatusBadge
                        label={orchestration.plan.status}
                        variant={
                          orchestration.plan.status === 'completed'
                            ? 'success'
                            : orchestration.plan.status === 'failed' || orchestration.plan.status === 'cancelled'
                            ? 'danger'
                            : 'warning'
                        }
                      />
                    </>
                  )}
                </div>
                <p className="mt-1 text-xs text-[#526075]">
                  {orchestration?.plan?.plan_summary ||
                    'Create a human-approved Assisted specialist plan or launch Multi-Agent Autonomous orchestration.'}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {!orchestration?.plan || orchestration.plan.status === 'completed' || orchestration.plan.status === 'completed_with_errors' || orchestration.plan.status === 'failed' || orchestration.plan.status === 'cancelled' ? (
                  <>
                    <button
                      type="button"
                      disabled={orchBusy || investigation.documents.length === 0}
                      onClick={() => handleCreatePlan('assisted')}
                      className="rounded-lg border border-[#D8D1C4] bg-[#FCFBF8] px-3 py-1.5 text-xs font-semibold text-[#1B263B] hover:bg-[#F0ECE3] disabled:opacity-50"
                    >
                      Generate Assisted Plan
                    </button>
                    <button
                      type="button"
                      disabled={orchBusy || investigation.documents.length === 0}
                      onClick={() => handleCreatePlan('autonomous')}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-[#23354D] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
                    >
                      <Play className="h-3.5 w-3.5" /> Launch Autonomous Agents
                    </button>
                  </>
                ) : null}
                {orchestration?.plan && orchestration.plan.status === 'draft' && (
                  <button
                    type="button"
                    disabled={orchBusy}
                    onClick={() => handleOrchControl('start')}
                    className="inline-flex items-center gap-1 rounded-lg bg-[#3A8E6B] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-[#2F7659]"
                  >
                    <Play className="h-3.5 w-3.5" /> Approve &amp; Start Plan
                  </button>
                )}
                {orchestration?.plan && (orchestration.plan.status === 'running' || orchestration.plan.status === 'approved') && (
                  <>
                    <button
                      type="button"
                      disabled={orchBusy}
                      onClick={() => handleOrchControl('pause')}
                      className="inline-flex items-center gap-1 rounded-lg border border-[#E0D9CC] px-3 py-1.5 text-xs font-semibold text-[#526075]"
                    >
                      <Pause className="h-3.5 w-3.5" /> Pause
                    </button>
                    <button
                      type="button"
                      disabled={orchBusy}
                      onClick={() => handleOrchControl('cancel')}
                      className="inline-flex items-center gap-1 rounded-lg border border-[#F3CBC1] bg-[#FCECE8] px-3 py-1.5 text-xs font-semibold text-[#A84832]"
                    >
                      <Square className="h-3.5 w-3.5" /> Cancel
                    </button>
                  </>
                )}
                {orchestration?.plan && orchestration.plan.status === 'paused' && (
                  <button
                    type="button"
                    disabled={orchBusy}
                    onClick={() => handleOrchControl('resume')}
                    className="inline-flex items-center gap-1 rounded-lg bg-[#2E8B8B] px-3 py-1.5 text-xs font-semibold text-white"
                  >
                    <RotateCcw className="h-3.5 w-3.5" /> Resume
                  </button>
                )}
                {orchestration?.plan && (
                  <button
                    type="button"
                    onClick={() =>
                      void downloadApiFile(
                        `/api/orchestrator/investigations/${investigation.id}/report`,
                        `orchestrated-${investigation.id}.pdf`
                      )
                    }
                    className="inline-flex items-center gap-1 rounded-lg border border-[#E0D9CC] bg-white px-3 py-1.5 text-xs font-semibold text-[#23354D]"
                  >
                    <Download className="h-3.5 w-3.5" /> Orchestrated PDF
                  </button>
                )}
              </div>
            </div>

            {orchestration?.tasks && orchestration.tasks.length > 0 && (
              <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2 lg:grid-cols-3">
                {orchestration.tasks.map((tk) => (
                  <div key={tk.id} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3 text-xs space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-[#4A6FA5]">
                        Stage {tk.stage_group} &bull; #{tk.task_order}
                      </span>
                      <StatusBadge
                        label={tk.status}
                        variant={
                          tk.status === 'completed'
                            ? 'success'
                            : tk.status === 'failed' || tk.status === 'cancelled'
                            ? 'danger'
                            : tk.status === 'running'
                            ? 'info'
                            : 'default'
                        }
                      />
                    </div>
                    <p className="font-semibold text-[#1B263B]">{tk.task_name}</p>
                    {tk.output_summary && <p className="text-[#526075]">{tk.output_summary}</p>}
                    {tk.error_message && (
                      <p className="rounded bg-[#FCECE8] px-2 py-1 text-[11px] font-medium text-[#A84832]">
                        Error: {tk.error_message}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {orchestration?.consensus && (
            <div className="rounded-xl border border-[#DCE5EE] bg-white p-5 shadow-card space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-base font-semibold text-[#1B263B]">
                  <ShieldCheck className="h-4 w-4 text-[#2E8B8B]" />
                  Consolidated Agent Consensus
                </div>
                {orchestration.consensus.consolidated_assessment && (
                  <StatusBadge label={orchestration.consensus.consolidated_assessment} />
                )}
              </div>
              <p className="text-sm text-[#1B263B]">{orchestration.consensus.reasoning_summary}</p>
              <p className="text-xs text-[#526075]">{orchestration.consensus.limitations}</p>
            </div>
          )}

          {orchestration && (
            <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
              <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3 lg:col-span-7">
                <h3 className="text-base font-semibold text-[#1B263B]">
                  Specialist Agent Findings &amp; Adversarial Verification ({orchestration.findings.length})
                </h3>
                {orchestration.findings.length > 0 ? (
                  <div className="space-y-2.5">
                    {orchestration.findings.map((af) => (
                      <div key={af.id} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-4 text-xs space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono font-bold text-[#4A6FA5]">{af.finding_code}</span>
                            <StatusBadge label={af.agent_id} variant="default" />
                            <StatusBadge
                              label={af.verification_status}
                              variant={
                                af.verification_status === 'Verified by evidence'
                                  ? 'success'
                                  : af.verification_status === 'Contradicted by evidence'
                                  ? 'danger'
                                  : 'warning'
                              }
                            />
                            <StatusBadge label={`Human: ${af.human_review_status}`} variant="info" />
                          </div>
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => handleVerifyAgentFinding(af.id)}
                              className="rounded border border-[#E0D9CC] bg-white px-2 py-1 font-semibold text-[#23354D] hover:bg-[#F0ECE3]"
                            >
                              Re-Verify
                            </button>
                            <button
                              type="button"
                              onClick={() => handleReviewAgentFinding(af.id, 'Accepted')}
                              className="inline-flex items-center gap-1 rounded bg-[#E7F4EE] px-2 py-1 font-semibold text-[#286B4F]"
                            >
                              <CheckCircle2 className="h-3 w-3" /> Accept
                            </button>
                            <button
                              type="button"
                              onClick={() => handleReviewAgentFinding(af.id, 'Rejected')}
                              className="inline-flex items-center gap-1 rounded bg-[#FCECE8] px-2 py-1 font-semibold text-[#A84832]"
                            >
                              <XCircle className="h-3 w-3" /> Reject
                            </button>
                          </div>
                        </div>
                        <p className="text-sm text-[#1B263B]">{af.description}</p>
                        {af.document_references?.length > 0 && (
                          <p className="text-[11px] text-[#526075]">
                            Sources: {af.document_references.join(', ')} {af.evidence_references?.length ? `(${af.evidence_references.join(', ')})` : ''}
                          </p>
                        )}
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-[#64748B]">No agent findings generated yet. Approve or launch a plan above.</p>
                )}
              </div>

              <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3 lg:col-span-5">
                <div className="flex items-center gap-2 text-base font-semibold text-[#1B263B]">
                  <AlertTriangle className="h-4 w-4 text-[#C8644B]" />
                  Disagreements ({orchestration.disagreements.length})
                </div>
                {orchestration.disagreements.length > 0 ? (
                  <div className="space-y-2.5">
                    {orchestration.disagreements.map((d) => (
                      <div key={d.id} className="rounded-lg border border-[#F3CBC1] bg-[#FCECE8]/40 p-3 text-xs space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <StatusBadge
                            label={`${d.status} • ${d.disagreement_type}`}
                            variant={d.status === 'Resolved' ? 'success' : 'danger'}
                          />
                          {d.status === 'Unresolved' && (
                            <button
                              type="button"
                              onClick={() => handleResolveDisagreement(d.id)}
                              className="rounded border border-[#D8D1C4] bg-white px-2 py-0.5 text-[11px] font-semibold text-[#23354D] hover:bg-[#F7F5EF]"
                            >
                              Resolve
                            </button>
                          )}
                        </div>
                        <p className="text-[#1B263B]">{d.description}</p>
                        {d.resolution_note && (
                          <p className="text-[11px] text-[#286B4F]">Resolution: {d.resolution_note}</p>
                        )}
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-[#64748B]">No unresolved evidence or inter-agent disagreements recorded.</p>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {/* OVERVIEW & FINDINGS TAB */}
      {tab === 'overview' && (
        <div className="space-y-4">
          {investigation.processing_status === 'completed' && (
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Cpu className="h-4 w-4 text-[#2E8B8B]" />
                  <h3 className="text-sm font-bold text-[#1B263B]">Consolidated Investigation Summary</h3>
                </div>
                {domain_runs.length > 0 && (
                  <Link
                    to={`/domain-intelligence?investigationId=${investigation.id}`}
                    className="inline-flex items-center gap-1 text-xs font-semibold text-[#4A6FA5] hover:underline"
                  >
                    Open Domain Intelligence ({domain_runs.length} engine{domain_runs.length === 1 ? '' : 's'})
                    <ArrowUpRight className="h-3.5 w-3.5" />
                  </Link>
                )}
              </div>
              {summaryData.consolidated_narrative && (
                <p className="text-xs text-[#526075]">{summaryData.consolidated_narrative}</p>
              )}
              <div className="flex flex-wrap gap-2">
                {(
                  [
                    { key: 'all', label: `All (${findings.length})` },
                    {
                      key: 'cross_doc_contradiction',
                      label: `Contradictions (${findings.filter((f) => f.finding_type === 'cross_doc_contradiction').length})`,
                    },
                    {
                      key: 'cross_doc_evidence',
                      label: `Supporting (${findings.filter((f) => f.finding_type === 'cross_doc_evidence').length})`,
                    },
                    {
                      key: 'cross_doc_neutral',
                      label: `Neutral (${findings.filter((f) => f.finding_type === 'cross_doc_neutral').length})`,
                    },
                    {
                      key: 'cross_doc_missing_info',
                      label: `Missing Info (${findings.filter((f) => f.finding_type === 'cross_doc_missing_info').length})`,
                    },
                    {
                      key: 'unsupported_claim',
                      label: `Unsupported (${findings.filter((f) => f.finding_type === 'unsupported_claim').length})`,
                    },
                  ] as { key: FindingFilter; label: string }[]
                ).map((pill) => (
                  <button
                    key={pill.key}
                    type="button"
                    onClick={() => setFindingFilter(pill.key)}
                    className={`rounded-full border px-3 py-1 text-xs font-semibold transition-colors ${
                      findingFilter === pill.key
                        ? 'border-[#23354D] bg-[#23354D] text-white'
                        : 'border-[#E0D9CC] bg-[#FCFBF8] text-[#526075] hover:bg-[#F0ECE3]'
                    }`}
                  >
                    {pill.label}
                  </button>
                ))}
              </div>
            </div>
          )}

          {filteredFindings.length > 0 ? (
            filteredFindings.map((f) => (
              <article
                key={f.id}
                onClick={(e) => {
                  if ((e.target as HTMLElement).closest('button, a, select, input, textarea')) {
                    return;
                  }
                  setSelectedFindingId(f.id);
                }}
                className="cursor-pointer rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-2.5 transition-all hover:border-[#4A6FA5] hover:shadow-cardHover"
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
                  <div className="flex flex-wrap items-center gap-2.5">
                    <span className="text-xs text-[#526075]">
                      Docs: {f.related_documents.join(' vs ')}
                    </span>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelectedFindingId(f.id);
                      }}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-[#D8D1C4] bg-[#FCFBF8] px-3 py-1.5 text-xs font-semibold text-[#23354D] transition-colors hover:border-[#4A6FA5] hover:bg-[#EAF1F8]"
                    >
                      <Eye className="h-3.5 w-3.5 text-[#4A6FA5]" />
                      View Details
                    </button>
                  </div>
                </div>
                <h3 className="text-base font-semibold text-[#1B263B]">
                  <button
                    type="button"
                    onClick={() => setSelectedFindingId(f.id)}
                    className="text-left transition-colors hover:text-[#2E8B8B]"
                  >
                    {f.title}
                  </button>
                </h3>
                <p className="text-sm text-[#526075]">{f.description}</p>
                <p className="text-xs text-[#64748B]">{f.explanation}</p>
                {f.page_references.length > 0 && (
                  <div className="flex flex-wrap gap-2 pt-1">
                    {f.page_references.map((pr, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          if (pr.page) handleOpenCitation(pr.audit_id, pr.page);
                        }}
                        className="rounded bg-[#EAF1F8] px-2 py-0.5 text-xs font-semibold text-[#355A8A] hover:bg-[#DCE8F5]"
                      >
                        {pr.document} (p.{pr.page ?? '?'})
                      </button>
                    ))}
                  </div>
                )}
              </article>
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
                  <div className="flex items-center gap-2">
                    <StatusBadge label={f.review_status} />
                    <button
                      type="button"
                      onClick={() => setSelectedFindingId(f.id)}
                      className="inline-flex items-center gap-1 rounded-md border border-[#E0D9CC] bg-[#FCFBF8] px-2.5 py-1 text-xs font-semibold text-[#23354D] hover:bg-[#EAF1F8]"
                    >
                      <Eye className="h-3 w-3 text-[#4A6FA5]" />
                      View Details
                    </button>
                  </div>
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

      {/* Finding Details Side Panel */}
      <FindingDetailsDialog
        finding={selectedFinding}
        allClaims={results.claims}
        documents={investigation.documents}
        onClose={() => setSelectedFindingId(null)}
        onOpenCitation={handleOpenCitation}
        onFindingUpdated={handleFindingUpdated}
      />

      {/* Native Top-Layer Source Page Modal */}
      <dialog
        ref={pageDialogRef}
        {...({ closedby: 'any' } as Record<string, string>)}
        aria-labelledby={pageModalTitleId}
        onClose={() => {
          if (pageDialogRef.current) pageDialogRef.current.returnValue = '';
          setPageModal(null);
          setPageError(null);
        }}
        className="m-auto max-h-[80vh] w-[calc(100%-2rem)] max-w-2xl rounded-2xl border border-[#E7E2D8] bg-white p-0 text-[#1B263B] shadow-xl"
      >
        {pageModal && (
          <div className="max-h-[80vh] overflow-y-auto p-6">
            <div className="flex items-center justify-between border-b border-[#F0ECE3] pb-3">
              <h1 id={pageModalTitleId} className="text-lg font-bold text-[#1B263B]">
                Source Page {pageModal.page_number}
              </h1>
              <button
                type="button"
                aria-label="Close source page"
                onClick={() => pageDialogRef.current?.close()}
                className="rounded-lg p-1 text-[#526075] hover:bg-[#F7F5EF]"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="mt-4 space-y-3">
              {pageLoading ? (
                <div className="flex items-center gap-2 rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-4 text-sm text-[#526075]">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Loading source page content...
                </div>
              ) : pageError ? (
                <div className="rounded-lg border border-[#F3CBC1] bg-[#FCECE8] p-4 text-sm text-[#A84832]">
                  {pageError}
                </div>
              ) : pageModal.chunks.length > 0 ? (
                pageModal.chunks.map((ch) => (
                  <div
                    key={ch.chunk_index}
                    className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3 text-sm"
                  >
                    {ch.text}
                  </div>
                ))
              ) : (
                <div className="rounded-lg border border-dashed border-[#E7E2D8] bg-[#FCFBF8] p-4 text-sm text-[#64748B]">
                  No extracted text chunks found for this page.
                </div>
              )}
            </div>
          </div>
        )}
      </dialog>
    </motion.div>
  );
};
