import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { GitCompare, ArrowRight, AlertCircle } from 'lucide-react';
import { api } from '../services/api';
import { investigationApi } from '../services/investigationApi';
import { AuditSummary } from '../types/audit';
import { DocumentComparisonResult } from '../types/investigation';
import { StatusBadge } from '../components/StatusBadge';

export const VersionComparePage: React.FC = () => {
  const [audits, setAudits] = useState<AuditSummary[]>([]);
  const [sourceId, setSourceId] = useState('');
  const [targetId, setTargetId] = useState('');
  const [comparing, setComparing] = useState(false);
  const [result, setResult] = useState<DocumentComparisonResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.listAudits({ status: 'completed' }).then((rows) => {
      setAudits(rows);
      if (rows.length >= 2) {
        setSourceId(rows[1].id);
        setTargetId(rows[0].id);
      } else if (rows.length === 1) {
        setSourceId(rows[0].id);
        setTargetId(rows[0].id);
      }
    });
  }, []);

  const handleCompare = async () => {
    if (!sourceId || !targetId) return;
    setComparing(true);
    setError(null);
    try {
      const res = await investigationApi.compareDocuments(sourceId, targetId);
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Comparison failed');
    } finally {
      setComparing(false);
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
          Document Version Intelligence
        </p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
          Document Version Comparison
        </h1>
        <p className="mt-1 text-sm text-[#526075]">
          Compare two audited report versions to inspect added, removed, and modified claims and figures.
        </p>
      </div>

      {/* Selector Bar */}
      <div className="flex flex-wrap items-end gap-4 rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
        <div className="flex-1 min-w-[220px]">
          <label className="block text-xs font-semibold text-[#526075]">Baseline Version (V1)</label>
          <select
            value={sourceId}
            onChange={(e) => setSourceId(e.target.value)}
            className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
          >
            {audits.map((a) => (
              <option key={a.id} value={a.id}>
                {a.document_filename} ({a.id})
              </option>
            ))}
          </select>
        </div>
        <ArrowRight className="mb-2.5 hidden h-5 w-5 text-[#526075] sm:block" />
        <div className="flex-1 min-w-[220px]">
          <label className="block text-xs font-semibold text-[#526075]">Updated Version (V2)</label>
          <select
            value={targetId}
            onChange={(e) => setTargetId(e.target.value)}
            className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
          >
            {audits.map((a) => (
              <option key={a.id} value={a.id}>
                {a.document_filename} ({a.id})
              </option>
            ))}
          </select>
        </div>
        <button
          onClick={handleCompare}
          disabled={!sourceId || !targetId || comparing}
          className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
        >
          <GitCompare className="h-4 w-4" />
          {comparing ? 'Comparing...' : 'Compare Versions'}
        </button>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-4 text-sm text-[#A84832]">
          <AlertCircle className="h-4 w-4" />
          {error}
        </div>
      )}

      {result && (
        <div className="space-y-6">
          {/* Summary Strip */}
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <div className="rounded-xl border border-[#C6E5D6] bg-[#E7F4EE] p-4">
              <p className="text-xs font-semibold text-[#286B4F]">Added Blocks</p>
              <p className="mt-1 text-2xl font-bold text-[#1B263B] tabular-nums">
                {result.text_diff_summary.added_count}
              </p>
            </div>
            <div className="rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-4">
              <p className="text-xs font-semibold text-[#A84832]">Removed Blocks</p>
              <p className="mt-1 text-2xl font-bold text-[#1B263B] tabular-nums">
                {result.text_diff_summary.removed_count}
              </p>
            </div>
            <div className="rounded-xl border border-[#C9DAEE] bg-[#EAF1F8] p-4">
              <p className="text-xs font-semibold text-[#355A8A]">Modified Blocks</p>
              <p className="mt-1 text-2xl font-bold text-[#1B263B] tabular-nums">
                {result.text_diff_summary.modified_count}
              </p>
            </div>
            <div className="rounded-xl border border-[#F0DCB1] bg-[#FBF3E2] p-4">
              <p className="text-xs font-semibold text-[#9A6A16]">Claim Changes</p>
              <p className="mt-1 text-2xl font-bold text-[#1B263B] tabular-nums">
                {result.claim_changes.length}
              </p>
            </div>
          </div>

          {/* Impact Note */}
          <div className="rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] p-4 text-xs text-[#355A8A]">
            <span className="font-semibold">Version Impact Policy: </span>
            {result.impact_summary.note}
          </div>

          {/* Claim Changes Table */}
          <div className="overflow-hidden rounded-xl border border-[#E7E2D8] bg-white shadow-card">
            <div className="border-b border-[#E7E2D8] px-5 py-4">
              <h3 className="text-base font-semibold text-[#1B263B]">Claim Changes &amp; Impact</h3>
            </div>
            {result.claim_changes.length > 0 ? (
              <div className="divide-y divide-[#F0ECE3]">
                {result.claim_changes.map((cc, idx) => (
                  <div key={idx} className="p-4 space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusBadge
                        label={cc.change_type}
                        variant={
                          cc.change_type === 'Added'
                            ? 'success'
                            : cc.change_type === 'Removed'
                            ? 'danger'
                            : 'info'
                        }
                      />
                      <StatusBadge label={cc.category} variant="default" />
                      <span className="text-xs text-[#64748B]">{cc.impact_note}</span>
                    </div>
                    {cc.previous_claim && (
                      <p className="rounded bg-[#FCECE8]/60 p-2 text-xs text-[#A84832]">
                        <span className="font-semibold">Before (p.{cc.page_before ?? '?'}): </span>
                        {cc.previous_claim}
                      </p>
                    )}
                    {cc.new_claim && (
                      <p className="rounded bg-[#E7F4EE]/60 p-2 text-xs text-[#286B4F]">
                        <span className="font-semibold">After (p.{cc.page_after ?? '?'}): </span>
                        {cc.new_claim}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <p className="p-6 text-sm text-[#64748B]">No claim-level differences detected.</p>
            )}
          </div>

          {/* Side-by-side Text Diff Blocks */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
              <h3 className="text-sm font-bold text-[#A84832]">Removed / Prior Text</h3>
              {result.text_diff_summary.removed_blocks.map((b, i) => (
                <p key={i} className="rounded-lg bg-[#FCECE8] p-3 text-xs text-[#1B263B]">
                  {b}
                </p>
              ))}
              {result.text_diff_summary.modified_blocks.map((m, i) => (
                <p key={`m1-${i}`} className="rounded-lg bg-[#EAF1F8] p-3 text-xs text-[#1B263B]">
                  <span className="font-semibold text-[#355A8A]">Modified Before: </span>
                  {m.before}
                </p>
              ))}
            </div>
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
              <h3 className="text-sm font-bold text-[#286B4F]">Added / Updated Text</h3>
              {result.text_diff_summary.added_blocks.map((b, i) => (
                <p key={i} className="rounded-lg bg-[#E7F4EE] p-3 text-xs text-[#1B263B]">
                  {b}
                </p>
              ))}
              {result.text_diff_summary.modified_blocks.map((m, i) => (
                <p key={`m2-${i}`} className="rounded-lg bg-[#EAF1F8] p-3 text-xs text-[#1B263B]">
                  <span className="font-semibold text-[#355A8A]">Modified After: </span>
                  {m.after}
                </p>
              ))}
            </div>
          </div>
        </div>
      )}
    </motion.div>
  );
};
