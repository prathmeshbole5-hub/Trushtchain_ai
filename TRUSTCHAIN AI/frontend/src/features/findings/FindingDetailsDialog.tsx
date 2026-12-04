import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronRight,
  Clock,
  FileSearch,
  FileText,
  GitCompareArrows,
  Info,
  Loader2,
  ShieldAlert,
  X,
  XCircle,
} from 'lucide-react';
import { api } from '../../services/api';
import { investigationApi } from '../../services/investigationApi';
import { PageContent } from '../../types/audit';
import {
  InvestigationFindingItem,
  InvestigationResults,
} from '../../types/investigation';
import { StatusBadge } from '../../components/StatusBadge';

interface FindingDetailsDialogProps {
  finding: InvestigationFindingItem | null;
  allClaims: InvestigationResults['claims'];
  documents: InvestigationResults['investigation']['documents'];
  onClose: () => void;
  onOpenCitation: (auditId: string, page: number) => void;
  onFindingUpdated: (updated: InvestigationFindingItem) => Promise<void> | void;
}

interface DocumentSideEvidence {
  label: 'Document A' | 'Document B';
  documentName: string;
  auditId: string | null;
  page: number | null;
  claimCode: string | null;
  extractedValue: string | null;
  statement: string | null;
  sourceKind: 'conflicting_value' | 'claim' | 'page_chunk' | 'none';
}

const FINDING_TYPE_LABELS: Record<string, string> = {
  cross_doc_contradiction: 'Cross-Document Contradiction',
  cross_doc_evidence: 'Cross-Document Evidence Match',
  cross_doc_missing_info: 'Cross-Document Missing Information',
  reference_inconsistency: 'Reference Inconsistency',
};

function severityVariant(category: string): 'danger' | 'warning' | 'info' | 'neutral' {
  if (category === 'Critical' || category === 'High') return 'danger';
  if (category === 'Medium') return 'warning';
  if (category === 'Low') return 'info';
  return 'neutral';
}

function parseRationaleMetrics(rationale: string | null): {
  uncertainty: string | null;
  evidenceWeakness: string | null;
  impact: string | null;
  severity: string | null;
  decisionRelevance: string | null;
} {
  if (!rationale) {
    return {
      uncertainty: null,
      evidenceWeakness: null,
      impact: null,
      severity: null,
      decisionRelevance: null,
    };
  }
  const grab = (key: string) => {
    const m = rationale.match(new RegExp(`${key}=([0-9]+(?:\\.[0-9]+)?)`, 'i'));
    return m ? m[1] : null;
  };
  return {
    uncertainty: grab('Uncertainty'),
    evidenceWeakness: grab('EvidenceWeakness'),
    impact: grab('Impact'),
    severity: grab('Severity'),
    decisionRelevance: grab('DecisionRelevance'),
  };
}

function buildRiskImplicationCopy(finding: InvestigationFindingItem): string {
  const cat = finding.risk_category;
  if (cat === 'Critical' || cat === 'High') {
    return `${cat} priority (${finding.risk_score}/100): Potential material discrepancy affecting financial, compliance, or decision-critical conclusions. Human verification and resolution are strongly recommended before final approval.`;
  }
  if (cat === 'Medium') {
    return `Medium priority (${finding.risk_score}/100): Meaningful cross-document variance or evidentiary weakness detected. Clarify scope, units, or supporting sources before sign-off.`;
  }
  return `${cat} priority (${finding.risk_score}/100): Lower-severity informational signal or corroborating cross-document link for completeness review.`;
}

export const FindingDetailsDialog: React.FC<FindingDetailsDialogProps> = ({
  finding,
  allClaims,
  documents,
  onClose,
  onOpenCitation,
  onFindingUpdated,
}) => {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const lastFindingIdRef = useRef<string | null>(null);
  const titleId = useId();
  const noteInputId = useId();
  const reviewerInputId = useId();

  const [resolutionNote, setResolutionNote] = useState('');
  const [assignedReviewer, setAssignedReviewer] = useState('');
  const [submittingStatus, setSubmittingStatus] = useState<string | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const [reviewSuccess, setReviewSuccess] = useState<string | null>(null);

  // Lazy retrieved snippets when NLI cross-doc finding references a page without conflicting_values excerpt
  const [pageSnippets, setPageSnippets] = useState<Record<string, PageContent | 'loading' | 'error'>>({});

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (finding) {
      if (!dialog.open) {
        dialog.showModal();
      }
      if (lastFindingIdRef.current !== finding.id) {
        lastFindingIdRef.current = finding.id;
        setResolutionNote(finding.resolution_note || '');
        setAssignedReviewer(finding.assigned_reviewer || 'Lead Reviewer');
        setReviewError(null);
        setReviewSuccess(null);
      }
    } else {
      lastFindingIdRef.current = null;
      if (dialog.open) {
        dialog.close();
      }
    }
  }, [finding]);

  // Progressive enhancement fallback for browsers without native dialog `closedby="any"`
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || 'closedBy' in HTMLDialogElement.prototype) return;

    const handleClick = (event: MouseEvent) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const inside =
        event.clientX >= rect.left &&
        event.clientX <= rect.right &&
        event.clientY >= rect.top &&
        event.clientY <= rect.bottom;
      if (!inside) {
        dialog.close();
      }
    };
    dialog.addEventListener('click', handleClick);
    return () => dialog.removeEventListener('click', handleClick);
  }, []);

  const auditIdByFilename = useMemo(() => {
    const map: Record<string, string> = {};
    for (const d of documents) {
      map[d.document_filename] = d.audit_id;
    }
    if (finding) {
      for (const pr of finding.page_references) {
        if (pr.document && pr.audit_id) {
          map[pr.document] = pr.audit_id;
        }
      }
    }
    return map;
  }, [documents, finding]);

  const docComparisonSides = useMemo((): [DocumentSideEvidence, DocumentSideEvidence] | null => {
    if (!finding) return null;

    const buildSide = (idx: 0 | 1): DocumentSideEvidence => {
      const label = idx === 0 ? 'Document A' : 'Document B';
      const cv = finding.conflicting_values?.[idx];
      const pr = finding.page_references?.[idx];
      const docName =
        cv?.document || pr?.document || finding.related_documents?.[idx] || 'Not specified';
      const auditId =
        finding.page_references.find((p) => p.document === docName)?.audit_id ||
        pr?.audit_id ||
        auditIdByFilename[docName] ||
        null;
      const page = cv?.page ?? pr?.page ?? null;

      if (cv) {
        return {
          label,
          documentName: docName,
          auditId,
          page,
          claimCode: cv.claim_code || null,
          extractedValue: cv.value || null,
          statement: cv.excerpt || null,
          sourceKind: 'conflicting_value',
        };
      }

      const matchedClaim = allClaims.find(
        (c) =>
          c.document_filename === docName &&
          (finding.related_claims.includes(c.claim_code) ||
            (pr?.page != null && c.page_number === pr.page))
      );

      if (matchedClaim) {
        return {
          label,
          documentName: docName,
          auditId: matchedClaim.audit_id || auditId,
          page: page ?? matchedClaim.page_number ?? null,
          claimCode: matchedClaim.claim_code,
          extractedValue: null,
          statement: matchedClaim.text,
          sourceKind: 'claim',
        };
      }

      const snippetKey = auditId && page ? `${auditId}:${page}` : '';
      const loaded = snippetKey ? pageSnippets[snippetKey] : undefined;
      if (loaded && loaded !== 'loading' && loaded !== 'error' && loaded.chunks.length > 0) {
        return {
          label,
          documentName: docName,
          auditId,
          page,
          claimCode: finding.related_claims[idx] || null,
          extractedValue: null,
          statement: loaded.chunks.map((ch) => ch.text).join('\n\n'),
          sourceKind: 'page_chunk',
        };
      }

      return {
        label,
        documentName: docName,
        auditId,
        page,
        claimCode: finding.related_claims[idx] || null,
        extractedValue: null,
        statement: null,
        sourceKind: 'none',
      };
    };

    if (
      finding.conflicting_values.length === 0 &&
      finding.related_documents.length < 2 &&
      finding.page_references.length < 2
    ) {
      return null;
    }

    return [buildSide(0), buildSide(1)];
  }, [allClaims, auditIdByFilename, finding, pageSnippets]);

  // Fetch missing page snippet cleanly when a referenced document side has an audit_id & page but no excerpt
  useEffect(() => {
    if (!finding || !docComparisonSides) return;
    for (const side of docComparisonSides) {
      if (!side.statement && side.auditId && side.page) {
        const key = `${side.auditId}:${side.page}`;
        if (!pageSnippets[key]) {
          setPageSnippets((prev) => ({ ...prev, [key]: 'loading' }));
          api
            .getPageContent(side.auditId, side.page)
            .then((content) => {
              setPageSnippets((prev) => ({ ...prev, [key]: content }));
            })
            .catch(() => {
              setPageSnippets((prev) => ({ ...prev, [key]: 'error' }));
            });
        }
      }
    }
  }, [docComparisonSides, finding, pageSnippets]);

  const metrics = useMemo(
    () => parseRationaleMetrics(finding?.risk_rationale ?? null),
    [finding?.risk_rationale]
  );

  const handleReviewAction = async (targetStatus: string, actionLabel: string) => {
    if (!finding || submittingStatus) return;
    setSubmittingStatus(targetStatus);
    setReviewError(null);
    setReviewSuccess(null);
    try {
      const updated = await investigationApi.reviewFinding(finding.id, {
        review_status: targetStatus,
        assigned_reviewer: assignedReviewer.trim() || 'Lead Reviewer',
        resolution_note: resolutionNote.trim() || undefined,
        reviewer_identifier: assignedReviewer.trim() || 'Lead Reviewer',
      });
      await onFindingUpdated(updated);
      setReviewSuccess(`${actionLabel} recorded (status: ${updated.review_status}).`);
    } catch (err) {
      setReviewError(
        err instanceof Error ? err.message : 'Unable to update finding review status.'
      );
    } finally {
      setSubmittingStatus(null);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      {...({ closedby: 'any' } as Record<string, string>)}
      aria-labelledby={titleId}
      onClose={() => {
        if (dialogRef.current) dialogRef.current.returnValue = '';
        onClose();
      }}
      className="m-0 ml-auto h-dvh max-h-dvh w-full max-w-3xl border-l border-[#E7E2D8] bg-[#F7F5EF] p-0 text-[#1B263B] shadow-2xl"
    >
      {finding && (
        <div className="flex h-full flex-col">
          {/* Sticky Header */}
          <header className="flex items-start justify-between gap-4 border-b border-[#E7E2D8] bg-white px-6 py-4">
            <div className="min-w-0 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded bg-[#EAF1F8] px-2 py-0.5 font-mono text-xs font-bold text-[#355A8A]">
                  {finding.finding_code}
                </span>
                <StatusBadge
                  label={`${finding.risk_category} (${finding.risk_score}/100)`}
                  variant={severityVariant(finding.risk_category)}
                />
                <StatusBadge label={`Status: ${finding.review_status}`} variant="default" />
                <span className="rounded-full bg-[#F7F5EF] px-2.5 py-0.5 text-[11px] font-medium text-[#526075]">
                  {FINDING_TYPE_LABELS[finding.finding_type] || finding.finding_type}
                </span>
              </div>
              <h1 id={titleId} className="text-lg font-bold text-[#1B263B] sm:text-xl">
                {finding.title}
              </h1>
              <p className="text-xs text-[#64748B]">
                Internal ID: <span className="font-mono">{finding.id}</span> &bull; Detected{' '}
                {new Date(finding.created_at).toLocaleString()}
              </p>
            </div>
            <button
              type="button"
              onClick={() => dialogRef.current?.close()}
              aria-label="Close finding details"
              className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] text-[#526075] transition-colors hover:bg-[#F0ECE3] hover:text-[#1B263B]"
            >
              <X className="h-5 w-5" />
            </button>
          </header>

          {/* Scrollable Body */}
          <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
            {/* Severity, Confidence / Uncertainty & Review Snapshot */}
            <section className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
                  Severity & Priority
                </p>
                <p className="mt-1 text-base font-bold text-[#1B263B] tabular-nums">
                  {finding.risk_category} ({finding.risk_score}/100)
                </p>
                <p className="mt-0.5 text-[11px] text-[#64748B]">
                  Composite triage priority score
                </p>
              </div>

              <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
                  Uncertainty / Confidence
                </p>
                <p className="mt-1 text-base font-bold text-[#1B263B] tabular-nums">
                  {metrics.uncertainty
                    ? `Uncertainty ${metrics.uncertainty}/100`
                    : 'Not persisted'}
                </p>
                <p className="mt-0.5 text-[11px] text-[#64748B]">
                  {metrics.uncertainty
                    ? 'From risk formula; no separate probability stored'
                    : 'No standalone confidence column stored'}
                </p>
              </div>

              <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
                  Review Workflow
                </p>
                <p className="mt-1 text-base font-bold text-[#1B263B]">{finding.review_status}</p>
                <p className="mt-0.5 text-[11px] text-[#64748B]">
                  Reviewer: {finding.assigned_reviewer || 'Unassigned'}
                </p>
              </div>
            </section>

            {/* Summary Description & Conflict Explanation */}
            <section className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
              <div className="flex items-center gap-2">
                <GitCompareArrows className="h-4 w-4 text-[#2E8B8B]" />
                <h2 className="text-sm font-bold text-[#1B263B]">
                  Finding Summary & Conflict Explanation
                </h2>
              </div>
              <p className="text-sm leading-relaxed text-[#1B263B]">{finding.description}</p>
              <div className="rounded-lg border border-[#DCE5EE] bg-[#F7FAFC] p-3.5 text-xs leading-relaxed text-[#355A8A]">
                <span className="font-semibold">Why these statements may conflict: </span>
                {finding.explanation}
              </div>
              {finding.related_claims.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5 text-xs text-[#526075]">
                  <span className="font-semibold">Related Claims:</span>
                  {finding.related_claims.map((code) => (
                    <span
                      key={code}
                      className="rounded border border-[#E0D9CC] bg-[#FCFBF8] px-2 py-0.5 font-mono text-[11px] text-[#1B263B]"
                    >
                      {code}
                    </span>
                  ))}
                </div>
              )}
            </section>

            {/* Document A vs Document B Evidence Comparison */}
            <section className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <FileSearch className="h-4 w-4 text-[#4A6FA5]" />
                  <h2 className="text-sm font-bold text-[#1B263B]">
                    Document A vs Document B Evidence Comparison
                  </h2>
                </div>
                <span className="text-xs text-[#64748B]">
                  {finding.related_documents.length} involved document(s)
                </span>
              </div>

              {docComparisonSides ? (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  {docComparisonSides.map((side) => {
                    const snippetKey =
                      side.auditId && side.page ? `${side.auditId}:${side.page}` : '';
                    const snippetState = snippetKey ? pageSnippets[snippetKey] : undefined;
                    return (
                      <div
                        key={side.label}
                        className="flex flex-col justify-between rounded-xl border border-[#E0D9CC] bg-[#FCFBF8] p-4 space-y-3"
                      >
                        <div className="space-y-2">
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-[11px] font-bold uppercase tracking-wider text-[#2E8B8B]">
                              {side.label}
                            </span>
                            {side.claimCode && (
                              <span className="rounded bg-[#EAF1F8] px-2 py-0.5 font-mono text-[11px] font-semibold text-[#355A8A]">
                                {side.claimCode}
                              </span>
                            )}
                          </div>
                          <div className="flex items-start gap-2">
                            <FileText className="mt-0.5 h-4 w-4 shrink-0 text-[#4A6FA5]" />
                            <p className="text-xs font-semibold text-[#1B263B] break-words">
                              {side.documentName}
                            </p>
                          </div>

                          {side.extractedValue && (
                            <div className="rounded-md border border-[#F0DCB1] bg-[#FBF3E2] px-2.5 py-1.5 text-xs font-semibold text-[#9A6A16]">
                              Reported Figure: {side.extractedValue}
                            </div>
                          )}

                          {side.statement ? (
                            <blockquote className="rounded-lg border border-[#E7E2D8] bg-white p-3 text-xs leading-relaxed text-[#1B263B]">
                              {side.sourceKind === 'page_chunk' && (
                                <span className="mb-1 block text-[10px] font-semibold uppercase tracking-wider text-[#64748B]">
                                  Source Page Excerpt
                                </span>
                              )}
                              “{side.statement}”
                            </blockquote>
                          ) : snippetState === 'loading' ? (
                            <div className="flex items-center gap-2 rounded-lg border border-[#E7E2D8] bg-white p-3 text-xs text-[#64748B]">
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              Loading referenced source passage...
                            </div>
                          ) : snippetState === 'error' ? (
                            <div className="rounded-lg border border-[#F3CBC1] bg-[#FCECE8] p-3 text-xs text-[#A84832]">
                              Could not load source passage automatically. Try opening the source page directly.
                            </div>
                          ) : (
                            <div className="rounded-lg border border-dashed border-[#E0D9CC] bg-white p-3 text-xs text-[#64748B]">
                              No verbatim statement excerpt stored on this finding for {side.label}.
                            </div>
                          )}
                        </div>

                        <div className="flex items-center justify-between border-t border-[#EAE4D8] pt-2.5 text-xs">
                          <span className="text-[#64748B]">
                            Page Reference: p.{side.page ?? '?'}
                          </span>
                          {side.auditId && side.page ? (
                            <button
                              type="button"
                              onClick={() => onOpenCitation(side.auditId!, side.page!)}
                              className="inline-flex items-center gap-1 rounded-md bg-[#EAF1F8] px-2.5 py-1 text-xs font-semibold text-[#355A8A] transition-colors hover:bg-[#DCE8F5]"
                            >
                              View Source Page
                              <ChevronRight className="h-3.5 w-3.5" />
                            </button>
                          ) : (
                            <span className="text-[11px] text-[#94A3B8]">Page unavailable</span>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div className="rounded-lg border border-dashed border-[#E0D9CC] bg-[#FCFBF8] p-4 text-xs text-[#526075]">
                  This is a collection-wide finding ({finding.related_documents.join(', ')}) without opposing Document A vs Document B excerpts.
                </div>
              )}

              {/* All Source Page References */}
              {finding.page_references.length > 0 && (
                <div className="border-t border-[#F0ECE3] pt-3">
                  <p className="mb-2 text-xs font-semibold text-[#526075]">
                    All Source Page References (opens Source Page modal)
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {finding.page_references.map((pr, idx) => (
                      <button
                        key={`${pr.audit_id}-${pr.page}-${idx}`}
                        type="button"
                        disabled={!pr.page}
                        onClick={() => pr.page && onOpenCitation(pr.audit_id, pr.page)}
                        className="inline-flex items-center gap-1.5 rounded-md bg-[#EAF1F8] px-2.5 py-1 text-xs font-semibold text-[#355A8A] transition-colors hover:bg-[#DCE8F5] disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        <FileText className="h-3.5 w-3.5" />
                        {pr.document} (p.{pr.page ?? '?'})
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </section>

            {/* Risk Implications & Limitations / Uncertainty */}
            <section className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-[#D49A35]" />
                <h2 className="text-sm font-bold text-[#1B263B]">
                  Risk Implications & Analysis Limitations
                </h2>
              </div>
              <p className="text-xs leading-relaxed text-[#1B263B]">
                {buildRiskImplicationCopy(finding)}
              </p>

              {(finding.risk_override_reason || finding.risk_rationale) && (
                <div className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3 text-xs text-[#526075] space-y-1">
                  {finding.risk_rationale && (
                    <p>
                      <span className="font-semibold text-[#1B263B]">Scoring Breakdown: </span>
                      {finding.risk_rationale}
                    </p>
                  )}
                  {finding.risk_override_reason && (
                    <p className="text-[#9A6A16]">
                      <span className="font-semibold">Human Override Note: </span>
                      {finding.risk_override_reason}
                    </p>
                  )}
                </div>
              )}

              <div className="flex items-start gap-2 rounded-lg border border-[#F0DCB1] bg-[#FBF3E2]/70 p-3 text-xs text-[#7D5511]">
                <Info className="mt-0.5 h-4 w-4 shrink-0" />
                <div>
                  <span className="font-semibold">Limitations & Uncertainty: </span>
                  Cross-document matching relies on lexical/semantic similarity, normalized unit heuristics, and local/configured NLI rules. Scores prioritize reviewer triage and do not establish factual truth without checking the underlying source pages.
                </div>
              </div>
            </section>

            {/* Human Review Actions connected to POST /api/findings/{id}/review */}
            <section className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-bold text-[#1B263B]">Finding Review Decision</h2>
                <StatusBadge label={`Current: ${finding.review_status}`} />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor={reviewerInputId}
                    className="block text-xs font-semibold text-[#526075]"
                  >
                    Assigned Reviewer
                  </label>
                  <input
                    id={reviewerInputId}
                    type="text"
                    value={assignedReviewer}
                    onChange={(e) => setAssignedReviewer(e.target.value)}
                    placeholder="Lead Reviewer"
                    className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-xs text-[#1B263B]"
                  />
                </div>
                <div>
                  <label
                    htmlFor={noteInputId}
                    className="block text-xs font-semibold text-[#526075]"
                  >
                    Resolution / Reviewer Note (Optional)
                  </label>
                  <input
                    id={noteInputId}
                    type="text"
                    value={resolutionNote}
                    onChange={(e) => setResolutionNote(e.target.value)}
                    placeholder="Rationale for confirmation, rejection, or follow-up"
                    className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-xs text-[#1B263B]"
                  />
                </div>
              </div>

              {reviewError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-lg border border-[#F3CBC1] bg-[#FCECE8] p-3 text-xs text-[#A84832]"
                >
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{reviewError}</span>
                </div>
              )}

              {reviewSuccess && (
                <div
                  role="status"
                  className="flex items-start gap-2 rounded-lg border border-[#C6E5D6] bg-[#E7F4EE] p-3 text-xs font-medium text-[#286B4F]"
                >
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{reviewSuccess}</span>
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2.5">
                <button
                  type="button"
                  disabled={submittingStatus !== null}
                  onClick={() => handleReviewAction('Resolved', 'Finding confirmed')}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#286B4F] px-3.5 py-2 text-xs font-semibold text-white transition-colors hover:bg-[#1F543D] disabled:opacity-50"
                >
                  {submittingStatus === 'Resolved' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  )}
                  Confirm Finding (Resolved)
                </button>

                <button
                  type="button"
                  disabled={submittingStatus !== null}
                  onClick={() => handleReviewAction('Rejected', 'Finding rejected')}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#F3CBC1] bg-[#FCECE8] px-3.5 py-2 text-xs font-semibold text-[#A84832] transition-colors hover:bg-[#F9DDD6] disabled:opacity-50"
                >
                  {submittingStatus === 'Rejected' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <XCircle className="h-3.5 w-3.5" />
                  )}
                  Reject / False Positive
                </button>

                <button
                  type="button"
                  disabled={submittingStatus !== null}
                  onClick={() => handleReviewAction('Under review', 'Marked for further review')}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#C9DAEE] bg-[#EAF1F8] px-3.5 py-2 text-xs font-semibold text-[#355A8A] transition-colors hover:bg-[#DCE8F5] disabled:opacity-50"
                >
                  {submittingStatus === 'Under review' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Clock className="h-3.5 w-3.5" />
                  )}
                  Mark for Further Review
                </button>

                <button
                  type="button"
                  disabled={submittingStatus !== null}
                  onClick={() => handleReviewAction('Escalated', 'Finding escalated')}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-xs font-semibold text-[#526075] transition-colors hover:bg-[#F0ECE3] disabled:opacity-50"
                >
                  Escalate
                </button>
              </div>

              <p className="text-[11px] text-[#64748B]">
                Persists immediately via <span className="font-mono">POST /api/findings/&#123;id&#125;/review</span> using supported backend statuses (<span className="font-mono">Open</span>, <span className="font-mono">Under review</span>, <span className="font-mono">Resolved</span>, <span className="font-mono">Rejected</span>, <span className="font-mono">Escalated</span>) and records an immutable audit event.
              </p>
            </section>
          </div>
        </div>
      )}
    </dialog>
  );
};
