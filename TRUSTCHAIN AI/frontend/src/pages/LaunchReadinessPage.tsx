import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  Rocket,
  Play,
  RotateCcw,
  ShieldCheck,
  Gauge,
  HardDriveDownload,
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
} from 'lucide-react';
import { StatusBadge } from '../components/StatusBadge';

export const LaunchReadinessPage: React.FC = () => {
  const [readiness, setReadiness] = useState<any>(null);
  const [demoResult, setDemoResult] = useState<any>(null);
  const [answerKey, setAnswerKey] = useState<any>(null);
  const [secReport, setSecReport] = useState<any>(null);
  const [perfReport, setPerfReport] = useState<any>(null);
  const [loadReport, setLoadReport] = useState<any>(null);
  const [aiProbe, setAiProbe] = useState<any>(null);
  const [backupResult, setBackupResult] = useState<any>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadReadiness = async () => {
    const res = await fetch('/api/readiness/summary');
    if (res.ok) setReadiness(await res.json());
  };

  useEffect(() => {
    loadReadiness();
    fetch('/api/demo/answer-key').then((r) => (r.ok ? r.json() : null)).then(setAnswerKey);
  }, []);

  const runAction = async (key: string, fn: () => Promise<void>) => {
    setBusy(key);
    setError(null);
    try {
      await fn();
      await loadReadiness();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Operation failed');
    } finally {
      setBusy(null);
    }
  };

  const handleRunDemo = () =>
    runAction('demo', async () => {
      const res = await fetch('/api/demo/run', { method: 'POST' });
      if (!res.ok) throw new Error('Failed to run E2E demonstration');
      setDemoResult(await res.json());
    });

  const handleResetDemo = () =>
    runAction('reset', async () => {
      const res = await fetch('/api/demo/reset', { method: 'POST' });
      if (!res.ok) throw new Error('Failed to reset synthetic demo data');
      setDemoResult(null);
    });

  const handleRunSecurity = () =>
    runAction('sec', async () => {
      const res = await fetch('/api/security/validate', { method: 'POST' });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || 'Security validation requires Organization Admin');
      }
      setSecReport(await res.json());
    });

  const handleRunPerf = () =>
    runAction('perf', async () => {
      const res = await fetch('/api/performance/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || 'Performance benchmark requires view_monitoring permission');
      }
      setPerfReport(await res.json());
    });

  const handleBackupVerify = () =>
    runAction('backup', async () => {
      const bRes = await fetch('/api/ops/backup', { method: 'POST' });
      if (!bRes.ok) {
        const b = await bRes.json().catch(() => ({}));
        throw new Error(b.detail || 'Backup requires Organization Admin');
      }
      const bkp = await bRes.json();
      const vRes = await fetch('/api/ops/backup/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ backup_filename: bkp.path, expected_sha256: bkp.sha256 }),
      });
      const verified = await vRes.json();
      setBackupResult({ ...bkp, verification: verified });
    });

  const handleLoadTest = () =>
    runAction('load', async () => {
      const res = await fetch('/api/ops/load-test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ concurrency_levels: [1, 5, 10] }),
      });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || 'Load test requires view_monitoring permission');
      }
      setLoadReport(await res.json());
    });

  const handleProbeAI = () =>
    runAction('ai', async () => {
      const res = await fetch('/api/ops/probe-ai', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || 'AI probe requires manage_org permission');
      }
      setAiProbe(await res.json());
    });

  const categories = ['Staging Gates', 'Product', 'AI quality', 'Security', 'Reliability', 'Performance', 'Operations'];

  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
            Productization &amp; Go-Live Gate
          </p>
          <h1 className="mt-1 text-2xl font-bold text-[#1B263B] sm:text-3xl">
            Launch Readiness &amp; Verification Center
          </h1>
          <p className="mt-1 text-xs text-[#526075]">
            Evidence-backed readiness checklist, end-to-end synthetic demonstration, security validation, and performance benchmarks.
          </p>
        </div>
        {readiness && (
          <StatusBadge
            label={`${readiness.overall_state} • ${readiness.passed_percentage}% Passed`}
            variant={readiness.overall_state === 'Launch Ready' ? 'success' : readiness.overall_state === 'Blocked' ? 'danger' : 'warning'}
            size="md"
          />
        )}
      </div>

      {error && (
        <div className="rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-3.5 text-xs font-medium text-[#A84832]">
          {error}
        </div>
      )}

      {/* Blockers */}
      {readiness?.blockers?.length > 0 && (
        <div className="rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-4 space-y-2">
          <div className="flex items-center gap-2 text-xs font-bold text-[#A84832]">
            <AlertTriangle className="h-4 w-4" />
            <span>Active Launch Blockers &amp; Environment Gates ({readiness.blockers.length})</span>
          </div>
          <ul className="list-disc pl-5 text-xs text-[#A84832] space-y-1">
            {readiness.blockers.map((b: string) => (
              <li key={b}>{b}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Action Cards: Demo, Security, Performance, Backup */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card space-y-3">
          <div className="flex items-center gap-2 text-sm font-bold text-[#1B263B]">
            <Rocket className="h-4 w-4 text-[#2E8B8B]" /> End-to-End Demo
          </div>
          <p className="text-xs text-[#526075]">
            Runs the real pipeline on ACME Q4 2026 synthetic data with known planted discrepancies.
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              onClick={handleRunDemo}
              disabled={busy !== null}
              className="inline-flex items-center gap-1 rounded-lg bg-[#23354D] px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" /> {busy === 'demo' ? 'Running...' : 'Run Demo'}
            </button>
            <button
              onClick={handleResetDemo}
              disabled={busy !== null}
              className="inline-flex items-center gap-1 rounded-lg border border-[#D8D1C4] px-3 py-1.5 text-xs font-semibold text-[#526075]"
            >
              <RotateCcw className="h-3.5 w-3.5" /> Reset Demo
            </button>
          </div>
        </div>

        <div className="rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card space-y-3">
          <div className="flex items-center gap-2 text-sm font-bold text-[#1B263B]">
            <ShieldCheck className="h-4 w-4 text-[#4A6FA5]" /> Security Suite
          </div>
          <p className="text-xs text-[#526075]">
            Tests JWT expiry, RBAC, upload signatures, prompt injection, encrypted connectors, and hash chain.
          </p>
          <button
            onClick={handleRunSecurity}
            disabled={busy !== null}
            className="inline-flex items-center gap-1 rounded-lg bg-[#4A6FA5] px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
          >
            {busy === 'sec' ? 'Validating...' : 'Run Security Checks'}
          </button>
        </div>

        <div className="rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card space-y-3">
          <div className="flex items-center gap-2 text-sm font-bold text-[#1B263B]">
            <Gauge className="h-4 w-4 text-[#2E8B8B]" /> Performance Suite
          </div>
          <p className="text-xs text-[#526075]">
            Measures extraction, hybrid retrieval, NLI, DB query latency, and traced memory against targets.
          </p>
          <button
            onClick={handleRunPerf}
            disabled={busy !== null}
            className="inline-flex items-center gap-1 rounded-lg bg-[#2E8B8B] px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
          >
            {busy === 'perf' ? 'Benchmarking...' : 'Run Benchmarks'}
          </button>
          <button
            onClick={handleLoadTest}
            disabled={busy !== null}
            className="ml-2 inline-flex items-center gap-1 rounded-lg border border-[#D8D1C4] px-3 py-1.5 text-xs font-semibold text-[#1B263B] disabled:opacity-50"
          >
            {busy === 'load' ? 'Load Testing...' : 'Load Test (1/5/10)'}
          </button>
        </div>

        <div className="rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card space-y-3">
          <div className="flex items-center gap-2 text-sm font-bold text-[#1B263B]">
            <HardDriveDownload className="h-4 w-4 text-[#D49A35]" /> Backup &amp; Live AI
          </div>
          <p className="text-xs text-[#526075]">
            Creates checksummed backup, verifies restore, and probes configured live AI provider.
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              onClick={handleBackupVerify}
              disabled={busy !== null}
              className="inline-flex items-center gap-1 rounded-lg bg-[#23354D] px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
            >
              {busy === 'backup' ? 'Verifying...' : 'Backup & Verify'}
            </button>
            <button
              onClick={handleProbeAI}
              disabled={busy !== null}
              className="inline-flex items-center gap-1 rounded-lg border border-[#D8D1C4] px-3 py-1.5 text-xs font-semibold text-[#1B263B] disabled:opacity-50"
            >
              {busy === 'ai' ? 'Probing...' : 'Probe Live AI'}
            </button>
          </div>
        </div>
      </div>

      {/* Live Demo Result + Answer Key */}
      {demoResult && (
        <div className="rounded-xl border border-[#C6E5D6] bg-white p-5 shadow-card space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <StatusBadge label={demoResult.label} variant="warning" />
              <h3 className="mt-1 text-base font-bold text-[#1B263B]">
                Demo Completed — Assessment: {demoResult.assessment}
              </h3>
              <p className="text-xs text-[#526075]">
                Claims: {demoResult.claims_count} &bull; Evidence: {demoResult.evidence_count} &bull; Contradictions: {demoResult.issues_count} &bull; Missing Info: {demoResult.missing_info_count} &bull; PDF: {demoResult.pdf_report_bytes} bytes
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Link
                to={`/audits/${demoResult.audit_id}/results`}
                className="inline-flex items-center gap-1 rounded-lg bg-[#23354D] px-3 py-1.5 text-xs font-semibold text-white"
              >
                Open Audit Results <ExternalLink className="h-3.5 w-3.5" />
              </Link>
              <Link
                to={`/investigations/${demoResult.investigation_id}`}
                className="inline-flex items-center gap-1 rounded-lg border border-[#D8D1C4] px-3 py-1.5 text-xs font-semibold text-[#1B263B]"
              >
                Open Investigation Workspace <ExternalLink className="h-3.5 w-3.5" />
              </Link>
            </div>
          </div>
        </div>
      )}

      {answerKey?.expected_issues?.length > 0 && (
        <details className="rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card">
          <summary className="cursor-pointer text-xs font-bold text-[#23354D]">
            Synthetic Demo Ground-Truth Answer Key ({answerKey.expected_issues.length} planted issues)
          </summary>
          <div className="mt-3 space-y-2">
            {answerKey.expected_issues.map((iss: any) => (
              <div key={iss.id} className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3 text-xs">
                <span className="font-mono font-bold text-[#2E8B8B]">{iss.id}</span> &bull; <strong>{iss.type}</strong> (Pages {iss.pages.join(', ')})
                <p className="mt-0.5 text-[#526075]">{iss.description}</p>
              </div>
            ))}
          </div>
        </details>
      )}

      {/* Security Validation Results */}
      {secReport && (
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-[#1B263B]">
              Security Validation Report ({secReport.passed_cases}/{secReport.total_cases} Passed)
            </h3>
            <span className="text-[11px] text-[#526075]">{secReport.scope_note}</span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-[#FCFBF8] text-[#526075]">
                <tr>
                  <th className="px-3 py-2">Case</th>
                  <th className="px-3 py-2">Expected</th>
                  <th className="px-3 py-2">Actual</th>
                  <th className="px-3 py-2">Severity</th>
                  <th className="px-3 py-2">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#F0ECE3]">
                {secReport.cases.map((c: any) => (
                  <tr key={c.test_case}>
                    <td className="px-3 py-2 font-mono font-bold">{c.test_case}</td>
                    <td className="px-3 py-2">{c.expected_result}</td>
                    <td className="px-3 py-2 text-[#526075]">{c.actual_result}</td>
                    <td className="px-3 py-2">{c.severity}</td>
                    <td className="px-3 py-2">
                      <StatusBadge label={c.passed ? 'Passed' : 'Failed'} variant={c.passed ? 'success' : 'danger'} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Performance Benchmark Results */}
      {perfReport && (
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-[#1B263B]">
              Measured Performance Benchmarks ({perfReport.measured_summary.throughput_ops_per_sec} ops/sec)
            </h3>
            <StatusBadge
              label={perfReport.all_targets_met ? 'All Targets Met' : 'Threshold Exceeded'}
              variant={perfReport.all_targets_met ? 'success' : 'warning'}
            />
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            {perfReport.workloads.map((w: any) => (
              <div key={w.workload} className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3 text-xs">
                <p className="font-semibold text-[#526075]">{w.workload}</p>
                <p className="mt-1 text-base font-bold text-[#1B263B] tabular-nums">
                  {w.measured_value} {w.unit}
                </p>
                <p className="text-[10px] text-[#64748B]">Target &le; {w.target_threshold} {w.unit}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Backup Verification Result */}
      {backupResult && (
        <div className="rounded-xl border border-[#C6E5D6] bg-[#E7F4EE] p-4 text-xs text-[#286B4F]">
          <strong>Backup Verified:</strong> {backupResult.path || backupResult.status} ({backupResult.size_bytes || 0} bytes) &bull; Restore check: {String(backupResult.verification?.verified ?? backupResult.error)}
        </div>
      )}

      {aiProbe && (
        <div className="rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] p-4 text-xs text-[#355A8A]">
          <strong>Live AI Probe:</strong> provider={aiProbe.provider} &bull; status={aiProbe.status} &bull; {aiProbe.note || aiProbe.failure_type || `tokens=${aiProbe.input_tokens}/${aiProbe.output_tokens}`}
        </div>
      )}

      {loadReport && (
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-[#1B263B]">
              Multi-User Load Test Report ({loadReport.test_duration_seconds}s, peak {loadReport.peak_traced_memory_mb} MB)
            </h3>
            <StatusBadge label={loadReport.all_passed ? '0% Errors' : 'Errors Detected'} variant={loadReport.all_passed ? 'success' : 'danger'} />
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-[#FCFBF8] text-[#526075]">
                <tr>
                  <th className="px-3 py-2">Users</th>
                  <th className="px-3 py-2">RPS</th>
                  <th className="px-3 py-2">p50 (ms)</th>
                  <th className="px-3 py-2">p95 (ms)</th>
                  <th className="px-3 py-2">p99 (ms)</th>
                  <th className="px-3 py-2">Error %</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#F0ECE3]">
                {loadReport.levels.map((lv: any) => (
                  <tr key={lv.concurrent_users}>
                    <td className="px-3 py-2 font-bold">{lv.concurrent_users}</td>
                    <td className="px-3 py-2 tabular-nums">{lv.requests_per_second}</td>
                    <td className="px-3 py-2 tabular-nums">{lv.p50_latency_ms}</td>
                    <td className="px-3 py-2 tabular-nums">{lv.p95_latency_ms}</td>
                    <td className="px-3 py-2 tabular-nums">{lv.p99_latency_ms}</td>
                    <td className="px-3 py-2 tabular-nums">{lv.error_rate_pct}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 6-Category Readiness Checklist */}
      {readiness && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {categories.map((cat) => {
            const catItems = readiness.items.filter((i: any) => i.category === cat);
            return (
              <div key={cat} className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
                <div className="flex items-center justify-between border-b border-[#F0ECE3] pb-2">
                  <h3 className="text-sm font-bold text-[#1B263B]">{cat}</h3>
                  <span className="text-xs font-semibold text-[#526075]">
                    {catItems.filter((i: any) => i.status === 'Passed').length}/{catItems.length} Passed
                  </span>
                </div>
                <div className="space-y-2.5">
                  {catItems.map((it: any) => (
                    <div key={it.item_key} className="flex items-start justify-between gap-2 text-xs">
                      <div className="min-w-0">
                        <p className="font-semibold text-[#1B263B] flex items-center gap-1.5">
                          {it.status === 'Passed' && <CheckCircle2 className="h-3.5 w-3.5 text-[#3A8E6B] shrink-0" />}
                          {it.title}
                        </p>
                        <p className="text-[11px] text-[#526075]">{it.evidence_summary}</p>
                        <p className="text-[10px] text-[#64748B]">
                          Ref: {it.evidence_reference} {it.required_remediation ? `• Remediation: ${it.required_remediation}` : ''}
                        </p>
                      </div>
                      <StatusBadge
                        label={it.status}
                        variant={
                          it.status === 'Passed'
                            ? 'success'
                            : it.status === 'Failed' || it.status === 'Blocked'
                            ? 'danger'
                            : 'warning'
                        }
                      />
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </motion.div>
  );
};
