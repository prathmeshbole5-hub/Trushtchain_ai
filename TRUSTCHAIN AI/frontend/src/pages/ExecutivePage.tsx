import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { Building2, FileBarChart2, CalendarClock } from 'lucide-react';
import { KpiCard } from '../components/KpiCard';
import { StatusBadge } from '../components/StatusBadge';

export const ExecutivePage: React.FC = () => {
  const [overview, setOverview] = useState<any>(null);
  const [trends, setTrends] = useState<any>(null);
  const [reports, setReports] = useState<any[]>([]);
  const [schedules, setSchedules] = useState<any[]>([]);
  const [freq, setFreq] = useState('weekly');

  const loadAll = async () => {
    const [oRes, tRes, rRes, sRes] = await Promise.all([
      fetch('/api/executive/overview'),
      fetch('/api/executive/risk-trends'),
      fetch('/api/executive/reports'),
      fetch('/api/executive/schedules'),
    ]);
    if (oRes.ok) setOverview(await oRes.json());
    if (tRes.ok) setTrends(await tRes.json());
    if (rRes.ok) setReports(await rRes.json());
    if (sRes.ok) setSchedules(await sRes.json());
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleGenReport = async () => {
    await fetch('/api/executive/reports', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: 'Executive Audit & Risk Snapshot', date_range_label: 'Current Period' }),
    });
    await loadAll();
  };

  const handleSchedule = async () => {
    await fetch('/api/executive/schedules', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ frequency: freq, channel: 'in_app_executive_feed' }),
    });
    await loadAll();
  };

  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
            Decision Reporting
          </p>
          <h1 className="mt-1 text-2xl font-bold text-[#1B263B] sm:text-3xl">
            Executive Intelligence Dashboard
          </h1>
        </div>
        <button
          onClick={handleGenReport}
          className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A]"
        >
          <FileBarChart2 className="h-4 w-4" />
          Generate Executive Report
        </button>
      </div>

      {overview && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <KpiCard
            label="Total Investigations"
            value={overview.total_investigations}
            subtitle={`${overview.completed_investigations} completed`}
            icon={Building2}
            accentColor="blue"
          />
          <KpiCard
            label="Approved"
            value={overview.approved_investigations}
            subtitle={`${overview.pending_reviews} pending review`}
            icon={FileBarChart2}
            accentColor="green"
          />
          <KpiCard
            label="High-Priority Findings"
            value={overview.high_priority_findings}
            subtitle={`${overview.unresolved_findings} unresolved`}
            icon={FileBarChart2}
            accentColor="terracotta"
          />
          <KpiCard
            label="Agent Disagreements"
            value={overview.unresolved_disagreements}
            subtitle={`${overview.agent_findings_total} total agent findings`}
            icon={CalendarClock}
            accentColor="mustard"
          />
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {trends && (
          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
            <h3 className="text-base font-semibold text-[#1B263B]">Risk Trends (Frequency vs Severity)</h3>
            <p className="text-xs text-[#526075]">{trends.note}</p>
            <div className="space-y-2">
              {trends.recurring_categories.map((c: any) => (
                <div key={c.category} className="flex justify-between rounded bg-[#FCFBF8] px-3 py-2 text-xs">
                  <span className="font-semibold text-[#1B263B]">{c.category}</span>
                  <StatusBadge label={`Count: ${c.frequency}`} />
                </div>
              ))}
            </div>
          </div>
        )}

        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
          <h3 className="text-base font-semibold text-[#1B263B]">Scheduled Executive Reports</h3>
          <div className="flex gap-2">
            <select
              value={freq}
              onChange={(e) => setFreq(e.target.value)}
              className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-xs font-semibold"
            >
              <option value="weekly">Weekly</option>
              <option value="monthly">Monthly</option>
              <option value="quarterly">Quarterly</option>
            </select>
            <button
              onClick={handleSchedule}
              className="rounded-lg bg-[#2E8B8B] px-4 py-2 text-xs font-semibold text-white"
            >
              Add Schedule
            </button>
          </div>
          <div className="space-y-2">
            {schedules.map((s) => (
              <div key={s.id} className="flex justify-between rounded bg-[#FCFBF8] px-3 py-2 text-xs">
                <span className="font-semibold uppercase">{s.frequency}</span>
                <StatusBadge label={s.is_active ? 'Active' : 'Paused'} variant="success" />
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
        <h3 className="text-base font-semibold text-[#1B263B]">Generated Executive Reports ({reports.length})</h3>
        {reports.map((r) => (
          <div key={r.id} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3.5 text-xs">
            <div className="flex justify-between font-semibold">
              <span>{r.title} ({r.id})</span>
              <span className="text-[#526075]">{new Date(r.created_at).toLocaleString()}</span>
            </div>
            <p className="mt-1 text-[#526075]">
              Investigations: {r.report?.overview?.total_investigations ?? 0} &bull; High-Priority:{' '}
              {r.report?.overview?.high_priority_findings ?? 0}
            </p>
          </div>
        ))}
      </div>
    </motion.div>
  );
};
