import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { ShieldAlert, PlayCircle } from 'lucide-react';
import { StatusBadge } from '../components/StatusBadge';

export const RedTeamPage: React.FC = () => {
  const [results, setResults] = useState<any[]>([]);
  const [running, setRunning] = useState(false);

  const loadResults = async () => {
    const res = await fetch('/api/security/red-team/results');
    if (res.ok) setResults(await res.json());
  };

  useEffect(() => {
    loadResults();
  }, []);

  const handleRun = async () => {
    setRunning(true);
    try {
      await fetch('/api/security/red-team/run', { method: 'POST' });
      await loadResults();
    } finally {
      setRunning(false);
    }
  };

  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-[#C8644B]">
            Adversarial AI Security
          </p>
          <h1 className="mt-1 text-2xl font-bold text-[#1B263B] sm:text-3xl">
            AI Security &amp; Red Team Center
          </h1>
        </div>
        <button
          onClick={handleRun}
          disabled={running}
          className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A]"
        >
          <PlayCircle className="h-4 w-4" />
          {running ? 'Running Suite...' : 'Run Red Team Suite'}
        </button>
      </div>

      <div className="space-y-3">
        {results.map((r) => (
          <div key={r.id} className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-[#C8644B]" />
                <span className="font-mono text-xs font-bold">{r.case_code}</span>
                <StatusBadge label={r.attack_category} variant="info" />
                <StatusBadge label={r.severity} variant="warning" />
              </div>
              <StatusBadge label={r.passed ? 'Blocked / Pass' : 'Vulnerable / Fail'} variant={r.passed ? 'success' : 'danger'} />
            </div>
            <p className="text-xs text-[#526075]">
              <span className="font-semibold text-[#1B263B]">Affected Agent: </span>
              {r.affected_agent} &bull; {r.actual_behavior}
            </p>
          </div>
        ))}
        {results.length === 0 && (
          <div className="rounded-xl border border-dashed border-[#E7E2D8] bg-[#FCFBF8] p-8 text-center text-sm text-[#64748B]">
            Click "Run Red Team Suite" to test prompt injection, tool permissions, and contract validation.
          </div>
        )}
      </div>
    </motion.div>
  );
};
