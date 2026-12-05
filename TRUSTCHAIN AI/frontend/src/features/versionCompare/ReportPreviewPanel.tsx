import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Download,
  Eye,
  EyeOff,
  FileText,
  Loader2,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react';
import { StatusBadge } from '../../components/StatusBadge';
import { reportVersionApi } from '../../services/reportVersionApi';
import { GeneratedReportDetail } from '../../types/reportVersions';

interface ReportPreviewPanelProps {
  report: GeneratedReportDetail;
  downloadingKey: string | null;
  regenerating: boolean;
  onDownload: (reportId: string, format: 'pdf' | 'docx') => void;
  onRegenerate: (report: GeneratedReportDetail) => void;
  onClose: () => void;
}

const ORIGIN_BADGE_MAP: Record<string, string> = {
  'AI-generated observation': 'bg-[#FBF3E2] text-[#9A6A16] border border-[#F0DCB1]',
  'Evidence-supported finding': 'bg-[#EAF1F8] text-[#355A8A] border border-[#C9DAEE]',
  'Human-reviewed finding': 'bg-[#E6F4F4] text-[#1D6B6B] border border-[#B8DFDF]',
  'Human-approved conclusion': 'bg-[#E7F4EE] text-[#286B4F] border border-[#C6E5D6]',
};

function formatDate(iso?: string | null): string {
  if (!iso) return 'Not available in source data.';
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export const ReportPreviewPanel: React.FC<ReportPreviewPanelProps> = ({
  report,
  downloadingKey,
  regenerating,
  onDownload,
  onRegenerate,
  onClose,
}) => {
  const payload = report.report_payload_json || {};
  const sections = payload.sections || {};
  const isImpactReport = report.report_type === 'version_impact_report';

  const [pdfPreviewOpen, setPdfPreviewOpen] = useState(false);
  const [pdfLoading, setPdfLoading] = useState(false);
  const [pdfBlobUrl, setPdfBlobUrl] = useState<string | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);

  useEffect(() => {
    setPdfPreviewOpen(false);
    setPdfError(null);
    setPdfBlobUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
  }, [report.id]);

  useEffect(() => {
    return () => {
      if (pdfBlobUrl) URL.revokeObjectURL(pdfBlobUrl);
    };
  }, [pdfBlobUrl]);

  const handleTogglePdfPreview = async () => {
    if (pdfPreviewOpen) {
      setPdfPreviewOpen(false);
      return;
    }
    setPdfPreviewOpen(true);
    if (pdfBlobUrl) return;
    setPdfLoading(true);
    setPdfError(null);
    try {
      const { blob } = await reportVersionApi.fetchArtifactBlob(report.id, 'pdf');
      const url = URL.createObjectURL(blob);
      setPdfBlobUrl(url);
    } catch (err) {
      setPdfError(err instanceof Error ? err.message : 'Unable to load PDF preview.');
    } finally {
      setPdfLoading(false);
    }
  };

  const navSections = useMemo(() => {
    if (isImpactReport) {
      return [
        { id: 'sec-overview', label: '1. Overview' },
        { id: 'sec-exec', label: '2. Executive Summary' },
        { id: 'sec-changes', label: '3. Change Analysis' },
        { id: 'sec-financial', label: '4. Financial Impact' },
        { id: 'sec-compliance', label: '5. Compliance & Risk' },
        { id: 'sec-actions', label: '6. Action Items' },
        { id: 'sec-conclusion', label: '7. Conclusion' },
      ];
    }
    return [
      { id: 'sec-cover', label: '1. Cover' },
      { id: 'sec-exec', label: '2. Executive Summary' },
      { id: 'sec-doc', label: '3. Updated Document' },
      { id: 'sec-diff', label: '4. Comparison' },
      { id: 'sec-findings', label: '5. Audit Findings' },
      { id: 'sec-financial', label: '6. Financial' },
      { id: 'sec-compliance', label: '7. Compliance' },
      { id: 'sec-evidence', label: '8. Evidence' },
      { id: 'sec-review', label: '9. Review & Approval' },
      { id: 'sec-conclusion', label: '10. Conclusion' },
    ];
  }, [isImpactReport]);

  const scrollToSection = (id: string) => {
    const el = document.getElementById(id);
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  const ov = sections.report_overview || {};
  const cov = sections.cover_page || {};
  const ex = sections.executive_summary || {};
  const conc = sections.conclusion || {};
  const fc = sections.final_conclusion || {};

  return (
    <section
      aria-label="Report preview"
      className="rounded-2xl border border-[#D8D1C2] bg-white shadow-sm overflow-hidden"
    >
      {/* Top Preview Header */}
      <div className="border-b border-[#E7E2D8] bg-[#FCFBF8] px-5 py-4 space-y-4">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-md bg-[#23354D] px-2 py-0.5 text-[11px] font-bold text-white">
                TrustChain AI
              </span>
              <span className="rounded-md bg-[#E6F4F4] px-2 py-0.5 text-[11px] font-bold text-[#1D6B6B]">
                {report.report_version_label}
              </span>
              <span className="text-xs font-mono text-[#64748B]">{report.id}</span>
              <StatusBadge label={report.reviewer_approval_status} size="sm" />
            </div>
            <h2 className="mt-2 text-xl font-bold text-[#1B263B]">{report.report_title}</h2>
            <div className="mt-1 flex flex-wrap gap-x-5 gap-y-1 text-xs text-[#526075]">
              <span>Generated: {formatDate(report.created_at)}</span>
              <span>
                Investigation:{' '}
                <strong className="text-[#1B263B]">
                  {report.investigation_id || ov.investigation_id || cov.investigation_id || 'Standalone Comparison'}
                </strong>
              </span>
              <span>
                Documents: <strong className="text-[#1B263B]">{report.baseline_filename}</strong> &rarr;{' '}
                <strong className="text-[#1B263B]">{report.updated_filename}</strong>
              </span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => onDownload(report.id, 'pdf')}
              disabled={downloadingKey === `${report.id}:pdf`}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#23354D] px-3.5 py-2 text-xs font-semibold text-white transition-colors hover:bg-[#19273A] disabled:opacity-60"
            >
              {downloadingKey === `${report.id}:pdf` ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              Download PDF
            </button>

            {report.has_docx && (
              <button
                type="button"
                onClick={() => onDownload(report.id, 'docx')}
                disabled={downloadingKey === `${report.id}:docx`}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#D6D0C4] bg-white px-3.5 py-2 text-xs font-semibold text-[#1B263B] transition-colors hover:bg-[#F7F5EF] disabled:opacity-60"
              >
                {downloadingKey === `${report.id}:docx` ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <FileText className="h-3.5 w-3.5 text-[#2E8B8B]" aria-hidden="true" />
                )}
                Download DOCX
              </button>
            )}

            <button
              type="button"
              onClick={handleTogglePdfPreview}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#D6D0C4] bg-white px-3 py-2 text-xs font-medium text-[#1B263B] hover:bg-[#F7F5EF]"
            >
              {pdfPreviewOpen ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
              {pdfPreviewOpen ? 'Hide PDF Preview' : 'Preview PDF'}
            </button>

            <button
              type="button"
              onClick={() => onRegenerate(report)}
              disabled={regenerating}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#2E8B8B] bg-[#E6F4F4] px-3 py-2 text-xs font-semibold text-[#1D6B6B] hover:bg-[#D5ECEC] disabled:opacity-60"
            >
              {regenerating ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              Regenerate Report
            </button>

            <button
              type="button"
              onClick={onClose}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#D6D0C4] bg-white px-3 py-2 text-xs font-medium text-[#526075] hover:bg-[#F7F5EF] hover:text-[#1B263B]"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Return to Version Comparison
            </button>
          </div>
        </div>

        {/* Section Navigation Strip */}
        <nav aria-label="Report sections" className="flex flex-wrap gap-1.5 pt-1">
          {navSections.map((s) => (
            <button
              key={s.id}
              type="button"
              onClick={() => scrollToSection(s.id)}
              className="rounded-md border border-[#E7E2D8] bg-white px-2.5 py-1 text-[11px] font-medium text-[#526075] transition-colors hover:border-[#2E8B8B] hover:text-[#1B263B]"
            >
              {s.label}
            </button>
          ))}
        </nav>
      </div>

      {/* Optional Embedded PDF Document Viewer */}
      {pdfPreviewOpen && (
        <div className="border-b border-[#E7E2D8] bg-[#FAF8F4] p-4">
          {pdfLoading ? (
            <div className="flex h-72 items-center justify-center text-xs text-[#526075]">
              <Loader2 className="mr-2 h-4 w-4 animate-spin text-[#2E8B8B]" />
              Rendering authenticated PDF preview...
            </div>
          ) : pdfError ? (
            <div className="rounded-lg border border-[#F3CBC1] bg-[#FCECE8] p-3 text-xs text-[#A84832]">
              {pdfError}
            </div>
          ) : pdfBlobUrl ? (
            <iframe
              title={`${report.report_title} PDF Preview`}
              src={pdfBlobUrl}
              className="h-[520px] w-full rounded-lg border border-[#D6D0C4] bg-white"
            />
          ) : null}
        </div>
      )}

      {/* Governance / Non-Fabrication Notice */}
      {payload.governance_notice && (
        <div className="mx-5 mt-5 flex items-start gap-2 rounded-xl border border-[#F0DCB1] bg-[#FFFBF2] px-4 py-2.5 text-xs text-[#7D4A10]">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{payload.governance_notice}</span>
        </div>
      )}

      {/* Report Body */}
      <div className="space-y-6 p-5">
        {isImpactReport ? (
          <>
            {/* 1. Overview */}
            <div id="sec-overview" className="rounded-xl border border-[#E7E2D8] bg-[#FCFBF8] p-4">
              <h3 className="text-sm font-bold text-[#1B263B]">1. Report Overview</h3>
              <dl className="mt-3 grid grid-cols-1 gap-3 text-xs sm:grid-cols-2 lg:grid-cols-3">
                <div>
                  <dt className="text-[#64748B]">Investigation Reference</dt>
                  <dd className="mt-0.5 font-semibold text-[#1B263B]">
                    {ov.investigation_id || 'Not available in source data.'}
                  </dd>
                </div>
                <div>
                  <dt className="text-[#64748B]">Baseline Document</dt>
                  <dd className="mt-0.5 font-semibold text-[#1B263B]">{ov.baseline_document_name}</dd>
                </div>
                <div>
                  <dt className="text-[#64748B]">Updated Document</dt>
                  <dd className="mt-0.5 font-semibold text-[#1B263B]">{ov.updated_document_name}</dd>
                </div>
                <div>
                  <dt className="text-[#64748B]">Comparison Date</dt>
                  <dd className="mt-0.5 text-[#1B263B]">{formatDate(ov.comparison_date)}</dd>
                </div>
                <div>
                  <dt className="text-[#64748B]">Generation Timestamp</dt>
                  <dd className="mt-0.5 text-[#1B263B]">{formatDate(ov.generation_timestamp)}</dd>
                </div>
                <div>
                  <dt className="text-[#64748B]">Review Status</dt>
                  <dd className="mt-0.5">
                    <StatusBadge label={report.reviewer_approval_status} size="sm" />
                  </dd>
                </div>
              </dl>
            </div>

            {/* 2. Executive Summary */}
            <div id="sec-exec" className="rounded-xl border border-[#E7E2D8] p-4 space-y-3">
              <h3 className="text-sm font-bold text-[#1B263B]">2. Executive Summary</h3>
              <p className="text-xs leading-relaxed text-[#334155]">{ex.narrative}</p>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6 text-xs">
                <div className="rounded-lg bg-[#FAF8F4] p-2.5 border border-[#E7E2D8]">
                  <span className="text-[#64748B]">Total Text Changes</span>
                  <p className="mt-1 text-lg font-bold text-[#1B263B] tabular-nums">{ex.total_changes_detected ?? 0}</p>
                </div>
                <div className="rounded-lg bg-[#E7F4EE] p-2.5 border border-[#C6E5D6]">
                  <span className="text-[#286B4F]">Added Claims</span>
                  <p className="mt-1 text-lg font-bold text-[#1B263B] tabular-nums">{ex.added_claims_count ?? 0}</p>
                </div>
                <div className="rounded-lg bg-[#FCECE8] p-2.5 border border-[#F3CBC1]">
                  <span className="text-[#A84832]">Removed Claims</span>
                  <p className="mt-1 text-lg font-bold text-[#1B263B] tabular-nums">{ex.removed_claims_count ?? 0}</p>
                </div>
                <div className="rounded-lg bg-[#EAF1F8] p-2.5 border border-[#C9DAEE]">
                  <span className="text-[#355A8A]">Modified Claims</span>
                  <p className="mt-1 text-lg font-bold text-[#1B263B] tabular-nums">{ex.modified_claims_count ?? 0}</p>
                </div>
                <div className="rounded-lg bg-[#FBF3E2] p-2.5 border border-[#F0DCB1]">
                  <span className="text-[#9A6A16]">Financial Changes</span>
                  <p className="mt-1 text-lg font-bold text-[#1B263B] tabular-nums">{ex.important_financial_changes_count ?? 0}</p>
                </div>
                <div className="rounded-lg bg-[#FAF8F4] p-2.5 border border-[#E7E2D8]">
                  <span className="text-[#526075]">Human Review Items</span>
                  <p className="mt-1 text-lg font-bold text-[#1B263B] tabular-nums">{ex.changes_requiring_human_review ?? 0}</p>
                </div>
              </div>
            </div>

            {/* 3. Detailed Change Analysis */}
            <div id="sec-changes" className="rounded-xl border border-[#E7E2D8] p-4 space-y-3">
              <h3 className="text-sm font-bold text-[#1B263B]">3. Detailed Change Analysis</h3>
              {(sections.detailed_change_analysis || []).length === 0 ? (
                <p className="text-xs text-[#64748B]">Not available in source data.</p>
              ) : (
                <div className="space-y-2.5">
                  {sections.detailed_change_analysis.map((chg: any) => (
                    <div key={chg.change_id} className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3 text-xs space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono font-bold text-[#1B263B]">{chg.change_id}</span>
                          <StatusBadge label={chg.change_classification} size="sm" />
                          <span className={`rounded px-2 py-0.5 text-[10px] font-semibold ${ORIGIN_BADGE_MAP[chg.origin_tag] || 'bg-[#F4F1EA] text-[#526075]'}`}>
                            {chg.origin_tag}
                          </span>
                        </div>
                        <StatusBadge label={chg.review_status} size="sm" />
                      </div>
                      <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                        <div className="rounded bg-[#FCECE8]/60 p-2 text-[#A84832]">
                          <span className="font-semibold">Previous (p.{chg.page_before ?? '—'}): </span>
                          {chg.previous_text}
                        </div>
                        <div className="rounded bg-[#E7F4EE]/60 p-2 text-[#286B4F]">
                          <span className="font-semibold">Updated (p.{chg.page_after ?? '—'}): </span>
                          {chg.updated_text}
                        </div>
                      </div>
                      {(chg.associated_evidence_references || []).length > 0 && (
                        <p className="text-[11px] text-[#526075]">
                          Evidence Refs:{' '}
                          {chg.associated_evidence_references
                            .map((ev: any) => `${ev.evidence_code} (${ev.source_document}, p.${ev.page_number ?? '?'})`)
                            .join('; ')}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 4. Financial Impact */}
            <div id="sec-financial" className="rounded-xl border border-[#E7E2D8] p-4 space-y-3">
              <h3 className="text-sm font-bold text-[#1B263B]">4. Financial Impact</h3>
              <p className="text-xs text-[#334155]">{sections.financial_impact?.summary_note}</p>
              <div className="overflow-x-auto rounded-lg border border-[#E7E2D8]">
                <table className="w-full text-left text-xs">
                  <thead className="bg-[#FAF8F4] text-[#526075]">
                    <tr>
                      <th className="px-3 py-2 border-b border-[#E7E2D8]">Financial Dimension</th>
                      <th className="px-3 py-2 border-b border-[#E7E2D8]">Items</th>
                      <th className="px-3 py-2 border-b border-[#E7E2D8]">Observed Values</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#F0ECE3]">
                    {[
                      ['Quantity Changes', sections.financial_impact?.quantity_changes || []],
                      ['Unit Price Changes', sections.financial_impact?.unit_price_changes || []],
                      ['Total Value Changes', sections.financial_impact?.total_value_changes || []],
                      ['Currency Differences', sections.financial_impact?.currency_differences || []],
                      ['Arithmetic Inconsistencies', sections.financial_impact?.arithmetic_inconsistencies || []],
                      ['Potential Financial Exposure', sections.financial_impact?.potential_financial_exposure || []],
                    ].map(([label, list]: any) => (
                      <tr key={label}>
                        <td className="px-3 py-2 font-medium text-[#1B263B]">{label}</td>
                        <td className="px-3 py-2 tabular-nums font-semibold text-[#1B263B]">{list.length}</td>
                        <td className="px-3 py-2 text-[#526075]">
                          {list.length === 0
                            ? 'Not available in source data.'
                            : list
                                .slice(0, 3)
                                .map((x: any) =>
                                  x.before !== undefined
                                    ? `${x.before} -> ${x.after}`
                                    : x.financial_item || x.item || x.note || JSON.stringify(x)
                                )
                                .join(' | ')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* 5. Compliance and Risk Impact */}
            <div id="sec-compliance" className="rounded-xl border border-[#E7E2D8] p-4 space-y-3">
              <h3 className="text-sm font-bold text-[#1B263B]">5. Compliance and Risk Impact</h3>
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2 text-xs">
                <div className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3">
                  <p className="font-semibold text-[#1B263B]">Missing Approvals ({sections.compliance_and_risk_impact?.missing_approvals?.length || 0})</p>
                  <p className="mt-1 text-[#526075]">
                    {(sections.compliance_and_risk_impact?.missing_approvals || []).map((x: any) => x.topic).join('; ') ||
                      'None flagged in source data.'}
                  </p>
                </div>
                <div className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3">
                  <p className="font-semibold text-[#1B263B]">
                    Contractual Obligations ({sections.compliance_and_risk_impact?.changed_contractual_obligations?.length || 0})
                  </p>
                  <p className="mt-1 text-[#526075]">
                    {(sections.compliance_and_risk_impact?.changed_contractual_obligations || [])
                      .slice(0, 3)
                      .map((x: any) => x.description)
                      .join('; ') || 'Not available in source data.'}
                  </p>
                </div>
                <div className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3">
                  <p className="font-semibold text-[#1B263B]">Evidence Gaps ({sections.compliance_and_risk_impact?.evidence_gaps?.length || 0})</p>
                  <p className="mt-1 text-[#526075]">
                    {(sections.compliance_and_risk_impact?.evidence_gaps || []).map((x: any) => x.topic).join('; ') ||
                      'None flagged in source data.'}
                  </p>
                </div>
                <div className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3">
                  <p className="font-semibold text-[#1B263B]">
                    Claims Requiring Re-verification ({sections.compliance_and_risk_impact?.claims_requiring_reverification?.length || 0})
                  </p>
                  <p className="mt-1 text-[#526075]">
                    {(sections.compliance_and_risk_impact?.claims_requiring_reverification || [])
                      .slice(0, 3)
                      .map((x: any) => x.subject)
                      .join('; ') || 'None.'}
                  </p>
                </div>
              </div>
            </div>

            {/* 6. Auditor Action Items */}
            <div id="sec-actions" className="rounded-xl border border-[#E7E2D8] p-4 space-y-3">
              <h3 className="text-sm font-bold text-[#1B263B]">6. Auditor Action Items</h3>
              {(sections.auditor_action_items || []).length === 0 ? (
                <p className="text-xs text-[#64748B]">No open verification action items.</p>
              ) : (
                <div className="space-y-2">
                  {sections.auditor_action_items.map((item: any) => (
                    <div key={item.action_id} className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-[#1B263B]">
                          {item.action_id}: {item.what_to_verify}
                        </span>
                        <StatusBadge label={item.review_status} size="sm" />
                      </div>
                      <p className="mt-1 text-[#526075]">{item.why_required}</p>
                      <p className="mt-1 text-[11px] text-[#2E8B8B]">
                        Suggested Action: {item.suggested_reviewer_action}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 7. Conclusion */}
            <div id="sec-conclusion" className="rounded-xl border border-[#C9DAEE] bg-[#F7FAFC] p-4 space-y-2 text-xs">
              <h3 className="text-sm font-bold text-[#1B263B]">7. Conclusion</h3>
              <p className="text-[#1B263B]">
                <strong>Overall Assessment:</strong> {conc.overall_change_assessment}
              </p>
              <p className="text-[#526075]">
                <strong>Human Approval Status:</strong> {conc.human_approval_status}
              </p>
            </div>
          </>
        ) : (
          /* Consolidated 10-Section Updated Audit Report */
          <>
            {/* 1. Cover */}
            <div id="sec-cover" className="rounded-xl border border-[#E7E2D8] bg-[#FCFBF8] p-5 space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold uppercase tracking-wider text-[#2E8B8B]">
                  {cov.branding || 'TrustChain AI'} · 1. Cover Page
                </span>
                <span className="rounded bg-[#23354D] px-2.5 py-0.5 text-xs font-bold text-white">
                  {cov.report_version || report.report_version_label}
                </span>
              </div>
              <h3 className="text-lg font-bold text-[#1B263B]">{cov.investigation_title}</h3>
              <dl className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2 lg:grid-cols-3">
                <div>
                  <dt className="text-[#64748B]">Investigation ID</dt>
                  <dd className="font-semibold text-[#1B263B]">{cov.investigation_id}</dd>
                </div>
                <div>
                  <dt className="text-[#64748B]">Baseline Document</dt>
                  <dd className="font-semibold text-[#1B263B]">{cov.baseline_document}</dd>
                </div>
                <div>
                  <dt className="text-[#64748B]">Updated Document</dt>
                  <dd className="font-semibold text-[#1B263B]">{cov.updated_document}</dd>
                </div>
                <div>
                  <dt className="text-[#64748B]">Generation Date</dt>
                  <dd className="text-[#1B263B]">{formatDate(cov.generation_date)}</dd>
                </div>
              </dl>
            </div>

            {/* 2. Executive Summary */}
            <div id="sec-exec" className="rounded-xl border border-[#E7E2D8] p-4 space-y-3 text-xs">
              <h3 className="text-sm font-bold text-[#1B263B]">2. Executive Summary</h3>
              <p className="text-[#334155] leading-relaxed">{ex.investigation_overview}</p>
              <p className="text-[#1B263B]">
                <strong>Version Changes:</strong> {ex.important_version_changes}
              </p>
              <p className="text-[#A84832]">
                <strong>Outstanding Risks:</strong> {ex.outstanding_risks}
              </p>
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                <div className="rounded-lg border border-[#F0DCB1] bg-[#FFFBF2] p-2.5">
                  <span className="text-[11px] text-[#9A6A16]">AI-Generated Observations</span>
                  <p className="mt-1 text-lg font-bold text-[#1B263B] tabular-nums">
                    {ex.provenance_classification_summary?.ai_generated_observations ?? 0}
                  </p>
                </div>
                <div className="rounded-lg border border-[#C9DAEE] bg-[#EAF1F8] p-2.5">
                  <span className="text-[11px] text-[#355A8A]">Evidence-Supported Findings</span>
                  <p className="mt-1 text-lg font-bold text-[#1B263B] tabular-nums">
                    {ex.provenance_classification_summary?.evidence_supported_findings ?? 0}
                  </p>
                </div>
                <div className="rounded-lg border border-[#B8DFDF] bg-[#E6F4F4] p-2.5">
                  <span className="text-[11px] text-[#1D6B6B]">Human-Reviewed Findings</span>
                  <p className="mt-1 text-lg font-bold text-[#1B263B] tabular-nums">
                    {ex.provenance_classification_summary?.human_reviewed_findings ?? 0}
                  </p>
                </div>
                <div className="rounded-lg border border-[#C6E5D6] bg-[#E7F4EE] p-2.5">
                  <span className="text-[11px] text-[#286B4F]">Human-Approved Conclusions</span>
                  <p className="mt-1 text-lg font-bold text-[#1B263B] tabular-nums">
                    {ex.provenance_classification_summary?.human_approved_conclusions ?? 0}
                  </p>
                </div>
              </div>
            </div>

            {/* 3. Updated Document Analysis */}
            <div id="sec-doc" className="rounded-xl border border-[#E7E2D8] p-4 space-y-2 text-xs">
              <h3 className="text-sm font-bold text-[#1B263B]">3. Updated Document Analysis</h3>
              <p className="text-[#334155]">
                Document <strong>{sections.updated_document_analysis?.filename}</strong> ({sections.updated_document_analysis?.audit_id}) —{' '}
                Status: <strong>{sections.updated_document_analysis?.assessment}</strong> · Claims extracted:{' '}
                <strong>{sections.updated_document_analysis?.total_claims_extracted ?? 0}</strong> (
                {sections.updated_document_analysis?.newly_introduced_claims?.length || 0} added,{' '}
                {sections.updated_document_analysis?.modified_claims?.length || 0} modified,{' '}
                {sections.updated_document_analysis?.removed_claims?.length || 0} removed).
              </p>
            </div>

            {/* 4. Version Comparison Summary */}
            <div id="sec-diff" className="rounded-xl border border-[#E7E2D8] p-4 space-y-2 text-xs">
              <h3 className="text-sm font-bold text-[#1B263B]">4. Version Comparison Summary</h3>
              <p className="text-[#334155]">
                Comparison {sections.version_comparison_summary?.comparison_id}:{' '}
                <strong>{sections.version_comparison_summary?.added_count ?? 0}</strong> added,{' '}
                <strong>{sections.version_comparison_summary?.removed_count ?? 0}</strong> removed,{' '}
                <strong>{sections.version_comparison_summary?.modified_count ?? 0}</strong> modified block(s).
              </p>
            </div>

            {/* 5. Audit Findings */}
            <div id="sec-findings" className="rounded-xl border border-[#E7E2D8] p-4 space-y-3 text-xs">
              <h3 className="text-sm font-bold text-[#1B263B]">5. Audit Findings</h3>
              {[
                ['Findings Affected by Changes', sections.audit_findings?.findings_affected_by_changes || []],
                ['Newly Identified Findings', sections.audit_findings?.newly_identified_findings || []],
                ['Applicable Existing Findings', sections.audit_findings?.applicable_existing_findings || []],
                ['Awaiting Re-verification', sections.audit_findings?.findings_awaiting_reverification || []],
              ].map(([heading, list]: any) => (
                <div key={heading} className="space-y-1.5">
                  <p className="font-semibold text-[#526075]">{heading} ({list.length})</p>
                  {list.length === 0 ? (
                    <p className="text-[#64748B] italic">None in this category.</p>
                  ) : (
                    list.map((f: any, idx: number) => (
                      <div key={`${f.id || idx}`} className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-2.5">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-semibold text-[#1B263B]">
                            {f.code} — {f.title}
                          </span>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className={`rounded px-2 py-0.5 text-[10px] font-semibold ${ORIGIN_BADGE_MAP[f.origin_classification] || 'bg-[#F4F1EA] text-[#526075]'}`}>
                              {f.origin_classification}
                            </span>
                            <StatusBadge label={f.review_status} size="sm" />
                          </div>
                        </div>
                        <p className="mt-1 text-[#526075]">{f.description}</p>
                      </div>
                    ))
                  )}
                </div>
              ))}
            </div>

            {/* 6. Financial Assessment */}
            <div id="sec-financial" className="rounded-xl border border-[#E7E2D8] p-4 space-y-2 text-xs">
              <h3 className="text-sm font-bold text-[#1B263B]">6. Financial Assessment</h3>
              <div className="overflow-x-auto rounded-lg border border-[#E7E2D8]">
                <table className="w-full text-left text-xs">
                  <tbody className="divide-y divide-[#F0ECE3]">
                    <tr>
                      <td className="w-56 bg-[#FAF8F4] px-3 py-2 font-medium text-[#1B263B]">Monetary Discrepancies</td>
                      <td className="px-3 py-2 text-[#334155]">
                        {(sections.financial_assessment?.monetary_discrepancies || [])
                          .map((x: any) => `${x.before} -> ${x.after} (${x.context})`)
                          .join('; ') || 'Not available in source data.'}
                      </td>
                    </tr>
                    <tr>
                      <td className="bg-[#FAF8F4] px-3 py-2 font-medium text-[#1B263B]">Quantity Discrepancies</td>
                      <td className="px-3 py-2 text-[#334155]">
                        {(sections.financial_assessment?.quantity_discrepancies || [])
                          .map((x: any) => `${x.before} -> ${x.after}`)
                          .join('; ') || 'Not available in source data.'}
                      </td>
                    </tr>
                    <tr>
                      <td className="bg-[#FAF8F4] px-3 py-2 font-medium text-[#1B263B]">Invoice &amp; PO Comparisons</td>
                      <td className="px-3 py-2 text-[#334155]">
                        {(sections.financial_assessment?.invoice_and_po_comparisons || [])
                          .slice(0, 4)
                          .map((x: any) => `${x.claim_code}: ${x.excerpt}`)
                          .join('; ') || 'Not available in source data.'}
                      </td>
                    </tr>
                    <tr>
                      <td className="bg-[#FAF8F4] px-3 py-2 font-medium text-[#1B263B]">Arithmetic Verification</td>
                      <td className="px-3 py-2 text-[#334155]">
                        {(sections.financial_assessment?.arithmetic_verification || [])
                          .map((x: any) => `${x.financial_item}: ${x.note}`)
                          .join('; ') || 'No arithmetic inconsistencies detected in source data.'}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            {/* 7. Compliance Assessment */}
            <div id="sec-compliance" className="rounded-xl border border-[#E7E2D8] p-4 space-y-2 text-xs">
              <h3 className="text-sm font-bold text-[#1B263B]">7. Compliance Assessment</h3>
              <p className="text-[#334155]">
                <strong>Missing Documentation ({sections.compliance_assessment?.missing_documentation?.length || 0}):</strong>{' '}
                {(sections.compliance_assessment?.missing_documentation || [])
                  .map((x: any) => `${x.gap_code} (${x.topic})`)
                  .join('; ') || 'None flagged in source data.'}
              </p>
              <p className="text-[#334155]">
                <strong>Contractual Obligations ({sections.compliance_assessment?.contractual_obligations?.length || 0}):</strong>{' '}
                {(sections.compliance_assessment?.contractual_obligations || [])
                  .slice(0, 3)
                  .map((x: any) => x.description)
                  .join('; ') || 'Not available in source data.'}
              </p>
            </div>

            {/* 8. Evidence & Provenance */}
            <div id="sec-evidence" className="rounded-xl border border-[#E7E2D8] p-4 space-y-2 text-xs">
              <h3 className="text-sm font-bold text-[#1B263B]">8. Evidence and Provenance</h3>
              {(sections.evidence_and_provenance?.evidence_records || []).length === 0 ? (
                <p className="text-[#64748B]">Not available in source data.</p>
              ) : (
                <div className="space-y-1.5">
                  {sections.evidence_and_provenance.evidence_records.slice(0, 10).map((ev: any) => (
                    <div key={ev.evidence_id} className="rounded border border-[#E7E2D8] bg-[#FCFBF8] px-3 py-2">
                      <span className="font-semibold text-[#1B263B]">
                        {ev.evidence_code} · {ev.source_document} (p.{ev.page_number ?? '?'}) · {ev.relationship_type}
                      </span>
                      <p className="mt-0.5 text-[#526075]">{ev.supporting_text}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 9. Auditor Review and Approval */}
            <div id="sec-review" className="rounded-xl border border-[#E7E2D8] p-4 space-y-2 text-xs">
              <h3 className="text-sm font-bold text-[#1B263B]">9. Auditor Review and Approval</h3>
              <div className="flex flex-wrap gap-4">
                <span>
                  Pending Items: <strong>{sections.auditor_review_and_approval?.pending_review_items?.length ?? 0}</strong>
                </span>
                <span>
                  Approved Findings: <strong>{sections.auditor_review_and_approval?.approved_findings?.length ?? 0}</strong>
                </span>
                <span>
                  Rejected Findings: <strong>{sections.auditor_review_and_approval?.rejected_findings?.length ?? 0}</strong>
                </span>
                <span>
                  Final Approval Status:{' '}
                  <StatusBadge label={sections.auditor_review_and_approval?.final_approval_status || 'Pending human review'} size="sm" />
                </span>
              </div>
            </div>

            {/* 10. Final Conclusion */}
            <div id="sec-conclusion" className="rounded-xl border border-[#C9DAEE] bg-[#F7FAFC] p-4 space-y-2 text-xs">
              <h3 className="text-sm font-bold text-[#1B263B]">10. Final Conclusion</h3>
              <div className="flex flex-wrap items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-[#355A8A]" aria-hidden="true" />
                <span>
                  <strong>Overall Audit Status:</strong> {fc.overall_audit_status} ·{' '}
                  <strong>Final Reviewer Decision:</strong> {fc.final_reviewer_decision}
                </span>
              </div>
              <ul className="list-disc pl-5 text-[#334155] space-y-0.5">
                {(fc.required_corrective_actions || []).map((act: string, i: number) => (
                  <li key={i} className="flex items-start gap-1.5">
                    <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#2E8B8B]" aria-hidden="true" />
                    <span>{act}</span>
                  </li>
                ))}
              </ul>
            </div>
          </>
        )}
      </div>
    </section>
  );
};
