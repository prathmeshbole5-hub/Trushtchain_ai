import React, { useState } from 'react';
import { motion } from 'framer-motion';
import { ShieldCheck, AlertTriangle, Search, Anchor, CheckCircle2 } from 'lucide-react';
import { StatusBadge } from '../components/StatusBadge';

interface IntegrityReport {
  scope_id: string;
  status: string;
  verified: boolean;
  events_checked: number;
  head_hash?: string;
  checkpoint_anchored?: boolean;
  first_invalid_event: string | null;
  expected_hash: string | null;
  actual_hash: string | null;
  verification_timestamp: string;
  note: string;
  events?: {
    id: string;
    sequence_number: number;
    event_type: string;
    actor: string;
    message: string;
    previous_hash: string;
    current_hash: string;
    timestamp: string;
  }[];
}

export const IntegrityPage: React.FC = () => {
  const [scopeId, setScopeId] = useState('');
  const [report, setReport] = useState<IntegrityReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const handleVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!scopeId.trim()) return;
    setLoading(true);
    setErr(null);
    try {
      const res = await fetch('/api/integrity/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scope_id: scopeId.trim() }),
      });
      if (!res.ok) throw new Error('Verification request failed');
      setReport(await res.json());
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : 'Verification failed');
    } finally {
      setLoading(false);
    }
  };

  const handleCheckpoint = async () => {
    if (!report?.scope_id) return;
    const res = await fetch(`/api/integrity/${report.scope_id}/checkpoint`, { method: 'POST' });
    if (res.ok) {
      const vRes = await fetch('/api/integrity/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scope_id: report.scope_id }),
      });
      if (vRes.ok) setReport(await vRes.json());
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
          Cryptographic Audit Trail
        </p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
          Tamper-Evident Audit Integrity
        </h1>
        <p className="mt-1 text-sm text-[#526075]">
          Verify SHA-256 hash chains and signed HMAC checkpoints for any Audit ID or Investigation ID.
        </p>
      </div>

      <form
        onSubmit={handleVerify}
        className="flex flex-wrap items-center gap-3 rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card"
      >
        <div className="relative flex-1 min-w-[240px]">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
          <input
            type="text"
            value={scopeId}
            onChange={(e) => setScopeId(e.target.value)}
            placeholder="Enter Audit ID (AUD-...) or Investigation ID (INV-...)"
            className="w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] py-2 pl-9 pr-3 font-mono text-sm"
          />
        </div>
        <button
          type="submit"
          disabled={!scopeId.trim() || loading}
          className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
        >
          <ShieldCheck className="h-4 w-4" />
          {loading ? 'Verifying...' : 'Verify Hash Chain'}
        </button>
      </form>

      {err && (
        <div className="rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-4 text-sm text-[#A84832]">
          {err}
        </div>
      )}

      {report && (
        <div className="space-y-6">
          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                {report.verified ? (
                  <CheckCircle2 className="h-6 w-6 text-[#3A8E6B]" />
                ) : (
                  <AlertTriangle className="h-6 w-6 text-[#C8644B]" />
                )}
                <div>
                  <h3 className="text-base font-bold text-[#1B263B]">
                    Integrity Status: {report.status.toUpperCase()}
                  </h3>
                  <p className="text-xs text-[#526075]">{report.note}</p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <StatusBadge
                  label={report.verified ? 'Chain Verified' : 'Integrity Warning'}
                  variant={report.verified ? 'success' : 'danger'}
                  size="md"
                />
                {report.verified && report.events_checked > 0 && (
                  <button
                    onClick={handleCheckpoint}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-1.5 text-xs font-semibold text-[#23354D] hover:bg-[#F0ECE3]"
                  >
                    <Anchor className="h-3.5 w-3.5" />
                    Anchor Signed Checkpoint
                  </button>
                )}
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 text-xs">
              <div className="rounded-lg bg-[#FCFBF8] p-3">
                <p className="font-semibold text-[#526075]">Events Checked</p>
                <p className="mt-1 text-lg font-bold text-[#1B263B] tabular-nums">
                  {report.events_checked}
                </p>
              </div>
              <div className="rounded-lg bg-[#FCFBF8] p-3">
                <p className="font-semibold text-[#526075]">Signed Checkpoint</p>
                <p className="mt-1 font-semibold text-[#1B263B]">
                  {report.checkpoint_anchored ? 'Anchored & Valid' : 'Local Hash Chain Only'}
                </p>
              </div>
              <div className="rounded-lg bg-[#FCFBF8] p-3">
                <p className="font-semibold text-[#526075]">Head Hash (SHA-256)</p>
                <p className="mt-1 truncate font-mono text-[11px] text-[#1B263B]">
                  {report.actual_hash || 'N/A'}
                </p>
              </div>
            </div>
          </div>

          {report.events && report.events.length > 0 && (
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
              <h3 className="text-base font-semibold text-[#1B263B]">Hash Chain Sequence</h3>
              <div className="space-y-2">
                {report.events.map((ev) => (
                  <div
                    key={ev.id}
                    className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3.5 text-xs space-y-1"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono font-bold text-[#4A6FA5]">
                        #{ev.sequence_number} &bull; {ev.event_type}
                      </span>
                      <span className="text-[#64748B]">
                        {ev.actor} &bull; {new Date(ev.timestamp).toLocaleString()}
                      </span>
                    </div>
                    <p className="text-[#1B263B]">{ev.message}</p>
                    <p className="truncate font-mono text-[10px] text-[#64748B]">
                      prev: {ev.previous_hash} &rarr; curr: {ev.current_hash}
                    </p>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </motion.div>
  );
};
