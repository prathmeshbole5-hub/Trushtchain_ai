import React, { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { motion } from 'framer-motion';
import { Search, ArrowUpRight, History, FilePlus2 } from 'lucide-react';
import { api } from '../services/api';
import { AuditSummary } from '../types/audit';
import { StatusBadge } from '../components/StatusBadge';
import { EmptyState } from '../components/EmptyState';

export const AuditHistoryPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const [search, setSearch] = useState(searchParams.get('q') || '');
  const [assessment, setAssessment] = useState('all');
  const [status, setStatus] = useState('all');
  const [audits, setAudits] = useState<AuditSummary[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .listAudits({ search, assessment, status })
      .then((rows) => {
        if (active) setAudits(rows);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [search, assessment, status]);

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
            Audit Ledger
          </p>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B]">
            Audit History
          </h1>
        </div>
        <Link
          to="/new-audit"
          className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A]"
        >
          <FilePlus2 className="h-4 w-4" />
          New Audit
        </Link>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter by report name or Audit ID..."
            className="w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] py-2 pl-9 pr-3 text-sm text-[#1B263B] focus:border-[#4A6FA5] focus:outline-none"
          />
        </div>
        <select
          value={assessment}
          onChange={(e) => setAssessment(e.target.value)}
          className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
        >
          <option value="all">All Assessments</option>
          <option value="Evidence-supported">Evidence-supported</option>
          <option value="Review required">Review required</option>
          <option value="Significant concerns">Significant concerns</option>
        </select>
        <select
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
        >
          <option value="all">All Statuses</option>
          <option value="completed">Completed</option>
          <option value="processing">Processing</option>
          <option value="failed">Failed</option>
        </select>
      </div>

      {/* Table */}
      <div className="overflow-hidden rounded-xl border border-[#E7E2D8] bg-white shadow-card">
        {loading ? (
          <div className="p-6 space-y-3">
            {[...Array(4)].map((_, i) => (
              <div key={i} className="h-12 animate-pulse rounded-lg bg-[#F7F5EF]" />
            ))}
          </div>
        ) : audits.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-[#FCFBF8] text-xs font-semibold uppercase tracking-wider text-[#526075]">
                <tr>
                  <th className="px-5 py-3">Audit ID</th>
                  <th className="px-5 py-3">Document Name</th>
                  <th className="px-5 py-3">Type</th>
                  <th className="px-5 py-3">Upload Date</th>
                  <th className="px-5 py-3">Claims</th>
                  <th className="px-5 py-3">Issues</th>
                  <th className="px-5 py-3">Assessment</th>
                  <th className="px-5 py-3 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#F0ECE3]">
                {audits.map((a) => (
                  <tr key={a.id} className="hover:bg-[#FCFBF8]">
                    <td className="px-5 py-3.5 font-mono text-xs text-[#526075]">{a.id}</td>
                    <td className="px-5 py-3.5 font-medium text-[#1B263B]">{a.document_filename}</td>
                    <td className="px-5 py-3.5 uppercase text-xs text-[#526075]">{a.file_type}</td>
                    <td className="px-5 py-3.5 text-[#526075]">
                      {new Date(a.upload_timestamp).toLocaleDateString()}
                    </td>
                    <td className="px-5 py-3.5 tabular-nums">{a.claims_count}</td>
                    <td className="px-5 py-3.5 tabular-nums">{a.issues_count}</td>
                    <td className="px-5 py-3.5">
                      <StatusBadge label={a.assessment || a.processing_status} />
                    </td>
                    <td className="px-5 py-3.5 text-right">
                      <Link
                        to={
                          a.processing_status === 'processing' || a.processing_status === 'queued'
                            ? `/audits/${a.id}/investigate`
                            : `/audits/${a.id}/results`
                        }
                        className="inline-flex items-center gap-1 rounded-md border border-[#E0D9CC] bg-white px-3 py-1.5 text-xs font-semibold text-[#23354D] hover:bg-[#F7F5EF]"
                      >
                        Open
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
              icon={History}
              title="No audits found"
              description="No persisted audits match your current search or filter criteria."
            />
          </div>
        )}
      </div>
    </motion.div>
  );
};
