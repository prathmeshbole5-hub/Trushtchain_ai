import React, { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { motion } from 'framer-motion';
import { downloadApiFile } from '../services/apiBase';
import { subscribeSseStream } from '../services/sseClient';
import {
  Bot,
  Play,
  Pause,
  Square,
  RotateCcw,
  Download,
  ShieldCheck,
  AlertTriangle,
  CheckCircle2,
  XCircle,
  Database,
} from 'lucide-react';
import { investigationApi } from '../services/investigationApi';
import { InvestigationItem } from '../types/investigation';
import { StatusBadge } from '../components/StatusBadge';

export const OrchestratorPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const [investigations, setInvestigations] = useState<InvestigationItem[]>([]);
  const [invId, setInvId] = useState(searchParams.get('investigationId') || '');
  const [mode, setMode] = useState<'manual' | 'assisted' | 'autonomous'>('assisted');
  const [agents, setAgents] = useState<any[]>([]);
  const [selectedAgents, setSelectedAgents] = useState<string[]>([]);

  const [planData, setPlanData] = useState<any>(null);
  const [findings, setFindings] = useState<any[]>([]);
  const [disagreements, setDisagreements] = useState<any[]>([]);
  const [consensus, setConsensus] = useState<any>(null);
  const [memories, setMemories] = useState<any[]>([]);
  const [liveEvents, setLiveEvents] = useState<string[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const sseCleanupRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    const requestedId = searchParams.get('investigationId');
    Promise.all([
      investigationApi.listInvestigations(),
      fetch('/api/orchestrator/agents').then((r) => (r.ok ? r.json() : [])),
    ]).then(([invs, ags]) => {
      setInvestigations(invs);
      if (requestedId && invs.some((i) => i.id === requestedId)) {
        setInvId(requestedId);
      } else if (invs.length > 0 && !requestedId) {
        setInvId(invs[0].id);
      }
      setAgents(ags);
      setSelectedAgents(ags.map((a: any) => a.agent_id));
    });
  }, [searchParams]);

  const loadOrchestratorState = async (targetInvId: string) => {
    if (!targetInvId) return null;
    const [stRes, fRes, dRes, mRes] = await Promise.all([
      fetch(`/api/orchestrator/investigations/${targetInvId}/status`),
      fetch(`/api/orchestrator/investigations/${targetInvId}/findings`),
      fetch(`/api/orchestrator/investigations/${targetInvId}/disagreements`),
      fetch(`/api/orchestrator/investigations/${targetInvId}/memory/inspect`, { method: 'POST' }),
    ]);
    let latestPlanStatus: string | undefined;
    if (stRes.ok) {
      const st = await stRes.json();
      setPlanData(st);
      setConsensus(st.consensus);
      latestPlanStatus = st.plan?.status;
    }
    if (fRes.ok) setFindings(await fRes.json());
    if (dRes.ok) setDisagreements(await dRes.json());
    if (mRes.ok) setMemories(await mRes.json());
    return latestPlanStatus;
  };

  useEffect(() => {
    if (invId) {
      void loadOrchestratorState(invId).then((st) => {
        if (st === 'running' || st === 'approved') {
          attachSse(invId);
        }
      });
    }
    return () => {
      sseCleanupRef.current?.();
      sseCleanupRef.current = null;
    };
  }, [invId]);

  const attachSse = (targetInvId: string) => {
    sseCleanupRef.current?.();
    const labelMap: Record<string, string> = {
      stage_started: 'Stage',
      document_processed: 'Document Ready',
      investigation_plan_created: 'Plan Ready',
      agent_task_started: 'Agent Started',
      agent_finding_created: 'Finding Created',
      verification_completed: 'Verified',
      disagreement_detected: 'Disagreement',
      agent_task_completed: 'Task Completed',
      agent_task_failed: 'Task Failed',
      investigation_completed: 'Completed',
      investigation_failed: 'Failed',
    };
    sseCleanupRef.current = subscribeSseStream({
      url: `/api/orchestrator/stream/${targetInvId}`,
      onEvent: (eventName, payload) => {
        if (eventName in labelMap) {
          setLiveEvents((prev) =>
            [`[${labelMap[eventName]}] ${JSON.stringify(payload?.data)}`, ...prev].slice(0, 30)
          );
        }
        if (
          eventName === 'investigation_completed' ||
          eventName === 'investigation_failed' ||
          eventName === 'investigation_cancelled' ||
          eventName === 'agent_task_completed' ||
          eventName === 'agent_task_failed'
        ) {
          if (eventName === 'investigation_failed' && payload?.data?.error) {
            setErrorMsg(String(payload.data.error));
          }
          void loadOrchestratorState(targetInvId);
        }
      },
      onPollFallback: async () => {
        const st = await loadOrchestratorState(targetInvId);
        return st === 'completed' || st === 'completed_with_errors' || st === 'failed' || st === 'cancelled';
      },
    });
  };

  const handleGeneratePlan = async () => {
    if (!invId) return;
    setErrorMsg(null);
    setBusy(true);
    try {
      const res = await fetch(`/api/orchestrator/investigations/${invId}/plan`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          mode,
          agents: mode === 'manual' ? selectedAgents : undefined,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `Failed to generate plan (${res.status})`);
      }
      if (mode === 'autonomous') attachSse(invId);
      await loadOrchestratorState(invId);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to generate plan.');
    } finally {
      setBusy(false);
    }
  };

  const handleControl = async (action: 'start' | 'pause' | 'resume' | 'cancel') => {
    if (!invId) return;
    setErrorMsg(null);
    try {
      const res = await fetch(`/api/orchestrator/investigations/${invId}/${action}`, { method: 'POST' });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `Action '${action}' failed (${res.status})`);
      }
      if (action === 'start' || action === 'resume') attachSse(invId);
      await loadOrchestratorState(invId);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : `Failed to ${action} plan.`);
    }
  };

  const handleVerifyFinding = async (findingId: string) => {
    setErrorMsg(null);
    const res = await fetch(`/api/agent-findings/${findingId}/verify`, { method: 'POST' });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      setErrorMsg(err.detail || 'Verification failed.');
      return;
    }
    await loadOrchestratorState(invId);
  };

  const handleReviewFinding = async (findingId: string, status: 'Accepted' | 'Rejected') => {
    setErrorMsg(null);
    const res = await fetch(`/api/agent-findings/${findingId}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ human_review_status: status }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      setErrorMsg(err.detail || 'Review update failed.');
      return;
    }
    await loadOrchestratorState(invId);
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
            Multi-Agent AI Orchestration
          </p>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
            Investigation Control Center
          </h1>
        </div>
        {invId && (
          <button
            type="button"
            onClick={() =>
              void downloadApiFile(
                `/api/orchestrator/investigations/${invId}/report`,
                `orchestrated-${invId}.pdf`
              )
            }
            className="inline-flex items-center gap-2 rounded-lg border border-[#E0D9CC] bg-white px-4 py-2 text-xs font-semibold text-[#23354D] shadow-sm hover:bg-[#F7F5EF]"
          >
            <Download className="h-4 w-4" />
            Export Orchestrated PDF
          </button>
        )}
      </div>

      {/* Configuration */}
      {errorMsg && (
        <div className="rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-3.5 text-xs font-medium text-[#A84832]">
          {errorMsg}
        </div>
      )}
      <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div>
            <label className="block text-xs font-semibold text-[#526075]">Investigation</label>
            <select
              value={invId}
              onChange={(e) => setInvId(e.target.value)}
              className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
            >
              {investigations.map((i) => (
                <option key={i.id} value={i.id}>
                  {i.name} ({i.id})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-xs font-semibold text-[#526075]">Orchestration Mode</label>
            <select
              value={mode}
              onChange={(e) => setMode(e.target.value as any)}
              className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
            >
              <option value="manual">Mode A — Manual</option>
              <option value="assisted">Mode B — AI-Assisted (Approve Plan)</option>
              <option value="autonomous">Mode C — Autonomous (Bounded)</option>
            </select>
          </div>
          <div className="flex items-end">
            <button
              onClick={handleGeneratePlan}
              disabled={!invId || busy}
              className="w-full rounded-lg bg-[#23354D] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
            >
              {mode === 'autonomous' ? 'Launch Autonomous Plan' : 'Generate Execution Plan'}
            </button>
          </div>
        </div>

        {mode === 'manual' && (
          <div className="flex flex-wrap gap-2 pt-1">
            {agents.map((ag) => {
              const on = selectedAgents.includes(ag.agent_id);
              return (
                <button
                  key={ag.agent_id}
                  type="button"
                  onClick={() =>
                    setSelectedAgents((prev) =>
                      on ? prev.filter((x) => x !== ag.agent_id) : [...prev, ag.agent_id]
                    )
                  }
                  className={`rounded-full border px-3 py-1 text-xs font-semibold ${
                    on ? 'border-[#2E8B8B] bg-[#E6F3F3] text-[#1D6363]' : 'border-[#E0D9CC] text-[#526075]'
                  }`}
                >
                  {ag.name}
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Plan & Human Controls */}
      {planData?.plan && (
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="flex items-center gap-2">
                <span className="font-mono text-xs font-bold text-[#4A6FA5]">
                  {planData.plan.id}
                </span>
                <StatusBadge label={`Mode: ${planData.plan.mode}`} variant="info" />
                <StatusBadge label={planData.plan.status} />
              </div>
              <p className="mt-1 text-xs text-[#526075]">{planData.plan.plan_summary}</p>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                onClick={() => handleControl('start')}
                className="inline-flex items-center gap-1 rounded-lg bg-[#3A8E6B] px-3 py-1.5 text-xs font-semibold text-white"
              >
                <Play className="h-3.5 w-3.5" /> Approve &amp; Start
              </button>
              <button
                onClick={() => handleControl('pause')}
                className="inline-flex items-center gap-1 rounded-lg border border-[#E0D9CC] px-3 py-1.5 text-xs font-semibold text-[#526075]"
              >
                <Pause className="h-3.5 w-3.5" /> Pause
              </button>
              <button
                onClick={() => handleControl('resume')}
                className="inline-flex items-center gap-1 rounded-lg border border-[#E0D9CC] px-3 py-1.5 text-xs font-semibold text-[#23354D]"
              >
                <RotateCcw className="h-3.5 w-3.5" /> Resume
              </button>
              <button
                onClick={() => handleControl('cancel')}
                className="inline-flex items-center gap-1 rounded-lg border border-[#F3CBC1] bg-[#FCECE8] px-3 py-1.5 text-xs font-semibold text-[#A84832]"
              >
                <Square className="h-3.5 w-3.5" /> Cancel
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-2 md:grid-cols-2 lg:grid-cols-3">
            {planData.tasks.map((tk: any) => (
              <div key={tk.id} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-semibold text-[#4A6FA5]">
                    Stage {tk.stage_group} &bull; #{tk.task_order}
                  </span>
                  <StatusBadge label={tk.status} />
                </div>
                <p className="mt-1 font-semibold text-[#1B263B]">{tk.task_name}</p>
                {tk.output_summary && <p className="mt-1 text-[#526075]">{tk.output_summary}</p>}
                {tk.error_message && <p className="mt-1 text-[#A84832] font-medium">Error: {tk.error_message}</p>}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Consensus & Live Activity */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {consensus && (
          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-2">
            <div className="flex items-center gap-2 text-base font-semibold text-[#1B263B]">
              <ShieldCheck className="h-4 w-4 text-[#2E8B8B]" />
              Evidence Consensus Summary
            </div>
            <p className="text-sm text-[#1B263B]">{consensus.reasoning_summary}</p>
            <p className="text-xs text-[#526075]">{consensus.limitations}</p>
          </div>
        )}

        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-2">
          <div className="flex items-center gap-2 text-base font-semibold text-[#1B263B]">
            <Bot className="h-4 w-4 text-[#4A6FA5]" />
            Live Orchestration Events
          </div>
          <div className="max-h-36 overflow-y-auto space-y-1 font-mono text-[11px] text-[#526075]">
            {liveEvents.length > 0 ? (
              liveEvents.map((e, idx) => <p key={idx}>{e}</p>)
            ) : (
              <p>Start or resume an investigation plan to stream live agent events.</p>
            )}
          </div>
        </div>
      </div>

      {/* Agent Findings & Human Review */}
      <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
        <h3 className="text-base font-semibold text-[#1B263B]">
          Agent Findings &amp; Adversarial Verification ({findings.length})
        </h3>
        <div className="space-y-2.5">
          {findings.map((f) => (
            <div key={f.id} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-4 text-xs space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono font-bold text-[#4A6FA5]">{f.finding_code}</span>
                  <StatusBadge label={f.agent_id} variant="default" />
                  <StatusBadge label={f.verification_status} />
                  <StatusBadge label={`Human: ${f.human_review_status}`} variant="info" />
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    onClick={() => handleVerifyFinding(f.id)}
                    className="rounded border border-[#E0D9CC] bg-white px-2.5 py-1 font-semibold text-[#23354D] hover:bg-[#F0ECE3]"
                  >
                    Re-Verify
                  </button>
                  <button
                    onClick={() => handleReviewFinding(f.id, 'Accepted')}
                    className="inline-flex items-center gap-1 rounded bg-[#E7F4EE] px-2.5 py-1 font-semibold text-[#286B4F]"
                  >
                    <CheckCircle2 className="h-3 w-3" /> Accept
                  </button>
                  <button
                    onClick={() => handleReviewFinding(f.id, 'Rejected')}
                    className="inline-flex items-center gap-1 rounded bg-[#FCECE8] px-2.5 py-1 font-semibold text-[#A84832]"
                  >
                    <XCircle className="h-3 w-3" /> Reject
                  </button>
                </div>
              </div>
              <p className="text-sm text-[#1B263B]">{f.description}</p>
            </div>
          ))}
        </div>
      </div>

      {/* Disagreements & Memory */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-2.5">
          <div className="flex items-center gap-2 text-base font-semibold text-[#1B263B]">
            <AlertTriangle className="h-4 w-4 text-[#C8644B]" />
            Agent &amp; Evidence Disagreements ({disagreements.length})
          </div>
          {disagreements.map((d) => (
            <div key={d.id} className="rounded-lg border border-[#F3CBC1] bg-[#FCECE8]/50 p-3 text-xs">
              <StatusBadge label={`${d.status} • ${d.disagreement_type}`} variant="danger" />
              <p className="mt-1 text-[#1B263B]">{d.description}</p>
            </div>
          ))}
          {disagreements.length === 0 && (
            <p className="text-xs text-[#64748B]">No unresolved agent disagreements detected.</p>
          )}
        </div>

        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-2.5">
          <div className="flex items-center gap-2 text-base font-semibold text-[#1B263B]">
            <Database className="h-4 w-4 text-[#2E8B8B]" />
            Organization Investigation Memory ({memories.length})
          </div>
          {memories.slice(0, 5).map((m) => (
            <div key={m.id} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3 text-xs">
              <StatusBadge label={m.verification_status} />
              <p className="mt-1 text-[#1B263B]">{m.content}</p>
            </div>
          ))}
          {memories.length === 0 && (
            <p className="text-xs text-[#64748B]">No reusable organization memory recorded yet.</p>
          )}
        </div>
      </div>
    </motion.div>
  );
};
