import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { motion } from 'framer-motion';
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  DollarSign,
  Download,
  Eye,
  FileCheck2,
  FileText,
  GitCompare,
  History,
  Loader2,
  Scale,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { api } from '../services/api';
import { investigationApi } from '../services/investigationApi';
import { reportVersionApi } from '../services/reportVersionApi';
import { AuditSummary } from '../types/audit';
import { DocumentComparisonResult, InvestigationItem } from '../types/investigation';
import { GeneratedReportDetail, GeneratedReportSummary } from '../types/reportVersions';
import { StatusBadge } from '../components/StatusBadge';
import { ReportPreviewPanel } from '../features/versionCompare/ReportPreviewPanel';

export const VersionComparePage: React.FC = () => {
  const [audits, setAudits] = useState<AuditSummary[]>([]);
  const [investigations, setInvestigations] = useState<InvestigationItem[]>([]);
  const [sourceId, setSourceId] = useState('');
  const [targetId, setTargetId] = useState('');
  const [selectedInvestigationId, setSelectedInvestigationId] = useState('');

  const [comparing, setComparing] = useState(false);
  const [result, setResult] = useState<DocumentComparisonResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [reportVersions, setReportVersions] = useState<GeneratedReportSummary[]>([]);
  const [loadingVersions, setLoadingVersions] = useState(false);
  const [activeReport, setActiveReport] = useState<GeneratedReportDetail | null>(null);
  const [loadingPreviewId, setLoadingPreviewId] = useState<string | null>(null);
  const [generatingImpact, setGeneratingImpact] = useState(false);
  const [generatingAudit, setGeneratingAudit] = useState(false);
  const [downloadingKey, setDownloadingKey] = useState<string | null>(null);
  const [reportNotice, setReportNotice] = useState<{ type: 'success' | 'error'; text: string } | null>(null);

  const fetchReportVersions = useCallback(async () => {
    setLoadingVersions(true);
    try {
      const list = await reportVersionApi.listVersions();
      setReportVersions(Array.isArray(list) ? list : []);
    } catch {
      // Keep UI functional even if history fails cleanly
    } finally {
      setLoadingVersions(false);
    }
  }, []);

  useEffect(() => {
    Promise.all([
      api.listAudits({ status: 'completed' }).catch(() => [] as AuditSummary[]),
      investigationApi.listInvestigations().catch(() => [] as InvestigationItem[]),
    ]).then(([rawAudits, rawInvs]) => {
      const rows = Array.isArray(rawAudits) ? rawAudits : [];
      const invRows = Array.isArray(rawInvs) ? rawInvs : [];
      setAudits(rows);
      setInvestigations(invRows);
      if (rows.length >= 2) {
        setSourceId(rows[1].id);
        setTargetId(rows[0].id);
      } else if (rows.length === 1) {
        setSourceId(rows[0].id);
        setTargetId(rows[0].id);
      }
    });
    void fetchReportVersions();
  }, [fetchReportVersions]);

  // Auto-resolve matching investigation if selected baseline/target belongs to one
  useEffect(() => {
    if (!sourceId && !targetId) return;
    if (selectedInvestigationId) return;
    const matched = investigations.find((inv) =>
      (inv.documents || []).some((d) => d.audit_id === targetId || d.audit_id === sourceId)
    );
    if (matched) {
      setSelectedInvestigationId(matched.id);
    }
  }, [investigations, sourceId, targetId, selectedInvestigationId]);

  const handleCompare = async () => {
    if (!sourceId || !targetId) return;
    setComparing(true);
    setError(null);
    setReportNotice(null);
    try {
      const res = await investigationApi.compareDocuments(sourceId, targetId);
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Comparison failed');
    } finally {
      setComparing(false);
    }
  };

  const handleGenerateImpactReport = async () => {
    if (!sourceId || !targetId) return;
    setGeneratingImpact(true);
    setReportNotice(null);
    try {
      const generated = await reportVersionApi.generateImpactReport({
        source_audit_id: sourceId,
        target_audit_id: targetId,
        comparison_id: result?.id || null,
        investigation_id: selectedInvestigationId || null,
      });
      setActiveReport(generated);
      setReportNotice({
        type: 'success',
        text: `${generated.report_title} (${generated.id}) generated and saved.`,
      });
      await fetchReportVersions();
    } catch (err) {
      setReportNotice({
        type: 'error',
        text: err instanceof Error ? err.message : 'Unable to generate Version Change Impact Report.',
      });
    } finally {
      setGeneratingImpact(false);
    }
  };

  const handleGenerateUpdatedAuditReport = async () => {
    if (!sourceId || !targetId) return;
    setGeneratingAudit(true);
    setReportNotice(null);
    try {
      const generated = await reportVersionApi.generateUpdatedAuditReport({
        source_audit_id: sourceId,
        target_audit_id: targetId,
        comparison_id: result?.id || null,
        investigation_id: selectedInvestigationId || null,
      });
      setActiveReport(generated);
      setReportNotice({
        type: 'success',
        text: `${generated.report_title} (${generated.id}) generated and saved.`,
      });
      await fetchReportVersions();
    } catch (err) {
      setReportNotice({
        type: 'error',
        text: err instanceof Error ? err.message : 'Unable to generate Updated Audit Report.',
      });
    } finally {
      setGeneratingAudit(false);
    }
  };

  const handleRegenerateReport = async (report: GeneratedReportDetail) => {
    const isImpact = report.report_type === 'version_impact_report';
    if (isImpact) setGeneratingImpact(true);
    else setGeneratingAudit(true);
    setReportNotice(null);
    try {
      const req = {
        source_audit_id: report.baseline_audit_id,
        target_audit_id: report.updated_audit_id,
        comparison_id: report.comparison_id,
        investigation_id: report.investigation_id,
        regenerate_from_report_id: report.id,
      };
      const next = isImpact
        ? await reportVersionApi.generateImpactReport(req)
        : await reportVersionApi.generateUpdatedAuditReport(req);
      setActiveReport(next);
      setReportNotice({
        type: 'success',
        text: `Created new version ${next.report_title} (${next.id}); previous version ${report.report_version_label} retained.`,
      });
      await fetchReportVersions();
    } catch (err) {
      setReportNotice({
        type: 'error',
        text: err instanceof Error ? err.message : 'Unable to regenerate report version.',
      });
    } finally {
      setGeneratingImpact(false);
      setGeneratingAudit(false);
    }
  };

  const handleViewReport = async (reportId: string) => {
    setLoadingPreviewId(reportId);
    setReportNotice(null);
    try {
      const detail = await reportVersionApi.getReport(reportId);
      setActiveReport(detail);
    } catch (err) {
      setReportNotice({
        type: 'error',
        text: err instanceof Error ? err.message : 'Failed to load report preview.',
      });
    } finally {
      setLoadingPreviewId(null);
    }
  };

  const handleDownload = async (reportId: string, format: 'pdf' | 'docx') => {
    const key = `${reportId}:${format}`;
    setDownloadingKey(key);
    setReportNotice(null);
    try {
      const fname = await reportVersionApi.downloadArtifact(reportId, format);
      setReportNotice({
        type: 'success',
        text: `Downloaded ${fname}.`,
      });
    } catch (err) {
      setReportNotice({
        type: 'error',
        text: err instanceof Error ? err.message : `Failed to download ${format.toUpperCase()} report.`,
      });
    } finally {
      setDownloadingKey(null);
    }
  };

  const finImpact = result?.impact_summary?.financial_impact;
  const compImpact = result?.impact_summary?.compliance_impact;
  const reverifyItems = result?.impact_summary?.evidence_reverification_requirements || [];

  const comparisonSummaryText = useMemo(() => {
    if (!result) return '';
    if (result.impact_summary.comparison_summary) return result.impact_summary.comparison_summary;
    const total =
      result.text_diff_summary.added_count +
      result.text_diff_summary.removed_count +
      result.text_diff_summary.modified_count;
    return `Detected ${total} text block change(s) (${result.text_diff_summary.added_count} added, ${result.text_diff_summary.removed_count} removed, ${result.text_diff_summary.modified_count} modified) and ${result.claim_changes.length} claim-level change(s) between ${result.source_filename} and ${result.target_filename}.`;
  }, [result]);

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      <div>
        <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
          Document Version Intelligence &amp; Revision Studio
        </p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
          Document Version Comparison
        </h1>
        <p className="mt-1 text-sm text-[#526075]">
          Compare audited document versions, review financial and compliance impacts, and generate versioned audit
          deliverables.
        </p>
      </div>

      {/* Selector Bar (Preserved & Responsive) */}
      <div className="flex flex-wrap items-end gap-4 rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
        <div className="flex-1 min-w-[220px]">
          <label htmlFor="vc-baseline-select" className="block text-xs font-semibold text-[#526075]">
            Baseline Version (V1)
          </label>
          <select
            id="vc-baseline-select"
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

        <ArrowRight className="mb-2.5 hidden h-5 w-5 text-[#526075] sm:block" aria-hidden="true" />

        <div className="flex-1 min-w-[220px]">
          <label htmlFor="vc-updated-select" className="block text-xs font-semibold text-[#526075]">
            Updated Version (V2)
          </label>
          <select
            id="vc-updated-select"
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
          type="button"
          onClick={handleCompare}
          disabled={!sourceId || !targetId || comparing}
          className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
        >
          {comparing ? <Loader2 className="h-4 w-4 animate-spin" /> : <GitCompare className="h-4 w-4" />}
          {comparing ? 'Comparing...' : 'Compare Versions'}
        </button>
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-4 text-sm text-[#A84832]"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={handleCompare}
            className="rounded-md border border-[#E6B5A8] bg-white px-2.5 py-1 text-xs font-semibold text-[#A84832]"
          >
            Retry
          </button>
        </div>
      )}

      {reportNotice && (
        <div
          role={reportNotice.type === 'error' ? 'alert' : 'status'}
          className={`flex items-center justify-between gap-3 rounded-xl border px-4 py-3 text-xs ${
            reportNotice.type === 'success'
              ? 'border-[#C6E5D6] bg-[#E7F4EE] text-[#286B4F]'
              : 'border-[#F3CBC1] bg-[#FCECE8] text-[#A84832]'
          }`}
        >
          <div className="flex items-center gap-2 font-medium">
            {reportNotice.type === 'success' ? (
              <CheckCircle2 className="h-4 w-4 shrink-0" />
            ) : (
              <AlertCircle className="h-4 w-4 shrink-0" />
            )}
            <span>{reportNotice.text}</span>
          </div>
        </div>
      )}

      {/* Report Preview Interface (Phase 4) */}
      {activeReport && (
        <ReportPreviewPanel
          report={activeReport}
          downloadingKey={downloadingKey}
          regenerating={generatingImpact || generatingAudit}
          onDownload={handleDownload}
          onRegenerate={handleRegenerateReport}
          onClose={() => setActiveReport(null)}
        />
      )}

      {/* Comparison Workspace */}
      {result && (
        <div className="space-y-6">
          {/* Concise Comparison Summary Header */}
          <div className="rounded-xl border border-[#B8DFDF] bg-[#F0F9F9] px-5 py-3.5 text-sm text-[#1B263B]">
            <span className="font-semibold text-[#1D6B6B]">Comparison Summary: </span>
            {comparisonSummaryText}
          </div>

          {/* 4-Card KPI Strip (Preserved) */}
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

          {/* Version Impact Policy (Preserved) */}
          <div className="rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] p-4 text-xs text-[#355A8A]">
            <span className="font-semibold">Version Impact Policy: </span>
            {result.impact_summary.note}
          </div>

          {/* Clear 7-Part Comparison Hierarchy */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            {/* 1. Added Changes */}
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-bold text-[#286B4F]">1. Added Changes</h2>
                <span className="rounded-full bg-[#E7F4EE] px-2 py-0.5 text-[11px] font-semibold text-[#286B4F] tabular-nums">
                  {result.text_diff_summary.added_count} block(s)
                </span>
              </div>
              {result.text_diff_summary.added_blocks.length === 0 ? (
                <p className="text-xs text-[#64748B]">No added text blocks detected.</p>
              ) : (
                <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
                  {result.text_diff_summary.added_blocks.map((b, i) => (
                    <p key={i} className="rounded-lg border border-[#C6E5D6] bg-[#E7F4EE]/70 p-3 text-xs text-[#1B263B]">
                      {b}
                    </p>
                  ))}
                </div>
              )}
            </div>

            {/* 2. Removed Changes */}
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-bold text-[#A84832]">2. Removed Changes</h2>
                <span className="rounded-full bg-[#FCECE8] px-2 py-0.5 text-[11px] font-semibold text-[#A84832] tabular-nums">
                  {result.text_diff_summary.removed_count} block(s)
                </span>
              </div>
              {result.text_diff_summary.removed_blocks.length === 0 ? (
                <p className="text-xs text-[#64748B]">No removed text blocks detected.</p>
              ) : (
                <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
                  {result.text_diff_summary.removed_blocks.map((b, i) => (
                    <p key={i} className="rounded-lg border border-[#F3CBC1] bg-[#FCECE8]/70 p-3 text-xs text-[#1B263B]">
                      {b}
                    </p>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* 3. Modified Changes */}
          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-[#355A8A]">3. Modified Changes (Previous vs Updated)</h2>
              <span className="rounded-full bg-[#EAF1F8] px-2 py-0.5 text-[11px] font-semibold text-[#355A8A] tabular-nums">
                {result.text_diff_summary.modified_count} pair(s)
              </span>
            </div>
            {result.text_diff_summary.modified_blocks.length === 0 ? (
              <p className="text-xs text-[#64748B]">No modified text blocks detected.</p>
            ) : (
              <div className="space-y-3">
                {result.text_diff_summary.modified_blocks.map((m, i) => (
                  <div key={i} className="grid grid-cols-1 gap-3 md:grid-cols-2 rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3">
                    <div className="rounded-lg bg-[#FCECE8]/60 p-3 text-xs text-[#1B263B]">
                      <span className="block font-semibold text-[#A84832] mb-1">Previous Version:</span>
                      {m.before}
                    </div>
                    <div className="rounded-lg bg-[#E7F4EE]/60 p-3 text-xs text-[#1B263B]">
                      <span className="block font-semibold text-[#286B4F] mb-1">Updated Version:</span>
                      {m.after}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 4. Claim Changes & Impact (Preserved) */}
          <div className="overflow-hidden rounded-xl border border-[#E7E2D8] bg-white shadow-card">
            <div className="border-b border-[#E7E2D8] px-5 py-4 flex items-center justify-between">
              <h2 className="text-base font-semibold text-[#1B263B]">4. Claim Changes &amp; Impact</h2>
              <span className="text-xs text-[#64748B] tabular-nums">{result.claim_changes.length} item(s)</span>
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

          {/* 5. Financial Impact & 6. Compliance Impact */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
              <div className="flex items-center gap-2">
                <DollarSign className="h-4 w-4 text-[#9A6A16]" aria-hidden="true" />
                <h2 className="text-sm font-bold text-[#1B263B]">5. Financial Impact</h2>
              </div>
              <div className="space-y-2 text-xs">
                <div>
                  <span className="font-semibold text-[#526075]">Total / Numerical Value Changes:</span>
                  {(finImpact?.total_value_changes || []).length === 0 && (result.numerical_changes || []).length === 0 ? (
                    <p className="mt-1 text-[#64748B]">Not available in source data.</p>
                  ) : (
                    <ul className="mt-1 space-y-1">
                      {(finImpact?.total_value_changes || result.numerical_changes).slice(0, 5).map((item: any, idx: number) => (
                        <li key={idx} className="rounded border border-[#F0DCB1] bg-[#FFFBF2] px-3 py-1.5 text-[#1B263B]">
                          <strong>{item.category}:</strong>{' '}
                          <span className="text-[#A84832]">
                            {Array.isArray(item.before) ? item.before.join(', ') || 'None' : item.before}
                          </span>{' '}
                          &rarr;{' '}
                          <span className="text-[#286B4F]">
                            {Array.isArray(item.after) ? item.after.join(', ') || 'None' : item.after}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
                <div className="grid grid-cols-2 gap-2 pt-1">
                  <div className="rounded-lg bg-[#FAF8F4] p-2.5 border border-[#E7E2D8]">
                    <span className="text-[#64748B]">Quantity Changes</span>
                    <p className="mt-0.5 font-semibold text-[#1B263B] tabular-nums">
                      {finImpact?.quantity_changes?.length || 0}
                    </p>
                  </div>
                  <div className="rounded-lg bg-[#FAF8F4] p-2.5 border border-[#E7E2D8]">
                    <span className="text-[#64748B]">Arithmetic Checks</span>
                    <p className="mt-0.5 font-semibold text-[#1B263B] tabular-nums">
                      {finImpact?.arithmetic_inconsistencies?.length || 0}
                    </p>
                  </div>
                </div>
              </div>
            </div>

            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
              <div className="flex items-center gap-2">
                <Scale className="h-4 w-4 text-[#2E8B8B]" aria-hidden="true" />
                <h2 className="text-sm font-bold text-[#1B263B]">6. Compliance Impact</h2>
              </div>
              <div className="grid grid-cols-2 gap-2 text-xs">
                <div className="rounded-lg bg-[#FAF8F4] p-2.5 border border-[#E7E2D8]">
                  <span className="text-[#64748B]">Missing Approvals</span>
                  <p className="mt-0.5 font-semibold text-[#1B263B] tabular-nums">
                    {compImpact?.missing_approvals?.length || 0}
                  </p>
                </div>
                <div className="rounded-lg bg-[#FAF8F4] p-2.5 border border-[#E7E2D8]">
                  <span className="text-[#64748B]">Contract Obligations</span>
                  <p className="mt-0.5 font-semibold text-[#1B263B] tabular-nums">
                    {compImpact?.changed_contractual_obligations?.length || 0}
                  </p>
                </div>
                <div className="rounded-lg bg-[#FAF8F4] p-2.5 border border-[#E7E2D8]">
                  <span className="text-[#64748B]">Evidence Gaps</span>
                  <p className="mt-0.5 font-semibold text-[#1B263B] tabular-nums">
                    {compImpact?.evidence_gaps?.length || 0}
                  </p>
                </div>
                <div className="rounded-lg bg-[#FAF8F4] p-2.5 border border-[#E7E2D8]">
                  <span className="text-[#64748B]">Policy Signals</span>
                  <p className="mt-0.5 font-semibold text-[#1B263B] tabular-nums">
                    {compImpact?.policy_change_signals?.length || 0}
                  </p>
                </div>
              </div>
              {(compImpact?.policy_change_signals || []).length > 0 && (
                <p className="text-xs text-[#526075]">
                  Policy keywords affected:{' '}
                  <strong className="text-[#1B263B]">
                    {Array.from(
                      new Set((compImpact?.policy_change_signals || []).flatMap((s) => s.keywords))
                    ).join(', ')}
                  </strong>
                </p>
              )}
            </div>
          </div>

          {/* 7. Evidence Re-verification Requirements */}
          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 text-[#23354D]" aria-hidden="true" />
                <h2 className="text-sm font-bold text-[#1B263B]">7. Evidence Re-verification Requirements</h2>
              </div>
              <span className="text-xs text-[#64748B]">
                Evidence records: {result.evidence_changes.source_evidence_count} &rarr;{' '}
                {result.evidence_changes.target_evidence_count}
              </span>
            </div>
            {reverifyItems.length === 0 ? (
              <p className="text-xs text-[#64748B]">No pending re-verification items flagged in source data.</p>
            ) : (
              <div className="space-y-2">
                {reverifyItems.slice(0, 8).map((item, i) => (
                  <div
                    key={i}
                    className="flex flex-col gap-1.5 rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3 text-xs sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="min-w-0">
                      <p className="font-semibold text-[#1B263B]">{item.subject}</p>
                      <p className="text-[#526075]">
                        {item.reason} {item.page_reference != null ? `(Page ${item.page_reference})` : ''}
                      </p>
                    </div>
                    <StatusBadge label={item.verification_status} size="sm" />
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Phase 2 & Phase 3 Action Cards: Version Impact Report + Updated Audit Report Generator */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Version Impact Assessment */}
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card flex flex-col justify-between gap-4">
          <div className="space-y-2">
            <div className="flex items-center gap-2">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#E6F4F4] text-[#2E8B8B]">
                <AlertTriangle className="h-4 w-4" aria-hidden="true" />
              </span>
              <div>
                <h2 className="text-base font-bold text-[#1B263B]">Version Impact Assessment</h2>
                <p className="text-xs text-[#526075]">Phase 2 · Version Change Impact Report</p>
              </div>
            </div>
            <p className="text-xs leading-relaxed text-[#526075]">
              Generates a structured 7-section report detailing executive summary, text/claim deltas, financial variance
              checks, compliance impacts, and auditor verification actions as downloadable PDF and DOCX.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={handleGenerateImpactReport}
              disabled={!sourceId || !targetId || generatingImpact}
              className="inline-flex items-center gap-2 rounded-lg bg-[#2E8B8B] px-4 py-2.5 text-xs font-semibold text-white transition-colors hover:bg-[#237070] disabled:opacity-50"
            >
              {generatingImpact ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <FileText className="h-4 w-4" aria-hidden="true" />
              )}
              {generatingImpact ? 'Generating Impact Report...' : 'Generate Impact Report'}
            </button>
          </div>
        </div>

        {/* Updated Audit Report Generator */}
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card flex flex-col justify-between gap-4">
          <div className="space-y-3">
            <div className="flex items-center gap-2">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#EEF3FA] text-[#23354D]">
                <FileCheck2 className="h-4 w-4" aria-hidden="true" />
              </span>
              <div>
                <h2 className="text-base font-bold text-[#1B263B]">Updated Audit Report Generator</h2>
                <p className="text-xs text-[#526075]">Phase 3 · Consolidated 10-Section Audit Deliverable</p>
              </div>
            </div>
            <p className="text-xs leading-relaxed text-[#526075]">
              Consolidates updated document claims, comparison diffs, investigation findings, financial/compliance
              assessments, evidence provenance, and human approval state into a versioned report.
            </p>
            <div>
              <label htmlFor="vc-inv-select" className="block text-xs font-medium text-[#526075]">
                Linked Investigation (Optional)
              </label>
              <select
                id="vc-inv-select"
                value={selectedInvestigationId}
                onChange={(e) => setSelectedInvestigationId(e.target.value)}
                className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-xs text-[#1B263B]"
              >
                <option value="">Standalone Comparison (Auto-detect if linked)</option>
                {investigations.map((inv) => (
                  <option key={inv.id} value={inv.id}>
                    {inv.name} ({inv.id})
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={handleGenerateUpdatedAuditReport}
              disabled={!sourceId || !targetId || generatingAudit}
              className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-4 py-2.5 text-xs font-semibold text-white transition-colors hover:bg-[#19273A] disabled:opacity-50"
            >
              {generatingAudit ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <Sparkles className="h-4 w-4" aria-hidden="true" />
              )}
              {generatingAudit ? 'Generating Audit Report...' : 'Generate Updated Audit Report'}
            </button>
          </div>
        </div>
      </div>

      {/* Phase 5: Previously Generated Reports */}
      <section
        aria-label="Previously Generated Reports"
        className="rounded-xl border border-[#E7E2D8] bg-white shadow-card overflow-hidden"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#E7E2D8] bg-[#FCFBF8] px-5 py-4">
          <div className="flex items-center gap-2">
            <History className="h-4 w-4 text-[#2E8B8B]" aria-hidden="true" />
            <div>
              <h2 className="text-base font-bold text-[#1B263B]">Previously Generated Reports</h2>
              <p className="text-xs text-[#526075]">
                Immutable versioned history. New generations create V2, V3… without overwriting earlier reports.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => void fetchReportVersions()}
            disabled={loadingVersions}
            className="rounded-lg border border-[#D6D0C4] bg-white px-3 py-1.5 text-xs font-medium text-[#1B263B] hover:bg-[#F7F5EF] disabled:opacity-50"
          >
            {loadingVersions ? 'Refreshing...' : 'Refresh History'}
          </button>
        </div>

        {reportVersions.length === 0 ? (
          <div className="p-8 text-center text-xs text-[#64748B]">
            No versioned reports have been generated yet. Select document versions above and generate a Version Change
            Impact Report or Updated Audit Report.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-[#FAF8F4] text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
                <tr>
                  <th className="border-b border-[#E7E2D8] px-4 py-3">Report &amp; Version</th>
                  <th className="border-b border-[#E7E2D8] px-4 py-3">Documents Compared</th>
                  <th className="border-b border-[#E7E2D8] px-4 py-3">Investigation</th>
                  <th className="border-b border-[#E7E2D8] px-4 py-3">Review Status</th>
                  <th className="border-b border-[#E7E2D8] px-4 py-3">Generated</th>
                  <th className="border-b border-[#E7E2D8] px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#F0ECE3]">
                {reportVersions.map((rv) => (
                  <tr key={rv.id} className="hover:bg-[#FAF8F4]">
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-bold text-[#1B263B]">{rv.report_title}</span>
                        <span className="rounded bg-[#E6F4F4] px-1.5 py-0.5 text-[10px] font-bold text-[#1D6B6B]">
                          {rv.report_version_label}
                        </span>
                      </div>
                      <p className="mt-0.5 font-mono text-[11px] text-[#64748B]">{rv.id}</p>
                    </td>
                    <td className="px-4 py-3 text-[#334155]">
                      {rv.baseline_filename} &rarr; {rv.updated_filename}
                    </td>
                    <td className="px-4 py-3 text-[#526075]">{rv.investigation_id || 'Standalone'}</td>
                    <td className="px-4 py-3">
                      <StatusBadge label={rv.reviewer_approval_status} size="sm" />
                    </td>
                    <td className="px-4 py-3 text-[#526075] whitespace-nowrap">
                      {new Date(rv.created_at).toLocaleString()}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={() => handleViewReport(rv.id)}
                          disabled={loadingPreviewId === rv.id}
                          className="inline-flex items-center gap-1 rounded-md border border-[#D6D0C4] bg-white px-2.5 py-1 text-[11px] font-medium text-[#1B263B] hover:bg-[#F7F5EF]"
                        >
                          {loadingPreviewId === rv.id ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <Eye className="h-3 w-3 text-[#2E8B8B]" />
                          )}
                          View
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDownload(rv.id, 'pdf')}
                          disabled={downloadingKey === `${rv.id}:pdf`}
                          className="inline-flex items-center gap-1 rounded-md bg-[#23354D] px-2.5 py-1 text-[11px] font-medium text-white hover:bg-[#19273A]"
                        >
                          {downloadingKey === `${rv.id}:pdf` ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <Download className="h-3 w-3" />
                          )}
                          PDF
                        </button>
                        {rv.has_docx && (
                          <button
                            type="button"
                            onClick={() => handleDownload(rv.id, 'docx')}
                            disabled={downloadingKey === `${rv.id}:docx`}
                            className="inline-flex items-center gap-1 rounded-md border border-[#D6D0C4] bg-white px-2.5 py-1 text-[11px] font-medium text-[#1B263B] hover:bg-[#F7F5EF]"
                          >
                            DOCX
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </motion.div>
  );
};
