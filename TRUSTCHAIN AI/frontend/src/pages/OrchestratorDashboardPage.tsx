import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { Bot, CheckCircle2, AlertTriangle, ShieldCheck, Clock } from 'lucide-react';
import { KpiCard } from '../components/KpiCard';

export const OrchestratorDashboardPage: React.FC = () => {
  const [stats, setStats] = useState<any>(null);

  useEffect(() => {
    fetch('/api/orchestrator/dashboard')
      .then((r) => (r.ok ? r.json() : null))
      .then(setStats);
  }, []);

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      <div>
        <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
          Autonomous Operations
        </p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
          Multi-Agent Investigation Dashboard
        </h1>
      </div>

      {stats && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <KpiCard
            label="Total Agent Tasks"
            value={stats.total_tasks}
            subtitle={`${stats.completed_tasks} completed • ${stats.failed_tasks} failed`}
            icon={Bot}
            accentColor="blue"
          />
          <KpiCard
            label="Verified Findings"
            value={stats.verified_findings}
            subtitle={`${stats.unverified_findings} unverified/pending`}
            icon={ShieldCheck}
            accentColor="green"
          />
          <KpiCard
            label="Unresolved Disagreements"
            value={stats.disagreements}
            subtitle="Requires evidence or review"
            icon={AlertTriangle}
            accentColor="terracotta"
          />
          <KpiCard
            label="Awaiting Human Review"
            value={stats.awaiting_human_review}
            subtitle={`${stats.active_agents} active agent(s)`}
            icon={Clock}
            accentColor="mustard"
          />
        </div>
      )}

      <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card flex items-center gap-3 text-sm text-[#526075]">
        <CheckCircle2 className="h-5 w-5 text-[#2E8B8B]" />
        <span>
          All metrics reflect persisted organization-scoped orchestration tasks, adversarial verifications, and human review states.
        </span>
      </div>
    </motion.div>
  );
};
