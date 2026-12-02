import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { Server, Database, Cpu, Activity, PlayCircle } from 'lucide-react';
import { KpiCard } from '../components/KpiCard';
import { StatusBadge } from '../components/StatusBadge';

export const MonitoringPage: React.FC = () => {
  const [metrics, setMetrics] = useState<any>(null);
  const [tasks, setTasks] = useState<any[]>([]);
  const [bench, setBench] = useState<any>(null);
  const [runningBench, setRunningBench] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const loadData = async () => {
    try {
      const [mRes, tRes] = await Promise.all([fetch('/metrics'), fetch('/api/tasks')]);
      if (mRes.ok) {
        setMetrics(await mRes.json());
        setErr(null);
      } else {
        setErr('System monitoring requires Organization Admin or Super Admin role.');
      }
      if (tRes.ok) setTasks(await tRes.json());
    } catch {
      setErr('Unable to load monitoring metrics.');
    }
  };

  useEffect(() => {
    loadData();
  }, []);

  const handleBenchmark = async () => {
    setRunningBench(true);
    try {
      const res = await fetch('/api/benchmarks/run', { method: 'POST' });
      if (res.ok) setBench(await res.json());
    } finally {
      setRunningBench(false);
    }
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
            Operations &amp; Reliability
          </p>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
            System Monitoring &amp; Benchmarks
          </h1>
        </div>
        <button
          onClick={handleBenchmark}
          disabled={runningBench}
          className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
        >
          <PlayCircle className="h-4 w-4" />
          {runningBench ? 'Running Benchmark...' : 'Run Evaluation Benchmark'}
        </button>
      </div>

      {err && (
        <div className="rounded-xl border border-[#F0DCB1] bg-[#FBF3E2] p-4 text-sm text-[#9A6A16]">
          {err}
        </div>
      )}

      {metrics && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <KpiCard
            label="API Status"
            value={metrics.api_status.toUpperCase()}
            subtitle={`Env: ${metrics.environment}`}
            icon={Server}
            accentColor="green"
          />
          <KpiCard
            label="Database Health"
            value={metrics.database_status.toUpperCase()}
            subtitle={`Storage: ${metrics.storage_backend}`}
            icon={Database}
            accentColor="teal"
          />
          <KpiCard
            label="Request Volume"
            value={metrics.total_requests}
            subtitle={`Avg latency: ${metrics.avg_latency_ms} ms`}
            icon={Activity}
            accentColor="blue"
          />
          <KpiCard
            label="Worker Queue"
            value={metrics.worker?.completed ?? 0}
            subtitle={`${metrics.worker?.running ?? 0} running • ${metrics.worker?.failed ?? 0} failed`}
            icon={Cpu}
            accentColor="mustard"
          />
        </div>
      )}

      {bench && (
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-base font-semibold text-[#1B263B]">
              Reproducible Benchmark Results (n={bench.benchmark_size})
            </h3>
            <div className="flex gap-2">
              <StatusBadge label={`Recall@1: ${(bench.retrieval_recall_at_1 * 100).toFixed(0)}%`} variant="success" />
              <StatusBadge label={`NLI Acc: ${(bench.nli_accuracy * 100).toFixed(0)}%`} variant="info" />
            </div>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {bench.cases.map((c: any) => (
              <div key={c.id} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3 text-xs">
                <div className="flex justify-between font-semibold">
                  <span>{c.id} ({c.type})</span>
                  <StatusBadge label={c.nli_match ? 'Pass' : 'Mismatch'} variant={c.nli_match ? 'success' : 'danger'} />
                </div>
                <p className="mt-1 text-[#526075]">
                  Retrieval Hit: {c.retrieval_hit ? 'Yes' : 'No'} &bull; NLI: {c.predicted_nli} (expected {c.expected_nli})
                </p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Background Tasks Table */}
      <div className="overflow-hidden rounded-xl border border-[#E7E2D8] bg-white shadow-card">
        <div className="border-b border-[#E7E2D8] px-5 py-4">
          <h3 className="text-base font-semibold text-[#1B263B]">
            Background Task Queue ({tasks.length})
          </h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="bg-[#FCFBF8] text-xs font-semibold uppercase text-[#526075]">
              <tr>
                <th className="px-5 py-3">Task ID</th>
                <th className="px-5 py-3">Resource</th>
                <th className="px-5 py-3">Type</th>
                <th className="px-5 py-3">Status</th>
                <th className="px-5 py-3">Retries</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#F0ECE3]">
              {tasks.map((t) => (
                <tr key={t.id}>
                  <td className="px-5 py-3 font-mono text-xs">{t.id}</td>
                  <td className="px-5 py-3 font-mono text-xs text-[#4A6FA5]">{t.resource_id}</td>
                  <td className="px-5 py-3 text-xs text-[#526075]">{t.task_type}</td>
                  <td className="px-5 py-3">
                    <StatusBadge label={t.status} />
                  </td>
                  <td className="px-5 py-3 tabular-nums text-xs">{t.retry_count}</td>
                </tr>
              ))}
              {tasks.length === 0 && (
                <tr>
                  <td colSpan={5} className="px-5 py-6 text-center text-xs text-[#64748B]">
                    No background tasks recorded in this organization yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </motion.div>
  );
};
