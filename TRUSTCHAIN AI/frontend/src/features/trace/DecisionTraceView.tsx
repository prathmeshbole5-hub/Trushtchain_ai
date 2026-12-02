import React, { useEffect, useState } from 'react';
import { Clock, Code2, Download, ShieldCheck } from 'lucide-react';
import { api } from '../../services/api';
import { DecisionTrace } from '../../types/audit';
import { StatusBadge } from '../../components/StatusBadge';

export const DecisionTraceView: React.FC<{ auditId: string }> = ({ auditId }) => {
  const [trace, setTrace] = useState<DecisionTrace | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getDecisionTrace(auditId)
      .then((res) => {
        if (active) {
          setTrace(res);
          setError(null);
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Failed to load decision trace');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [auditId]);

  const handleDownloadTraceJson = () => {
    if (!trace) return;
    const blob = new Blob([JSON.stringify(trace, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${trace.audit_id}_decision_trace.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  if (loading) {
    return <div className="h-64 animate-pulse rounded-xl border border-[#E7E2D8] bg-white" />;
  }

  if (error || !trace) {
    return (
      <div className="rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-5 text-sm text-[#A84832]">
        {error || 'Decision trace unavailable.'}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Reproducibility Metadata */}
      <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 text-[#2E8B8B]" />
            <div>
              <h3 className="text-base font-semibold text-[#1B263B]">
                Reproducible Decision Trace
              </h3>
              <p className="text-xs text-[#526075]">
                Immutable model, document hash, and configuration record for {trace.audit_id}
              </p>
            </div>
          </div>
          <button
            onClick={handleDownloadTraceJson}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-1.5 text-xs font-semibold text-[#23354D] hover:bg-[#F0ECE3]"
          >
            <Download className="h-3.5 w-3.5" />
            Export Trace JSON
          </button>
        </div>

        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {[
            { label: 'Model Provider', value: trace.model_provider || 'heuristic' },
            { label: 'Model / Prompt Ver.', value: `${trace.model_version} / ${trace.prompt_version}` },
            {
              label: 'Duration',
              value:
                trace.processing_duration_seconds !== null
                  ? `${trace.processing_duration_seconds}s`
                  : 'N/A',
            },
            { label: 'Document SHA-256', value: trace.document_hash ? `${trace.document_hash.slice(0, 16)}...` : 'N/A' },
          ].map((m) => (
            <div key={m.label} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
                {m.label}
              </p>
              <p className="mt-1 truncate font-mono text-xs font-semibold text-[#1B263B]">
                {m.value}
              </p>
            </div>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Audit Event Timeline */}
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
          <div className="flex items-center gap-2">
            <Clock className="h-4 w-4 text-[#4A6FA5]" />
            <h3 className="text-base font-semibold text-[#1B263B]">Audit Event Timeline</h3>
          </div>
          <p className="mt-0.5 text-xs text-[#526075]">
            Chronological log of stored pipeline and reviewer events
          </p>
          <div className="mt-4 max-h-[420px] space-y-3 overflow-y-auto pr-1">
            {trace.events.map((ev) => (
              <div
                key={ev.id}
                className="flex items-start gap-3 rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3"
              >
                <div className="mt-1 h-2 w-2 shrink-0 rounded-full bg-[#2E8B8B]" />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <StatusBadge label={ev.event_type} variant="info" />
                    <span className="font-mono text-[11px] text-[#64748B]">
                      {new Date(ev.timestamp).toLocaleString()}
                    </span>
                  </div>
                  <p className="mt-1 text-xs font-medium text-[#1B263B]">{ev.message}</p>
                  <p className="mt-0.5 text-[11px] text-[#64748B]">Actor: {ev.actor}</p>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Structured JSON Record */}
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
          <div className="flex items-center gap-2">
            <Code2 className="h-4 w-4 text-[#23354D]" />
            <h3 className="text-base font-semibold text-[#1B263B]">Structured Trace JSON</h3>
          </div>
          <p className="mt-0.5 text-xs text-[#526075]">
            Machine-readable audit summary snapshot
          </p>
          <pre className="mt-4 max-h-[420px] overflow-auto rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-4 font-mono text-xs leading-relaxed text-[#1B263B]">
            {JSON.stringify(trace.structured_record, null, 2)}
          </pre>
        </div>
      </div>
    </div>
  );
};
