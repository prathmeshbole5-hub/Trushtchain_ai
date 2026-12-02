import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { Award, PlayCircle, AlertTriangle } from 'lucide-react';
import { StatusBadge } from '../components/StatusBadge';

export const BenchmarkLabPage: React.FC = () => {
  const [datasets, setDatasets] = useState<any[]>([]);
  const [runs, setRuns] = useState<any[]>([]);
  const [compare, setCompare] = useState<any>(null);
  const [runningKey, setRunningKey] = useState<string | null>(null);

  const loadAll = async () => {
    const [dRes, rRes, cRes] = await Promise.all([
      fetch('/api/benchmarks/datasets'),
      fetch('/api/benchmarks/runs'),
      fetch('/api/benchmarks/compare'),
    ]);
    if (dRes.ok) setDatasets(await dRes.json());
    if (rRes.ok) setRuns(await rRes.json());
    if (cRes.ok) setCompare(await cRes.json());
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleRun = async (key: string) => {
    setRunningKey(key);
    try {
      await fetch('/api/benchmarks/run-domain', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dataset_key: key }),
      });
      await loadAll();
    } finally {
      setRunningKey(null);
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      <div>
        <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
          Reproducible Evaluation
        </p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
          TrustChain Benchmark Lab
        </h1>
        <p className="mt-1 text-sm text-[#526075]">
          Evaluate domain engines against versioned ground-truth datasets and monitor for regressions.
        </p>
      </div>

      {compare && (
        <div
          className={`flex items-center gap-2 rounded-xl border p-4 text-xs font-medium ${
            compare.regression_warning
              ? 'border-[#F3CBC1] bg-[#FCECE8] text-[#A84832]'
              : 'border-[#DCE5EE] bg-[#F7FAFC] text-[#355A8A]'
          }`}
        >
          {compare.regression_warning && <AlertTriangle className="h-4 w-4 shrink-0" />}
          <span>{compare.note}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        {datasets.map((ds) => (
          <div key={ds.dataset_key} className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
            <div className="flex items-center justify-between">
              <Award className="h-5 w-5 text-[#2E8B8B]" />
              <StatusBadge label={`v${ds.version} • n=${ds.sample_size}`} />
            </div>
            <h3 className="text-sm font-bold text-[#1B263B]">{ds.name}</h3>
            <p className="text-xs text-[#526075]">Engine: {ds.engine_name}</p>
            <button
              onClick={() => handleRun(ds.dataset_key)}
              disabled={runningKey === ds.dataset_key}
              className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-[#23354D] px-3 py-2 text-xs font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
            >
              <PlayCircle className="h-3.5 w-3.5" />
              {runningKey === ds.dataset_key ? 'Running...' : 'Run Benchmark'}
            </button>
          </div>
        ))}
      </div>

      <div className="overflow-hidden rounded-xl border border-[#E7E2D8] bg-white shadow-card">
        <div className="border-b border-[#E7E2D8] px-5 py-4">
          <h3 className="text-base font-semibold text-[#1B263B]">Benchmark Run History ({runs.length})</h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="bg-[#FCFBF8] text-xs font-semibold uppercase text-[#526075]">
              <tr>
                <th className="px-5 py-3">Run ID</th>
                <th className="px-5 py-3">Dataset</th>
                <th className="px-5 py-3">Engine</th>
                <th className="px-5 py-3">Sample Size</th>
                <th className="px-5 py-3">Accuracy</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#F0ECE3]">
              {runs.map((r) => (
                <tr key={r.id}>
                  <td className="px-5 py-3 font-mono text-xs">{r.id}</td>
                  <td className="px-5 py-3 font-medium text-[#1B263B]">{r.dataset_name}</td>
                  <td className="px-5 py-3 text-xs text-[#526075]">{r.engine_name}</td>
                  <td className="px-5 py-3 tabular-nums text-xs">{r.sample_size}</td>
                  <td className="px-5 py-3">
                    <StatusBadge
                      label={`${((r.metrics?.accuracy || 0) * 100).toFixed(1)}%`}
                      variant={(r.metrics?.accuracy || 0) >= 0.8 ? 'success' : 'warning'}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </motion.div>
  );
};
