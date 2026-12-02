import React, { useEffect, useMemo, useState } from 'react';
import { CheckCircle2, MessageSquarePlus } from 'lucide-react';
import { api } from '../../services/api';
import { AuditResults, FeedbackItem } from '../../types/audit';
import { StatusBadge } from '../../components/StatusBadge';

const FEEDBACK_CATEGORIES = [
  'Finding confirmed',
  'Finding not confirmed',
  'False positive',
  'Missed issue',
  'Incorrect claim extraction',
  'Incorrect evidence match',
  'Incorrect classification',
  'Incorrect assessment',
];

export const AuditFeedbackView: React.FC<{ results: AuditResults }> = ({ results }) => {
  const auditId = results.audit.id;
  const [feedbackList, setFeedbackList] = useState<FeedbackItem[]>([]);
  const [loading, setLoading] = useState(true);

  const [findingType, setFindingType] = useState('claim');
  const [findingId, setFindingId] = useState('');
  const [feedbackCategory, setFeedbackCategory] = useState('Finding confirmed');
  const [comment, setComment] = useState('');
  const [reviewer, setReviewer] = useState('Lead Reviewer');
  const [submitting, setSubmitting] = useState(false);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const findingOptions = useMemo(() => {
    if (findingType === 'claim') {
      return results.claims.map((c) => ({
        id: c.id,
        code: c.claim_code,
        label: `${c.claim_code} — ${c.text.slice(0, 80)}`,
      }));
    }
    if (findingType === 'evidence') {
      return results.evidence.map((e) => ({
        id: e.id,
        code: e.evidence_code,
        label: `${e.evidence_code} (${e.relationship_type}) — ${e.evidence_text.slice(0, 70)}`,
      }));
    }
    if (findingType === 'contradiction') {
      return results.issues.map((i) => ({
        id: i.id,
        code: i.issue_code,
        label: `${i.issue_code} — ${i.title}`,
      }));
    }
    if (findingType === 'missing_info') {
      return results.missing_information.map((m) => ({
        id: m.id,
        code: m.gap_code,
        label: `${m.gap_code} — ${m.title}`,
      }));
    }
    return [
      {
        id: results.audit.id,
        code: results.audit.id,
        label: `Overall Assessment: ${results.audit.assessment || results.audit.processing_status}`,
      },
    ];
  }, [findingType, results]);

  useEffect(() => {
    if (findingOptions.length > 0) {
      setFindingId(findingOptions[0].id);
    } else {
      setFindingId('');
    }
  }, [findingOptions]);

  useEffect(() => {
    let active = true;
    api
      .listAuditFeedback(auditId)
      .then((rows) => {
        if (active) setFeedbackList(rows);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [auditId]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!findingId) return;
    setSubmitting(true);
    setSuccessMsg(null);
    setErrorMsg(null);
    const chosen = findingOptions.find((o) => o.id === findingId);
    try {
      const created = await api.submitFeedback(auditId, {
        finding_id: findingId,
        finding_code: chosen?.code,
        finding_type: findingType,
        feedback_category: feedbackCategory,
        reviewer_comment: comment.trim() || undefined,
        reviewer_identifier: reviewer.trim() || 'Lead Reviewer',
        verification_status: 'Verified',
      });
      setFeedbackList((prev) => [created, ...prev]);
      setComment('');
      setSuccessMsg('Verified reviewer feedback saved and recorded in the audit trail.');
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to submit feedback');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
      {/* Submission Form */}
      <form
        onSubmit={handleSubmit}
        className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card lg:col-span-5 space-y-4"
      >
        <div className="flex items-center gap-2">
          <MessageSquarePlus className="h-4 w-4 text-[#2E8B8B]" />
          <h3 className="text-base font-semibold text-[#1B263B]">Submit Finding Feedback</h3>
        </div>
        <p className="text-xs text-[#526075]">
          Verified human feedback powers TrustChain AI’s Model Performance & Self-Audit analytics.
        </p>

        <div>
          <label className="block text-xs font-semibold text-[#526075]">Finding Type</label>
          <select
            value={findingType}
            onChange={(e) => setFindingType(e.target.value)}
            className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
          >
            <option value="claim">Claim</option>
            <option value="evidence">Evidence Match</option>
            <option value="contradiction">Contradiction</option>
            <option value="missing_info">Missing Information</option>
            <option value="assessment">Overall Audit Assessment</option>
          </select>
        </div>

        <div>
          <label className="block text-xs font-semibold text-[#526075]">Select Finding</label>
          <select
            value={findingId}
            onChange={(e) => setFindingId(e.target.value)}
            className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
          >
            {findingOptions.length > 0 ? (
              findingOptions.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.label}
                </option>
              ))
            ) : (
              <option value="">No findings in this category</option>
            )}
          </select>
        </div>

        <div>
          <label className="block text-xs font-semibold text-[#526075]">Feedback Category</label>
          <select
            value={feedbackCategory}
            onChange={(e) => setFeedbackCategory(e.target.value)}
            className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
          >
            {FEEDBACK_CATEGORIES.map((cat) => (
              <option key={cat} value={cat}>
                {cat}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-xs font-semibold text-[#526075]">Reviewer</label>
          <input
            type="text"
            value={reviewer}
            onChange={(e) => setReviewer(e.target.value)}
            className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
          />
        </div>

        <div>
          <label className="block text-xs font-semibold text-[#526075]">
            Reviewer Comment (Optional)
          </label>
          <textarea
            rows={3}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="Explain why this finding was confirmed, missed, or misclassified..."
            className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
          />
        </div>

        {successMsg && (
          <div className="flex items-center gap-2 rounded-lg border border-[#C6E5D6] bg-[#E7F4EE] p-3 text-xs font-medium text-[#286B4F]">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            {successMsg}
          </div>
        )}
        {errorMsg && (
          <div className="rounded-lg border border-[#F3CBC1] bg-[#FCECE8] p-3 text-xs text-[#A84832]">
            {errorMsg}
          </div>
        )}

        <button
          type="submit"
          disabled={!findingId || submitting}
          className="w-full rounded-lg bg-[#23354D] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
        >
          {submitting ? 'Saving Feedback...' : 'Save Verified Feedback'}
        </button>
      </form>

      {/* Feedback History */}
      <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card lg:col-span-7">
        <h3 className="text-base font-semibold text-[#1B263B]">
          Audit Feedback History ({feedbackList.length})
        </h3>
        <p className="mt-0.5 text-xs text-[#526075]">
          Persisted human evaluations for {results.audit.id}
        </p>

        <div className="mt-4 space-y-3">
          {loading ? (
            <div className="h-32 animate-pulse rounded-lg bg-[#F7F5EF]" />
          ) : feedbackList.length > 0 ? (
            feedbackList.map((fb) => (
              <div
                key={fb.id}
                className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-4 space-y-1.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-xs font-bold text-[#4A6FA5]">
                      {fb.finding_code || fb.finding_id}
                    </span>
                    <StatusBadge label={fb.finding_type} variant="default" />
                    <StatusBadge
                      label={fb.feedback_category}
                      variant={
                        fb.feedback_category === 'Finding confirmed' ? 'success' : 'danger'
                      }
                    />
                  </div>
                  <span className="text-[11px] text-[#64748B]">
                    {new Date(fb.created_at).toLocaleString()}
                  </span>
                </div>
                {fb.reviewer_comment && (
                  <p className="text-xs text-[#1B263B]">{fb.reviewer_comment}</p>
                )}
                <p className="text-[11px] text-[#64748B]">
                  Reviewer: {fb.reviewer_identifier} &bull; Status: {fb.verification_status}
                  {fb.error_domain ? ` • Error Domain: ${fb.error_domain}` : ''}
                </p>
              </div>
            ))
          ) : (
            <div className="rounded-lg border border-dashed border-[#E7E2D8] bg-[#FCFBF8] p-8 text-center text-sm text-[#64748B]">
              No feedback submitted for this audit yet.
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
