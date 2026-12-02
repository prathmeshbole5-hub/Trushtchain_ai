import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  Activity,
  CheckCircle2,
  AlertOctagon,
  HelpCircle,
  Info,
  BarChart3,
  Cpu,
  GitCompare,
  PlayCircle,
} from 'lucide-react';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  LineChart,
  Line,
  CartesianGrid,
  Legend,
} from 'recharts';
import { api } from '../services/api';
import {
  CalibrationOverview,
  FeedbackAnalytics,
  ModelComparison,
  ModelRegistry,
} from '../types/audit';
import { KpiCard } from '../components/KpiCard';
import { StatusBadge } from '../components/StatusBadge';

export const ModelPerformancePage: React.FC = () => {
  const [data, setData] = useState<FeedbackAnalytics | null>(null);
  const [registry, setRegistry] = useState<ModelRegistry | null>(null);
  const [calibration, setCalibration] = useState<CalibrationOverview | null>(null);
  const [comparison, setComparison] = useState<ModelComparison | null>(null);
  const [runningEval, setRunningEval] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadAll = async () => {
    try {
      const [analyticsRes, regRes, calRes, compRes] = await Promise.all([
        api.getFeedbackAnalytics(),
        api.getModelRegistry(),
        api.getModelCalibration(),
        api.compareModels(),
      ]);
      setData(analyticsRes);
      setRegistry(regRes);
      setCalibration(calRes);
      setComparison(compRes);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load analytics');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleRunEvaluation = async () => {
    setRunningEval(true);
    try {
      await api.triggerModelEvaluation();
      await loadAll();
    } finally {
      setRunningEval(false);
    }
  };

  const fmtPct = (v: number | null) => (v !== null ? `${(v * 100).toFixed(1)}%` : 'Insufficient data');

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      <div>
        <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
          Self-Auditing Intelligence
        </p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
          Model Performance &amp; Self-Audit
        </h1>
        <p className="mt-1 text-sm text-[#526075]">
          Evaluates TrustChain AI findings strictly against verified human reviewer feedback.
        </p>
      </div>

      {error && (
        <div className="rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-4 text-sm text-[#A84832]">
          {error}
        </div>
      )}

      {loading ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {[...Array(4)].map((_, i) => (
            <div key={i} className="h-32 animate-pulse rounded-xl border border-[#E7E2D8] bg-white" />
          ))}
        </div>
      ) : (
        data && (
          <>
            {/* Sample-size & Methodology Notice */}
            <div className="flex items-start gap-3 rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] p-4 text-xs text-[#355A8A]">
              <Info className="mt-0.5 h-4 w-4 shrink-0" />
              <div>
                <p className="font-semibold">
                  Verified Sample Size: {data.verified_sample_size} finding(s) across {data.audits_with_feedback} audit(s)
                </p>
                <p className="mt-0.5">{data.metrics_note}</p>
              </div>
            </div>

            {/* Top KPI Cards */}
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <KpiCard
                label="Total Findings Reviewed"
                value={data.total_findings_reviewed}
                subtitle={`${data.verified_sample_size} verified labels`}
                icon={Activity}
                accentColor="blue"
              />
              <KpiCard
                label="Confirmed Findings"
                value={data.confirmed_findings}
                subtitle="Validated as accurate"
                icon={CheckCircle2}
                accentColor="green"
              />
              <KpiCard
                label="False Positives"
                value={data.false_positives}
                subtitle={`${data.unconfirmed_findings} unconfirmed`}
                icon={AlertOctagon}
                accentColor="terracotta"
              />
              <KpiCard
                label="Missed Issues"
                value={data.missed_issues}
                subtitle="Reported false negatives"
                icon={HelpCircle}
                accentColor="mustard"
              />
            </div>

            {/* Quantitative Metrics Strip */}
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
              <h2 className="text-base font-semibold text-[#1B263B]">
                Evaluation Metrics (Sample-Aware)
              </h2>
              <p className="text-xs text-[#526075]">
                Calculated only where verified reviewer labels exist
              </p>
              <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
                {[
                  { label: 'Precision', val: fmtPct(data.precision) },
                  { label: 'Recall', val: fmtPct(data.recall) },
                  { label: 'F1 Score', val: fmtPct(data.f1_score) },
                  { label: 'False Positive Rate', val: fmtPct(data.false_positive_rate) },
                  { label: 'False Negative Rate', val: fmtPct(data.false_negative_rate) },
                  { label: 'Claim Extraction Acc.', val: fmtPct(data.claim_extraction_accuracy) },
                  { label: 'Evidence Class. Acc.', val: fmtPct(data.evidence_classification_accuracy) },
                ].map((m) => (
                  <div
                    key={m.label}
                    className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3"
                  >
                    <p className="text-[11px] font-semibold text-[#526075]">{m.label}</p>
                    <p className="mt-1 text-base font-bold text-[#1B263B] tabular-nums">{m.val}</p>
                  </div>
                ))}
              </div>
            </div>

            {/* Charts */}
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
              {/* Error Categories */}
              <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
                <div className="flex items-center gap-2">
                  <BarChart3 className="h-4 w-4 text-[#C8644B]" />
                  <h3 className="text-base font-semibold text-[#1B263B]">Error Category Breakdown</h3>
                </div>
                <p className="text-xs text-[#526075]">
                  Identifies which pipeline stage requires prompt, rule, or retrieval tuning
                </p>
                <div className="mt-4 h-64">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={data.error_categories}
                      layout="vertical"
                      margin={{ top: 4, right: 16, left: 20, bottom: 4 }}
                    >
                      <XAxis type="number" allowDecimals={false} tick={{ fontSize: 11, fill: '#526075' }} />
                      <YAxis
                        type="category"
                        dataKey="name"
                        width={165}
                        tick={{ fontSize: 11, fill: '#1B263B' }}
                      />
                      <Tooltip />
                      <Bar dataKey="count" fill="#C8644B" radius={[0, 4, 4, 0]} barSize={18} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>

              {/* Performance Over Time */}
              <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
                <h3 className="text-base font-semibold text-[#1B263B]">Confirmation Rate Over Time</h3>
                <p className="text-xs text-[#526075]">
                  Daily percentage of verified findings confirmed by human reviewers
                </p>
                <div className="mt-4 h-64">
                  {data.performance_over_time.length > 0 ? (
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={data.performance_over_time}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#F0ECE3" />
                        <XAxis dataKey="date" tick={{ fontSize: 11, fill: '#526075' }} />
                        <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: '#526075' }} />
                        <Tooltip />
                        <Line
                          type="monotone"
                          dataKey="confirmation_rate"
                          stroke="#2E8B8B"
                          strokeWidth={2.5}
                          dot={{ r: 4 }}
                        />
                      </LineChart>
                    </ResponsiveContainer>
                  ) : (
                    <div className="flex h-full items-center justify-center rounded-lg border border-dashed border-[#E7E2D8] bg-[#FCFBF8] text-xs text-[#64748B]">
                      Submit verified feedback on any Audit Results page to track performance trends.
                    </div>
                  )}
                </div>
              </div>
            </div>

            {/* Phase 3: Model Registry, Calibration & Comparison */}
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
              {/* Active Model Registry */}
              {registry && (
                <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Cpu className="h-4 w-4 text-[#4A6FA5]" />
                      <h3 className="text-base font-semibold text-[#1B263B]">
                        Active Model &amp; Retrieval Registry
                      </h3>
                    </div>
                    <button
                      onClick={handleRunEvaluation}
                      disabled={runningEval}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-[#23354D] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
                    >
                      <PlayCircle className="h-3.5 w-3.5" />
                      {runningEval ? 'Recording...' : 'Record Evaluation'}
                    </button>
                  </div>
                  <div className="grid grid-cols-2 gap-3 text-xs">
                    {[
                      { label: 'Model / Prompt Ver.', val: `v${registry.model_version} / ${registry.prompt_version}` },
                      { label: 'LLM Provider', val: `${registry.active_llm_provider} (${registry.active_llm_model || 'fallback'})` },
                      { label: 'Embedding Backend', val: `${registry.embedding_backend} (${registry.embedding_model})` },
                      { label: 'NLI Backend', val: `${registry.nli_backend} (${registry.nli_model})` },
                      { label: 'OCR Backend', val: registry.ocr_backend },
                      {
                        label: 'Hybrid Weights',
                        val: `TF-IDF ${registry.retrieval_config.tfidf_weight} / Sem ${registry.retrieval_config.semantic_weight} (top-${registry.retrieval_config.top_k})`,
                      },
                    ].map((row) => (
                      <div key={row.label} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3">
                        <p className="text-[11px] font-semibold text-[#526075]">{row.label}</p>
                        <p className="mt-1 truncate font-mono text-[11px] font-semibold text-[#1B263B]">
                          {row.val}
                        </p>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Calibration & Reliability */}
              {calibration && (
                <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <GitCompare className="h-4 w-4 text-[#2E8B8B]" />
                      <h3 className="text-base font-semibold text-[#1B263B]">
                        Confidence Calibration &amp; Reliability
                      </h3>
                    </div>
                    <span className="font-mono text-xs text-[#526075]">
                      n = {calibration.sample_size}
                    </span>
                  </div>
                  <p className="text-xs text-[#526075]">{calibration.note}</p>
                  <div className="grid grid-cols-3 gap-3 text-xs">
                    <div className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3">
                      <p className="text-[11px] font-semibold text-[#526075]">Brier Score</p>
                      <p className="mt-1 text-base font-bold text-[#1B263B] tabular-nums">
                        {calibration.brier_score !== null ? calibration.brier_score : 'N/A'}
                      </p>
                    </div>
                    <div className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3">
                      <p className="text-[11px] font-semibold text-[#526075]">ECE</p>
                      <p className="mt-1 text-base font-bold text-[#1B263B] tabular-nums">
                        {calibration.expected_calibration_error !== null
                          ? calibration.expected_calibration_error
                          : 'N/A'}
                      </p>
                    </div>
                    <div className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3">
                      <p className="text-[11px] font-semibold text-[#526075]">TP / FP / FN</p>
                      <p className="mt-1 font-mono text-sm font-bold text-[#1B263B]">
                        {calibration.confusion_matrix.tp} / {calibration.confusion_matrix.fp} /{' '}
                        {calibration.confusion_matrix.fn}
                      </p>
                    </div>
                  </div>
                  {calibration.reliability_bins.length > 0 && (
                    <div className="h-44">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={calibration.reliability_bins}>
                          <XAxis dataKey="bin" tick={{ fontSize: 11, fill: '#526075' }} />
                          <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: '#526075' }} />
                          <Tooltip />
                          <Legend wrapperStyle={{ fontSize: '11px' }} />
                          <Bar dataKey="avg_confidence" name="Model Conf. %" fill="#4A6FA5" radius={[4, 4, 0, 0]} />
                          <Bar dataKey="observed_accuracy" name="Observed Acc. %" fill="#3A8E6B" radius={[4, 4, 0, 0]} />
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Model Version Comparison */}
            {comparison && (
              <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
                <h3 className="text-base font-semibold text-[#1B263B]">Model Version Comparison</h3>
                <p className="mt-0.5 text-xs text-[#526075]">{comparison.note}</p>
                {comparison.comparable && comparison.deltas && (
                  <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
                    {[
                      { label: 'Precision Delta', val: comparison.deltas.precision_delta },
                      { label: 'Recall Delta', val: comparison.deltas.recall_delta },
                      { label: 'F1 Delta', val: comparison.deltas.f1_delta },
                      { label: 'Brier Delta', val: comparison.deltas.brier_delta },
                    ].map((d) => (
                      <div key={d.label} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3">
                        <p className="text-[11px] font-semibold text-[#526075]">{d.label}</p>
                        <p className="mt-1 font-mono text-sm font-bold text-[#1B263B]">
                          {d.val !== null ? (d.val >= 0 ? `+${d.val}` : `${d.val}`) : 'N/A'}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Recent Feedback Table */}
            <div className="overflow-hidden rounded-xl border border-[#E7E2D8] bg-white shadow-card">
              <div className="border-b border-[#E7E2D8] px-5 py-4">
                <h3 className="text-base font-semibold text-[#1B263B]">Recent Verified Feedback</h3>
              </div>
              {data.recent_feedback.length > 0 ? (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="bg-[#FCFBF8] text-xs font-semibold uppercase tracking-wider text-[#526075]">
                      <tr>
                        <th className="px-5 py-3">Audit</th>
                        <th className="px-5 py-3">Finding</th>
                        <th className="px-5 py-3">Category</th>
                        <th className="px-5 py-3">Error Domain</th>
                        <th className="px-5 py-3">Reviewer</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#F0ECE3]">
                      {data.recent_feedback.map((fb) => (
                        <tr key={fb.id} className="hover:bg-[#FCFBF8]">
                          <td className="px-5 py-3 font-mono text-xs">
                            <Link
                              to={`/audits/${fb.audit_id}/results`}
                              className="font-semibold text-[#4A6FA5] hover:underline"
                            >
                              {fb.audit_id}
                            </Link>
                          </td>
                          <td className="px-5 py-3 text-xs font-medium text-[#1B263B]">
                            {fb.finding_code || fb.finding_id} ({fb.finding_type})
                          </td>
                          <td className="px-5 py-3">
                            <StatusBadge
                              label={fb.feedback_category}
                              variant={fb.feedback_category === 'Finding confirmed' ? 'success' : 'danger'}
                            />
                          </td>
                          <td className="px-5 py-3 text-xs text-[#526075]">
                            {fb.error_domain || '—'}
                          </td>
                          <td className="px-5 py-3 text-xs text-[#526075]">{fb.reviewer_identifier}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="p-8 text-center text-sm text-[#64748B]">
                  No feedback records yet. Open any completed audit and navigate to the Feedback tab.
                </div>
              )}
            </div>
          </>
        )
      )}
    </motion.div>
  );
};
