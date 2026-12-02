import React, { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  FileCheck2,
  ListChecks,
  AlertTriangle,
  GitCompareArrows,
  ArrowUpRight,
  FilePlus2,
  Clock,
  Sparkles,
  Search,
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
import { DashboardStats } from '../types/audit';
import { KpiCard } from '../components/KpiCard';
import { StatusBadge } from '../components/StatusBadge';
import { EmptyState } from '../components/EmptyState';

const CHART_COLORS: Record<string, string> = {
  'Evidence-supported': '#3A8E6B',
  'Review required': '#D49A35',
  'Significant concerns': '#C8644B',
  'In Progress': '#4A6FA5',
};

export const DashboardPage: React.FC = () => {
  const navigate = useNavigate();
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [quickSearch, setQuickSearch] = useState('');

  useEffect(() => {
    let active = true;
    api
      .getDashboard()
      .then((data) => {
        if (active) {
          setStats(data);
          setError(null);
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Failed to load dashboard');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const todayFormatted = new Intl.DateTimeFormat('en-US', {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
    year: 'numeric',
  }).format(new Date());

  const handleQuickSearch = (e: React.FormEvent) => {
    e.preventDefault();
    navigate(quickSearch.trim() ? `/history?q=${encodeURIComponent(quickSearch.trim())}` : '/history');
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      {/* Header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
            {todayFormatted}
          </p>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
            Audit Operations Overview
          </h1>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <form onSubmit={handleQuickSearch} className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
            <input
              type="text"
              value={quickSearch}
              onChange={(e) => setQuickSearch(e.target.value)}
              placeholder="Search audits..."
              className="w-48 rounded-lg border border-[#E0D9CC] bg-white py-2 pl-9 pr-3 text-sm text-[#1B263B] placeholder:text-[#8A94A6] focus:border-[#4A6FA5] focus:outline-none sm:w-56"
            />
          </form>
          <Link
            to="/new-audit"
            className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-[#19273A]"
          >
            <FilePlus2 className="h-4 w-4" />
            New Audit
          </Link>
        </div>
      </div>

      {/* Prominent Quick Action Banner */}
      <div className="flex flex-col justify-between gap-4 rounded-xl border border-[#DCE5EE] bg-gradient-to-r from-white via-[#FCFBF8] to-[#F2F6FA] p-5 shadow-card sm:flex-row sm:items-center">
        <div className="flex items-start gap-3.5">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-[#E6F3F3] text-[#2E8B8B]">
            <Sparkles className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-base font-semibold text-[#1B263B]">
              Analyze a New Report
            </h2>
            <p className="mt-0.5 text-sm text-[#526075]">
              Upload a PDF, DOCX, or TXT report to extract claims, match internal evidence, flag contradictions, and surface missing documentation.
            </p>
          </div>
        </div>
        <Link
          to="/new-audit"
          className="inline-flex shrink-0 items-center justify-center gap-2 rounded-lg bg-[#2E8B8B] px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-[#257373]"
        >
          Analyze a New Report
          <ArrowUpRight className="h-4 w-4" />
        </Link>
      </div>

      {error && (
        <div className="rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-4 text-sm text-[#A84832]">
          {error}
        </div>
      )}

      {/* KPI Cards */}
      {loading ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {[...Array(4)].map((_, i) => (
            <div key={i} className="h-32 animate-pulse rounded-xl border border-[#E7E2D8] bg-white p-5" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <KpiCard
            label="Total Reports Audited"
            value={stats?.total_reports_audited ?? 0}
            subtitle="Persisted in audit ledger"
            icon={FileCheck2}
            accentColor="blue"
          />
          <KpiCard
            label="Claims Analyzed"
            value={stats?.claims_analyzed ?? 0}
            subtitle="Extracted & categorized"
            icon={ListChecks}
            accentColor="teal"
          />
          <KpiCard
            label="Reports Requiring Review"
            value={stats?.reports_requiring_review ?? 0}
            subtitle="Flagged for human check"
            icon={AlertTriangle}
            accentColor="mustard"
          />
          <KpiCard
            label="Contradictions Detected"
            value={stats?.contradictions_detected ?? 0}
            subtitle="Cross-page discrepancies"
            icon={GitCompareArrows}
            accentColor="terracotta"
          />
        </div>
      )}

      {/* Phase 2 Self-Audit Feedback Strip */}
      {!loading && stats && (
        <div className="grid grid-cols-2 gap-4 rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card sm:grid-cols-4">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
              Findings Reviewed
            </p>
            <p className="mt-1 text-xl font-bold text-[#1B263B] tabular-nums">
              {stats.total_findings_reviewed}
            </p>
          </div>
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
              Confirmed Findings
            </p>
            <p className="mt-1 text-xl font-bold text-[#3A8E6B] tabular-nums">
              {stats.confirmed_findings}
            </p>
          </div>
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
              False Positives
            </p>
            <p className="mt-1 text-xl font-bold text-[#C8644B] tabular-nums">
              {stats.false_positives}
            </p>
          </div>
          <div className="flex items-center justify-between gap-2">
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
                Audits w/ Feedback
              </p>
              <p className="mt-1 text-xl font-bold text-[#2E8B8B] tabular-nums">
                {stats.audits_with_feedback}
              </p>
            </div>
            <Link
              to="/self-audit"
              className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-2.5 py-1.5 text-xs font-semibold text-[#23354D] hover:bg-[#F0ECE3]"
            >
              Self-Audit &rarr;
            </Link>
          </div>
        </div>
      )}

      {/* Charts + Activity */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        {/* Audit Overview Chart */}
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card lg:col-span-2">
          <div className="flex items-center justify-between">
            <div>
              <h3 className="text-base font-semibold text-[#1B263B]">Audit Assessment Overview</h3>
              <p className="text-xs text-[#526075]">
                Distribution of evidence-relative audit outcomes across uploaded reports
              </p>
            </div>
          </div>
          <div className="mt-5 h-64 w-full">
            {stats && stats.total_reports_audited > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={stats.status_breakdown} margin={{ top: 8, right: 16, left: -12, bottom: 4 }}>
                  <XAxis dataKey="name" tick={{ fontSize: 12, fill: '#526075' }} axisLine={{ stroke: '#E7E2D8' }} tickLine={false} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 12, fill: '#526075' }} axisLine={false} tickLine={false} />
                  <Tooltip
                    cursor={{ fill: '#F7F5EF' }}
                    contentStyle={{
                      backgroundColor: '#FFFFFF',
                      borderColor: '#E7E2D8',
                      borderRadius: '8px',
                      fontSize: '12px',
                    }}
                  />
                  <Bar dataKey="value" radius={[6, 6, 0, 0]} maxBarSize={56}>
                    {stats.status_breakdown.map((entry) => (
                      <Cell key={entry.name} fill={CHART_COLORS[entry.name] || '#4A6FA5'} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <div className="flex h-full items-center justify-center rounded-lg border border-dashed border-[#E7E2D8] bg-[#FCFBF8] text-sm text-[#64748B]">
                Run your first report audit to populate assessment analytics.
              </div>
            )}
          </div>
        </div>

        {/* Audit Activity */}
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
          <h3 className="text-base font-semibold text-[#1B263B]">Recent Audit Activity</h3>
          <p className="text-xs text-[#526075]">Latest processing events</p>
          <div className="mt-4 space-y-3">
            {stats && stats.recent_activity.length > 0 ? (
              stats.recent_activity.slice(0, 6).map((act) => (
                <Link
                  key={act.audit_id}
                  to={
                    act.status === 'processing' || act.status === 'queued'
                      ? `/audits/${act.audit_id}/investigate`
                      : `/audits/${act.audit_id}/results`
                  }
                  className="flex items-start justify-between gap-2 rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3 transition-colors hover:border-[#D6CFC0]"
                >
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-[#1B263B]">{act.filename}</p>
                    <p className="mt-0.5 flex items-center gap-1.5 text-xs text-[#64748B]">
                      <Clock className="h-3 w-3" />
                      {new Date(act.timestamp).toLocaleDateString()} &bull; {act.audit_id}
                    </p>
                  </div>
                  <StatusBadge label={act.assessment || act.status} />
                </Link>
              ))
            ) : (
              <p className="py-10 text-center text-sm text-[#64748B]">No recent audit activity yet.</p>
            )}
          </div>
        </div>
      </div>

      {/* Recent Reports Table */}
      <div className="rounded-xl border border-[#E7E2D8] bg-white shadow-card overflow-hidden">
        <div className="flex items-center justify-between border-b border-[#E7E2D8] px-5 py-4">
          <div>
            <h3 className="text-base font-semibold text-[#1B263B]">Recent Reports</h3>
            <p className="text-xs text-[#526075]">Click any report to inspect claims, evidence, and findings</p>
          </div>
          <Link to="/history" className="text-xs font-semibold text-[#4A6FA5] hover:underline">
            View all history
          </Link>
        </div>

        {stats && stats.recent_reports.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-[#FCFBF8] text-xs font-semibold uppercase tracking-wider text-[#526075]">
                <tr>
                  <th className="px-5 py-3">Report Name</th>
                  <th className="px-5 py-3">Audit ID</th>
                  <th className="px-5 py-3">Date</th>
                  <th className="px-5 py-3">Claims</th>
                  <th className="px-5 py-3">Assessment</th>
                  <th className="px-5 py-3 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#F0ECE3]">
                {stats.recent_reports.map((rep) => (
                  <tr key={rep.id} className="transition-colors hover:bg-[#FCFBF8]">
                    <td className="px-5 py-3.5 font-medium text-[#1B263B]">{rep.document_filename}</td>
                    <td className="px-5 py-3.5 font-mono text-xs text-[#526075]">{rep.id}</td>
                    <td className="px-5 py-3.5 text-[#526075]">
                      {new Date(rep.upload_timestamp).toLocaleDateString()}
                    </td>
                    <td className="px-5 py-3.5 tabular-nums text-[#1B263B]">{rep.claims_count}</td>
                    <td className="px-5 py-3.5">
                      <StatusBadge label={rep.assessment || rep.processing_status} />
                    </td>
                    <td className="px-5 py-3.5 text-right">
                      <Link
                        to={
                          rep.processing_status === 'processing' || rep.processing_status === 'queued'
                            ? `/audits/${rep.id}/investigate`
                            : `/audits/${rep.id}/results`
                        }
                        className="inline-flex items-center gap-1 rounded-md border border-[#E0D9CC] bg-white px-3 py-1.5 text-xs font-semibold text-[#23354D] transition-colors hover:bg-[#F7F5EF]"
                      >
                        Open Audit
                        <ArrowUpRight className="h-3.5 w-3.5" />
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="p-6">
            <EmptyState
              icon={FilePlus2}
              title="No reports audited yet"
              description="Upload your first PDF, DOCX, or TXT report to begin live claim extraction and evidence verification."
              action={
                <Link
                  to="/new-audit"
                  className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-4 py-2 text-sm font-semibold text-white hover:bg-[#19273A]"
                >
                  <FilePlus2 className="h-4 w-4" />
                  Start First Audit
                </Link>
              }
            />
          </div>
        )}
      </div>
    </motion.div>
  );
};
