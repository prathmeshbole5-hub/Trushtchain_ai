import React, { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import {
  CheckCircle2,
  Loader2,
  Circle,
  AlertTriangle,
  ArrowRight,
  FileSearch,
  ListChecks,
  GitCompareArrows,
  HelpCircle,
  Radio,
} from 'lucide-react';
import { api } from '../services/api';
import { AuditDetail, AuditStage, LiveDiscovery } from '../types/audit';
import { StatusBadge } from '../components/StatusBadge';

export const InvestigationPage: React.FC = () => {
  const { auditId } = useParams<{ auditId: string }>();
  const navigate = useNavigate();

  const [audit, setAudit] = useState<AuditDetail | null>(null);
  const [stages, setStages] = useState<AuditStage[]>([]);
  const [discoveries, setDiscoveries] = useState<LiveDiscovery[]>([]);
  const [claimsCount, setClaimsCount] = useState(0);
  const [evidenceCount, setEvidenceCount] = useState(0);
  const [issuesCount, setIssuesCount] = useState(0);
  const [missingCount, setMissingCount] = useState(0);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [completed, setCompleted] = useState(false);

  useEffect(() => {
    if (!auditId) return;
    let active = true;

    // Load initial audit state
    api
      .getAudit(auditId)
      .then((data) => {
        if (!active) return;
        setAudit(data);
        setStages(data.stages);
        setClaimsCount(data.claims_count);
        setEvidenceCount(data.evidence_count);
        setIssuesCount(data.issues_count);
        setMissingCount(data.missing_count);
        if (data.processing_status === 'completed') {
          setCompleted(true);
        }
        if (data.processing_status === 'failed') {
          setStreamError(data.error_message || 'Audit processing failed.');
        }
      })
      .catch((err) => {
        if (active) setStreamError(err instanceof Error ? err.message : 'Failed to load audit');
      });

    // Connect to SSE stream
    const es = new EventSource(api.getStreamUrl(auditId), { withCredentials: true });

    const handleStageStarted = (ev: MessageEvent) => {
      const payload = JSON.parse(ev.data);
      const d = payload.data;
      setStages((prev) =>
        prev.map((s) =>
          s.stage_key === d.stage_key
            ? { ...s, status: 'in_progress', message: d.message }
            : s
        )
      );
    };

    const handleStageCompleted = (ev: MessageEvent) => {
      const payload = JSON.parse(ev.data);
      const d = payload.data;
      setStages((prev) =>
        prev.map((s) =>
          s.stage_key === d.stage_key
            ? { ...s, status: 'completed', message: d.message, metrics: d.metrics || {} }
            : s
        )
      );
    };

    const handleFinding = (ev: MessageEvent) => {
      const payload = JSON.parse(ev.data);
      const d = payload.data;
      const item: LiveDiscovery = {
        id: `${d.kind}-${d.code}-${payload.timestamp}`,
        timestamp: payload.timestamp,
        kind: d.kind,
        code: d.code,
        title: d.title,
        summary: d.summary,
        priority: d.priority,
        relationship: d.relationship,
        page_number: d.page_number,
        page_references: d.page_references,
      };
      setDiscoveries((prev) => [item, ...prev].slice(0, 50));
      if (d.kind === 'claim') setClaimsCount((c) => c + 1);
      if (d.kind === 'evidence') setEvidenceCount((c) => c + 1);
    };

    const handleClaimsExtracted = (ev: MessageEvent) => {
      const payload = JSON.parse(ev.data);
      setClaimsCount(payload.data.total_claims ?? 0);
    };

    const handleEvidenceFound = (ev: MessageEvent) => {
      const payload = JSON.parse(ev.data);
      setEvidenceCount(payload.data.total_evidence ?? 0);
    };

    const handleContradiction = (ev: MessageEvent) => {
      const payload = JSON.parse(ev.data);
      const d = payload.data;
      setIssuesCount((c) => c + 1);
      setDiscoveries((prev) => [
        {
          id: `contra-${d.code}-${payload.timestamp}`,
          timestamp: payload.timestamp,
          kind: 'contradiction',
          code: d.code,
          title: d.title,
          summary: d.summary,
          priority: d.priority,
          page_references: d.page_references,
        },
        ...prev,
      ]);
    };

    const handleMissing = (ev: MessageEvent) => {
      const payload = JSON.parse(ev.data);
      const d = payload.data;
      setMissingCount((c) => c + 1);
      setDiscoveries((prev) => [
        {
          id: `gap-${d.code}-${payload.timestamp}`,
          timestamp: payload.timestamp,
          kind: 'missing_info',
          code: d.code,
          title: d.title,
          summary: d.summary,
          priority: d.priority,
        },
        ...prev,
      ]);
    };

    const handleCompleted = (ev: MessageEvent) => {
      const payload = JSON.parse(ev.data);
      setCompleted(true);
      setAudit((prev) =>
        prev
          ? {
              ...prev,
              processing_status: 'completed',
              assessment: payload.data.assessment,
            }
          : prev
      );
      api.getAudit(auditId).then((fresh) => {
        if (active) {
          setAudit(fresh);
          setStages(fresh.stages);
          setClaimsCount(fresh.claims_count);
          setEvidenceCount(fresh.evidence_count);
          setIssuesCount(fresh.issues_count);
          setMissingCount(fresh.missing_count);
        }
      });
      es.close();
    };

    const handleFailed = (ev: MessageEvent) => {
      const payload = JSON.parse(ev.data);
      setStreamError(payload.data.error || 'Audit pipeline failed');
      es.close();
    };

    es.addEventListener('stage_started', handleStageStarted);
    es.addEventListener('stage_completed', handleStageCompleted);
    es.addEventListener('finding_discovered', handleFinding);
    es.addEventListener('claims_extracted', handleClaimsExtracted);
    es.addEventListener('evidence_found', handleEvidenceFound);
    es.addEventListener('contradiction_detected', handleContradiction);
    es.addEventListener('missing_information_detected', handleMissing);
    es.addEventListener('audit_completed', handleCompleted);
    es.addEventListener('audit_failed', handleFailed);

    return () => {
      active = false;
      es.close();
    };
  }, [auditId]);

  const completedStages = stages.filter((s) => s.status === 'completed').length;
  const totalStages = stages.length || 8;
  const progressPct = Math.round((completedStages / totalStages) * 100);

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      {/* Top Header */}
      <div className="flex flex-col justify-between gap-4 rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card sm:flex-row sm:items-center">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-[#EAF1F8] px-2.5 py-0.5 text-xs font-semibold text-[#355A8A]">
              <Radio className={`h-3 w-3 ${!completed && !streamError ? 'animate-pulse text-[#2E8B8B]' : ''}`} />
              {completed ? 'Investigation Complete' : streamError ? 'Investigation Halted' : 'Live AI Investigation'}
            </span>
            <span className="font-mono text-xs text-[#526075]">{auditId}</span>
            {audit?.analysis_mode === 'heuristic_fallback' && (
              <span className="rounded-full bg-[#FBF3E2] px-2.5 py-0.5 text-[11px] font-medium text-[#9A6A16]">
                Heuristic / Rule-Based Mode
              </span>
            )}
          </div>
          <h1 className="mt-2 text-xl font-bold text-[#1B263B] sm:text-2xl">
            {audit?.document_filename || 'Loading report...'}
          </h1>
        </div>

        <div className="flex items-center gap-3">
          {audit?.assessment && <StatusBadge label={audit.assessment} size="md" />}
          {completed && (
            <button
              onClick={() => navigate(`/audits/${auditId}/results`)}
              className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-[#19273A]"
            >
              View Audit Results
              <ArrowRight className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>

      {/* Progress Bar & Live Counters */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-5">
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card lg:col-span-2">
          <div className="flex items-center justify-between text-xs font-semibold text-[#526075]">
            <span>Pipeline Progress</span>
            <span className="tabular-nums text-[#1B263B]">
              {completedStages}/{totalStages} stages ({progressPct}%)
            </span>
          </div>
          <div className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-[#EFEAE0]">
            <motion.div
              className="h-full rounded-full bg-[#2E8B8B]"
              initial={{ width: 0 }}
              animate={{ width: `${progressPct}%` }}
              transition={{ duration: 0.35 }}
            />
          </div>
          <p className="mt-2.5 text-xs text-[#64748B]">
            {completed
              ? 'All 8 investigation stages completed and persisted.'
              : 'Streaming real-time stage transitions and discoveries from backend.'}
          </p>
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:col-span-3">
          {[
            { label: 'Claims Extracted', val: claimsCount, icon: ListChecks, color: 'text-[#4A6FA5]' },
            { label: 'Evidence Matches', val: evidenceCount, icon: FileSearch, color: 'text-[#2E8B8B]' },
            { label: 'Issues Flagged', val: issuesCount, icon: GitCompareArrows, color: 'text-[#C8644B]' },
            { label: 'Missing Info', val: missingCount, icon: HelpCircle, color: 'text-[#D49A35]' },
          ].map((c) => {
            const Icon = c.icon;
            return (
              <div
                key={c.label}
                className="flex flex-col justify-between rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card"
              >
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
                    {c.label}
                  </span>
                  <Icon className={`h-4 w-4 ${c.color}`} />
                </div>
                <p className="mt-2 text-2xl font-bold text-[#1B263B] tabular-nums">{c.val}</p>
              </div>
            );
          })}
        </div>
      </div>

      {streamError && (
        <div className="flex items-start gap-3 rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-4 text-sm text-[#A84832]">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0" />
          <div>
            <p className="font-semibold">Audit Pipeline Error</p>
            <p className="mt-0.5">{streamError}</p>
          </div>
        </div>
      )}

      {/* Main Split: 8-Stage Timeline + Live Discoveries Feed */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Timeline */}
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card lg:col-span-5">
          <h2 className="text-base font-semibold text-[#1B263B]">Investigation Timeline</h2>
          <p className="text-xs text-[#526075]">Observable stage-by-stage execution</p>

          <div className="mt-5 space-y-3">
            {stages.map((stage) => {
              const isDone = stage.status === 'completed';
              const isCurrent = stage.status === 'in_progress';
              const isFailed = stage.status === 'failed';

              return (
                <div
                  key={stage.stage_key}
                  className={`flex items-start gap-3 rounded-lg border p-3 transition-all ${
                    isCurrent
                      ? 'border-[#2E8B8B]/50 bg-[#E6F3F3]/40'
                      : isDone
                      ? 'border-[#E7E2D8] bg-[#FCFBF8]'
                      : isFailed
                      ? 'border-[#F3CBC1] bg-[#FCECE8]'
                      : 'border-transparent bg-transparent opacity-60'
                  }`}
                >
                  <div className="mt-0.5 shrink-0">
                    {isDone ? (
                      <CheckCircle2 className="h-5 w-5 text-[#3A8E6B]" />
                    ) : isCurrent ? (
                      <Loader2 className="h-5 w-5 animate-spin text-[#2E8B8B]" />
                    ) : isFailed ? (
                      <AlertTriangle className="h-5 w-5 text-[#C8644B]" />
                    ) : (
                      <Circle className="h-5 w-5 text-[#C5BDB0]" />
                    )}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-sm font-semibold text-[#1B263B]">
                        {stage.stage_order}. {stage.stage_name}
                      </p>
                    </div>
                    {stage.message && (
                      <p className="mt-0.5 text-xs text-[#526075]">{stage.message}</p>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        {/* Live Discoveries */}
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card lg:col-span-7">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-semibold text-[#1B263B]">Live Discoveries</h2>
              <p className="text-xs text-[#526075]">
                Claims, evidence matches, contradictions, and gaps revealed in real time
              </p>
            </div>
            {completed && (
              <Link
                to={`/audits/${auditId}/results`}
                className="text-xs font-semibold text-[#2E8B8B] hover:underline"
              >
                Explore all findings &rarr;
              </Link>
            )}
          </div>

          <div className="mt-4 max-h-[520px] space-y-2.5 overflow-y-auto pr-1">
            <AnimatePresence initial={false}>
              {discoveries.length > 0 ? (
                discoveries.map((d) => {
                  const borderMap = {
                    claim: 'border-l-[#4A6FA5]',
                    evidence: 'border-l-[#2E8B8B]',
                    contradiction: 'border-l-[#C8644B]',
                    missing_info: 'border-l-[#D49A35]',
                  };
                  return (
                    <motion.div
                      key={d.id}
                      initial={{ opacity: 0, x: -8 }}
                      animate={{ opacity: 1, x: 0 }}
                      transition={{ duration: 0.2 }}
                      className={`rounded-lg border border-[#E7E2D8] border-l-4 ${borderMap[d.kind]} bg-[#FCFBF8] p-3.5`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-[11px] font-semibold text-[#526075]">
                            {d.code}
                          </span>
                          <span className="text-xs font-semibold text-[#1B263B]">{d.title}</span>
                        </div>
                        {d.relationship && <StatusBadge label={d.relationship} />}
                        {d.priority && !d.relationship && <StatusBadge label={d.priority} />}
                      </div>
                      <p className="mt-1 text-xs leading-relaxed text-[#526075]">{d.summary}</p>
                    </motion.div>
                  );
                })
              ) : (
                <div className="flex h-64 flex-col items-center justify-center rounded-lg border border-dashed border-[#E7E2D8] bg-[#FCFBF8] text-center">
                  <Loader2 className="h-6 w-6 animate-spin text-[#4A6FA5]" />
                  <p className="mt-3 text-sm font-medium text-[#1B263B]">
                    {completed
                      ? 'Audit completed — open Results to inspect full findings.'
                      : 'Waiting for investigation discoveries...'}
                  </p>
                </div>
              )}
            </AnimatePresence>
          </div>
        </div>
      </div>
    </motion.div>
  );
};
