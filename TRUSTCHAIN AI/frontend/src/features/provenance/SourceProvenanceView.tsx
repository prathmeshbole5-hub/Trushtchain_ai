import React, { useEffect, useState } from 'react';
import { BookOpen, ExternalLink, Info, RefreshCw, ShieldAlert } from 'lucide-react';
import { api } from '../../services/api';
import { ProvenanceBundle } from '../../types/audit';
import { StatusBadge } from '../../components/StatusBadge';

interface SourceProvenanceViewProps {
  auditId: string;
  onOpenPage: (page: number) => void;
}

export const SourceProvenanceView: React.FC<SourceProvenanceViewProps> = ({
  auditId,
  onOpenPage,
}) => {
  const [bundle, setBundle] = useState<ProvenanceBundle | null>(null);
  const [loading, setLoading] = useState(true);
  const [verifying, setVerifying] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleVerifySources = async () => {
    setVerifying(true);
    try {
      const updatedSources = await api.verifySources(auditId);
      setBundle((prev) => (prev ? { ...prev, sources: updatedSources } : prev));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'External source verification failed');
    } finally {
      setVerifying(false);
    }
  };

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getProvenance(auditId)
      .then((res) => {
        if (active) {
          setBundle(res);
          setError(null);
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Failed to load provenance');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [auditId]);

  if (loading) {
    return <div className="h-64 animate-pulse rounded-xl border border-[#E7E2D8] bg-white" />;
  }

  if (error || !bundle) {
    return (
      <div className="rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-5 text-sm text-[#A84832]">
        {error || 'Provenance data unavailable.'}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Limitation Notice */}
      <div className="flex items-start gap-3 rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] p-4 text-xs text-[#355A8A]">
        <Info className="mt-0.5 h-4 w-4 shrink-0" />
        <p>{bundle.verification_limitation_note}</p>
      </div>

      {/* Source Explorer */}
      <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <BookOpen className="h-4 w-4 text-[#2E8B8B]" />
              <h3 className="text-base font-semibold text-[#1B263B]">Source Explorer</h3>
            </div>
            <p className="mt-0.5 text-xs text-[#526075]">
              Document origins, referenced external sources, and independent verification statuses
            </p>
          </div>
          <button
            onClick={handleVerifySources}
            disabled={verifying}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#23354D] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${verifying ? 'animate-spin' : ''}`} />
            {verifying ? 'Verifying Sources...' : 'Verify Sources'}
          </button>
        </div>

        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="bg-[#FCFBF8] text-xs font-semibold uppercase tracking-wider text-[#526075]">
              <tr>
                <th className="px-4 py-2.5">Code</th>
                <th className="px-4 py-2.5">Source Name</th>
                <th className="px-4 py-2.5">Category</th>
                <th className="px-4 py-2.5">Verification Status</th>
                <th className="px-4 py-2.5">Pages</th>
                <th className="px-4 py-2.5">Related Claims</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#F0ECE3]">
              {bundle.sources.map((src) => (
                <tr key={src.id} className="hover:bg-[#FCFBF8]">
                  <td className="px-4 py-3 font-mono text-xs font-semibold text-[#2E8B8B]">
                    {src.source_code}
                  </td>
                  <td className="px-4 py-3">
                    <p className="font-medium text-[#1B263B]">{src.name}</p>
                    {src.verification_note && (
                      <p className="mt-0.5 text-[11px] text-[#64748B]">{src.verification_note}</p>
                    )}
                  </td>
                  <td className="px-4 py-3">
                    <StatusBadge label={src.category} variant="info" />
                  </td>
                  <td className="px-4 py-3">
                    <StatusBadge
                      label={src.verification_status}
                      variant={src.verification_status === 'Verified' ? 'success' : 'warning'}
                    />
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex flex-wrap gap-1">
                      {src.page_references.slice(0, 6).map((p) => (
                        <button
                          key={p}
                          onClick={() => onOpenPage(p)}
                          className="rounded bg-[#EAF1F8] px-2 py-0.5 text-xs font-semibold text-[#355A8A] hover:bg-[#DCE8F5]"
                        >
                          p.{p}
                        </button>
                      ))}
                    </div>
                  </td>
                  <td className="px-4 py-3 font-mono text-xs text-[#526075]">
                    {src.related_claims.slice(0, 4).join(', ') || '—'}
                    {src.related_claims.length > 4 && ` +${src.related_claims.length - 4}`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Claim Traceability */}
      <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
        <div className="flex items-center gap-2">
          <ShieldAlert className="h-4 w-4 text-[#4A6FA5]" />
          <h3 className="text-base font-semibold text-[#1B263B]">
            Claim-to-Page Provenance ({bundle.claim_provenance.length})
          </h3>
        </div>
        <div className="mt-4 space-y-2.5">
          {bundle.claim_provenance.map((cp) => (
            <div
              key={cp.id}
              className="flex flex-col justify-between gap-3 rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3.5 sm:flex-row sm:items-center"
            >
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-xs font-bold text-[#4A6FA5]">
                    {cp.entity_code}
                  </span>
                  <span className="text-[11px] text-[#64748B]">
                    Method: {cp.extraction_method} &bull; Doc: {cp.document_id}
                  </span>
                </div>
                {cp.original_context && (
                  <p className="mt-1 line-clamp-2 text-xs text-[#526075]">"{cp.original_context}"</p>
                )}
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <StatusBadge label={cp.verification_status} variant="warning" />
                {cp.page_number && (
                  <button
                    onClick={() => onOpenPage(cp.page_number!)}
                    className="inline-flex items-center gap-1 rounded-lg border border-[#E0D9CC] bg-white px-2.5 py-1 text-xs font-semibold text-[#23354D] hover:bg-[#F0ECE3]"
                  >
                    Page {cp.page_number}
                    <ExternalLink className="h-3 w-3" />
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
