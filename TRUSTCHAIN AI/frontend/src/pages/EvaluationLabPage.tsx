import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import {
  FlaskConical,
  Plus,
  PlayCircle,
  AlertTriangle,
  Download,
  Upload,
  CheckCircle2,
  ClipboardCheck,
  Database,
} from 'lucide-react';
import { StatusBadge } from '../components/StatusBadge';
import { downloadApiFile } from '../services/apiBase';

const LABEL_OPTIONS = [
  'Correct claim',
  'Incorrect claim',
  'Supported claim',
  'Contradicted claim',
  'Insufficient evidence',
  'Missing information',
  'Unsupported assertion',
  'Entailment',
  'Contradiction',
  'Neutral',
];

const STATUS_OPTIONS = ['Pending', 'In Review', 'Annotated', 'Approved'];

export const EvaluationLabPage: React.FC = () => {
  const [datasets, setDatasets] = useState<any[]>([]);
  const [runs, setRuns] = useState<any[]>([]);
  const [compare, setCompare] = useState<any>(null);
  const [workflow, setWorkflow] = useState('phase8_verified');
  const [dsName, setDsName] = useState('');
  const [dsDomain, setDsDomain] = useState('financial');
  const [dsSplit, setDsSplit] = useState('validation');
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);

  // Annotation workbench state
  const [selectedDataset, setSelectedDataset] = useState<any | null>(null);
  const [annotations, setAnnotations] = useState<any[]>([]);
  const [activeSample, setActiveSample] = useState<any | null>(null);
  const [annLabel, setAnnLabel] = useState('Supported claim');
  const [annStatus, setAnnStatus] = useState('Annotated');
  const [annSeverity, setAnnSeverity] = useState('Medium');
  const [annNotes, setAnnNotes] = useState('');
  const [annExtractionBad, setAnnExtractionBad] = useState(false);
  const [annUnsupported, setAnnUnsupported] = useState(false);
  const [annMissingEv, setAnnMissingEv] = useState(false);
  const [annCitationOk, setAnnCitationOk] = useState(true);
  const [annAmbiguous, setAnnAmbiguous] = useState(false);

  // Import state
  const [importFile, setImportFile] = useState<File | null>(null);

  // Regression thresholds
  const [maxAccDrop, setMaxAccDrop] = useState('0.03');

  const loadAll = async () => {
    try {
      const [dRes, rRes, cRes] = await Promise.all([
        fetch('/api/evaluation/datasets'),
        fetch('/api/evaluation/runs'),
        fetch(`/api/evaluation/compare?max_accuracy_drop=${encodeURIComponent(maxAccDrop)}`),
      ]);
      if (dRes.ok) {
        const dsList = await dRes.json();
        setDatasets(dsList);
        if (selectedDataset) {
          const refreshed = dsList.find((d: any) => d.id === selectedDataset.id);
          if (refreshed) setSelectedDataset(refreshed);
        }
      }
      if (rRes.ok) setRuns(await rRes.json());
      if (cRes.ok) setCompare(await cRes.json());
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to load evaluation data');
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const loadAnnotations = async (datasetId: string) => {
    const res = await fetch(`/api/evaluation/datasets/${datasetId}/annotations`);
    if (res.ok) setAnnotations(await res.json());
  };

  const handleSeedDomains = async () => {
    setBusy(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      const res = await fetch('/api/evaluation/datasets/seed-real-world', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      if (!res.ok) throw new Error('Failed to seed domain suites');
      setInfoMsg('Seeded 5-domain real-world synthetic validation suites.');
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Seed failed');
    } finally {
      setBusy(false);
    }
  };

  const handleCreateDataset = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!dsName.trim()) return;
    setErrorMsg(null);
    const res = await fetch('/api/evaluation/datasets', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        dataset_key: dsName.trim().toLowerCase().replace(/\s+/g, '_'),
        name: dsName.trim(),
        domain: dsDomain,
        version: '1.0',
        split: dsSplit,
      }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      setErrorMsg(err.detail || 'Failed to create dataset');
      return;
    }
    setDsName('');
    setInfoMsg('Dataset created.');
    await loadAll();
  };

  const handleImport = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!importFile) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const fd = new FormData();
      fd.append('file', importFile);
      const base = importFile.name.replace(/\.(json|csv)$/i, '');
      fd.append('dataset_key', base.toLowerCase().replace(/[^a-z0-9_]+/g, '_'));
      fd.append('name', base);
      fd.append('domain', dsDomain);
      fd.append('version', '1.0');
      fd.append('split', dsSplit);
      const res = await fetch('/api/evaluation/datasets/import', { method: 'POST', body: fd });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Import failed');
      }
      setImportFile(null);
      setInfoMsg('Imported evaluation dataset successfully.');
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Import failed');
    } finally {
      setBusy(false);
    }
  };

  const handleRunEval = async (datasetId: string) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await fetch('/api/evaluation/runs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dataset_id: datasetId, workflow_name: workflow }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Evaluation failed');
      }
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Evaluation run failed');
    } finally {
      setBusy(false);
    }
  };

  const handleApproveDataset = async (datasetId: string) => {
    const res = await fetch(`/api/evaluation/datasets/${datasetId}/approve`, { method: 'POST' });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      setErrorMsg(err.detail || 'Approval failed (requires approve_investigation permission)');
      return;
    }
    setInfoMsg('Dataset marked Approved.');
    await loadAll();
  };

  const handleSubmitAnnotation = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedDataset || !activeSample) return;
    setErrorMsg(null);
    const res = await fetch(`/api/evaluation/datasets/${selectedDataset.id}/annotations`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        sample_id: activeSample.id,
        ground_truth_label: annLabel,
        status: annStatus,
        severity: annSeverity,
        reviewer_notes: annNotes,
        comment: annNotes,
        extraction_incorrect: annExtractionBad,
        unsupported_claim: annUnsupported,
        missing_evidence: annMissingEv,
        citation_correct: annCitationOk,
        is_ambiguous: annAmbiguous,
      }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      setErrorMsg(err.detail || 'Annotation save failed');
      return;
    }
    setInfoMsg(`Saved ${annStatus} annotation for ${activeSample.sample_code}.`);
    setAnnNotes('');
    await Promise.all([loadAnnotations(selectedDataset.id), loadAll()]);
  };

  const latestRun = runs[0];
  const latestMetrics = latestRun?.metrics || {};

  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
            Real-World Validation &amp; Regression Lab
          </p>
          <h1 className="mt-1 text-2xl font-bold text-[#1B263B] sm:text-3xl">
            Evaluation &amp; Annotation Lab
          </h1>
          <p className="mt-1 text-xs text-[#526075]">
            5-domain validation suites, human ground-truth annotation lifecycle, calibration, and version regression checks.
          </p>
        </div>
        <button
          onClick={handleSeedDomains}
          disabled={busy}
          className="inline-flex items-center gap-2 rounded-lg bg-[#2E8B8B] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#257373] disabled:opacity-50"
        >
          <Database className="h-4 w-4" /> Seed 5-Domain Validation Suites
        </button>
      </div>

      {errorMsg && (
        <div className="rounded-xl border border-[#F3CBC1] bg-[#FCECE8] p-3.5 text-xs font-medium text-[#A84832]">
          {errorMsg}
        </div>
      )}
      {infoMsg && (
        <div className="rounded-xl border border-[#C6E5D6] bg-[#E7F4EE] p-3.5 text-xs font-medium text-[#286B4F]">
          {infoMsg}
        </div>
      )}

      {/* Regression Comparison Banner */}
      {compare && (
        <div
          className={`rounded-xl border p-4 text-xs ${
            compare.regression_alert
              ? 'border-[#F3CBC1] bg-[#FCECE8] text-[#A84832]'
              : 'border-[#DCE5EE] bg-[#F7FAFC] text-[#355A8A]'
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 font-semibold">
            <span className="flex items-center gap-2">
              {compare.regression_alert ? <AlertTriangle className="h-4 w-4 shrink-0" /> : <CheckCircle2 className="h-4 w-4 shrink-0" />}
              <span>{compare.note}</span>
            </span>
            <div className="flex items-center gap-2">
              <span>Max Acc Drop:</span>
              <input
                type="number"
                step="0.01"
                value={maxAccDrop}
                onChange={(e) => setMaxAccDrop(e.target.value)}
                onBlur={loadAll}
                className="w-16 rounded border border-[#D8D1C4] bg-white px-2 py-0.5 text-xs text-[#1B263B]"
              />
            </div>
          </div>
          {compare.promotion_note && <p className="mt-1 opacity-90">{compare.promotion_note}</p>}
          {compare.regressions?.length > 0 && (
            <ul className="mt-2 list-disc pl-5 space-y-0.5">
              {compare.regressions.map((r: string) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* Create / Import / Workflow Bar */}
      <div className="grid grid-cols-1 gap-4 rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card lg:grid-cols-12">
        <form onSubmit={handleCreateDataset} className="flex flex-wrap gap-2 lg:col-span-7">
          <input
            type="text"
            value={dsName}
            onChange={(e) => setDsName(e.target.value)}
            placeholder="New validation dataset name..."
            className="flex-1 min-w-[180px] rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-xs"
          />
          <select
            value={dsDomain}
            onChange={(e) => setDsDomain(e.target.value)}
            className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-2.5 py-2 text-xs"
          >
            <option value="financial">Financial</option>
            <option value="legal_compliance">Legal &amp; Compliance</option>
            <option value="scientific_research">Scientific Research</option>
            <option value="business_operations">Business Operations</option>
            <option value="technical_engineering">Technical Engineering</option>
          </select>
          <select
            value={dsSplit}
            onChange={(e) => setDsSplit(e.target.value)}
            className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-2.5 py-2 text-xs"
          >
            <option value="development">dev split</option>
            <option value="validation">val split</option>
            <option value="test">test split</option>
          </select>
          <button
            type="submit"
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#23354D] px-3.5 py-2 text-xs font-semibold text-white"
          >
            <Plus className="h-3.5 w-3.5" /> Create
          </button>
        </form>

        <form onSubmit={handleImport} className="flex flex-wrap items-center gap-2 lg:col-span-5">
          <input
            type="file"
            accept=".json,.csv"
            onChange={(e) => setImportFile(e.target.files?.[0] || null)}
            className="flex-1 text-xs text-[#526075]"
          />
          <button
            type="submit"
            disabled={!importFile || busy}
            className="inline-flex items-center gap-1 rounded-lg border border-[#D8D1C4] bg-[#FCFBF8] px-3 py-2 text-xs font-semibold text-[#1B263B] disabled:opacity-40"
          >
            <Upload className="h-3.5 w-3.5" /> Import JSON/CSV
          </button>
        </form>

        <div className="flex items-center justify-between border-t border-[#F0ECE3] pt-3 lg:col-span-12">
          <span className="text-xs font-semibold text-[#526075]">Evaluation Pipeline Configuration:</span>
          <select
            value={workflow}
            onChange={(e) => setWorkflow(e.target.value)}
            className="rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-1.5 text-xs font-semibold"
          >
            <option value="phase6_single_engine">Phase 6 Single-Engine Baseline</option>
            <option value="phase7_multi_agent">Phase 7 Multi-Agent</option>
            <option value="phase7_adversarial">Phase 7 Adversarial Verification</option>
            <option value="phase8_verified">Phase 8/9 Full Verified Pipeline</option>
          </select>
        </div>
      </div>

      {/* Datasets Grid */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {datasets.map((d) => (
          <div key={d.id} className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div>
                <span className="flex items-center gap-2 text-sm font-bold text-[#1B263B]">
                  <FlaskConical className="h-4 w-4 text-[#2E8B8B]" /> {d.name}
                </span>
                <p className="mt-0.5 text-[11px] text-[#526075]">
                  Domain: <strong>{d.domain}</strong> &bull; Split: <strong>{d.split || 'validation'}</strong> &bull; Annotation: <strong>{d.annotation_status || 'Pending'}</strong>
                </p>
              </div>
              <StatusBadge
                label={`v${d.version} • n=${d.sample_count} • ${d.validation_status}`}
                variant={d.validation_status === 'Approved' ? 'success' : 'warning'}
              />
            </div>
            {d.source_licensing && (
              <p className="text-[11px] text-[#64748B]">Source: {d.source_licensing}</p>
            )}
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <button
                onClick={() => handleRunEval(d.id)}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#2E8B8B] px-3 py-1.5 text-xs font-semibold text-white"
              >
                <PlayCircle className="h-3.5 w-3.5" /> Run Eval
              </button>
              <button
                onClick={() => {
                  setSelectedDataset(d);
                  setActiveSample(d.samples?.[0] || null);
                  loadAnnotations(d.id);
                }}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#D8D1C4] bg-[#FCFBF8] px-3 py-1.5 text-xs font-semibold text-[#1B263B]"
              >
                <ClipboardCheck className="h-3.5 w-3.5" /> Annotate ({d.sample_count})
              </button>
              {d.validation_status !== 'Approved' && (
                <button
                  onClick={() => handleApproveDataset(d.id)}
                  className="rounded-lg border border-[#C6E5D6] bg-[#E7F4EE] px-2.5 py-1.5 text-xs font-semibold text-[#286B4F]"
                >
                  Approve Dataset
                </button>
              )}
              <button
                type="button"
                onClick={() =>
                  void downloadApiFile(
                    `/api/evaluation/datasets/${d.id}/export/json`,
                    `dataset-${d.id}.json`
                  )
                }
                className="inline-flex items-center gap-1 rounded-lg border border-[#E7E2D8] px-2.5 py-1.5 text-[11px] font-medium text-[#526075] hover:bg-[#FCFBF8]"
              >
                <Download className="h-3 w-3" /> JSON
              </button>
              <button
                type="button"
                onClick={() =>
                  void downloadApiFile(
                    `/api/evaluation/datasets/${d.id}/export/csv`,
                    `dataset-${d.id}.csv`
                  )
                }
                className="inline-flex items-center gap-1 rounded-lg border border-[#E7E2D8] px-2.5 py-1.5 text-[11px] font-medium text-[#526075] hover:bg-[#FCFBF8]"
              >
                <Download className="h-3 w-3" /> CSV
              </button>
            </div>
          </div>
        ))}
      </div>

      {/* Annotation Workbench */}
      {selectedDataset && (
        <div className="rounded-xl border border-[#DCE5EE] bg-white p-5 shadow-card space-y-4">
          <div className="flex items-center justify-between border-b border-[#F0ECE3] pb-3">
            <div>
              <h2 className="text-base font-bold text-[#1B263B]">
                Ground-Truth Annotation Workbench — {selectedDataset.name}
              </h2>
              <p className="text-xs text-[#526075]">
                Ground-truth labels remain distinct from model predictions; approved annotations are preserved in history.
              </p>
            </div>
            <button
              onClick={() => setSelectedDataset(null)}
              className="text-xs font-semibold text-[#526075] hover:text-[#1B263B]"
            >
              Close Workbench
            </button>
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            <div className="space-y-2 lg:col-span-5 max-h-96 overflow-y-auto pr-1">
              {(selectedDataset.samples || []).map((s: any) => (
                <button
                  key={s.id}
                  onClick={() => {
                    setActiveSample(s);
                    setAnnLabel(s.expected_label || 'Supported claim');
                  }}
                  className={`w-full rounded-lg border p-3 text-left text-xs transition-all ${
                    activeSample?.id === s.id
                      ? 'border-[#2E8B8B] bg-[#E6F3F3]/40'
                      : 'border-[#E7E2D8] bg-[#FCFBF8] hover:border-[#C5BDB0]'
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-bold text-[#23354D]">{s.sample_code}</span>
                    <StatusBadge label={s.expected_label} />
                  </div>
                  <p className="mt-1 line-clamp-2 text-[#1B263B]">{s.input_text}</p>
                  {s.source_document && (
                    <p className="mt-1 text-[10px] text-[#64748B]">
                      {s.source_document} {s.page_number ? `p.${s.page_number}` : ''}
                    </p>
                  )}
                </button>
              ))}
            </div>

            {activeSample && (
              <form onSubmit={handleSubmitAnnotation} className="space-y-3 lg:col-span-7">
                <div className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3.5 text-xs space-y-1.5">
                  <p className="font-bold text-[#1B263B]">Claim ({activeSample.sample_code}): {activeSample.input_text}</p>
                  {activeSample.evidence_passage && (
                    <p className="text-[#526075]"><strong>Evidence Passage:</strong> {activeSample.evidence_passage}</p>
                  )}
                  {activeSample.citation_expected && (
                    <p className="text-[#526075]"><strong>Expected Citation:</strong> {activeSample.citation_expected}</p>
                  )}
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div>
                    <label className="block text-[11px] font-semibold text-[#526075]">Ground Truth Label</label>
                    <select
                      value={annLabel}
                      onChange={(e) => setAnnLabel(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-white px-2.5 py-1.5 text-xs"
                    >
                      {LABEL_OPTIONS.map((l) => (
                        <option key={l} value={l}>{l}</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-[11px] font-semibold text-[#526075]">Lifecycle Status</label>
                    <select
                      value={annStatus}
                      onChange={(e) => setAnnStatus(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-white px-2.5 py-1.5 text-xs"
                    >
                      {STATUS_OPTIONS.map((st) => (
                        <option key={st} value={st}>{st}</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-[11px] font-semibold text-[#526075]">Severity</label>
                    <select
                      value={annSeverity}
                      onChange={(e) => setAnnSeverity(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-white px-2.5 py-1.5 text-xs"
                    >
                      <option value="Low">Low</option>
                      <option value="Medium">Medium</option>
                      <option value="High">High</option>
                      <option value="Critical">Critical</option>
                    </select>
                  </div>
                </div>

                <div className="flex flex-wrap gap-4 text-xs text-[#1B263B]">
                  <label className="flex items-center gap-1.5">
                    <input type="checkbox" checked={annExtractionBad} onChange={(e) => setAnnExtractionBad(e.target.checked)} />
                    Incorrect extraction
                  </label>
                  <label className="flex items-center gap-1.5">
                    <input type="checkbox" checked={annUnsupported} onChange={(e) => setAnnUnsupported(e.target.checked)} />
                    Unsupported claim
                  </label>
                  <label className="flex items-center gap-1.5">
                    <input type="checkbox" checked={annMissingEv} onChange={(e) => setAnnMissingEv(e.target.checked)} />
                    Missing evidence
                  </label>
                  <label className="flex items-center gap-1.5">
                    <input type="checkbox" checked={annCitationOk} onChange={(e) => setAnnCitationOk(e.target.checked)} />
                    Citation correct
                  </label>
                  <label className="flex items-center gap-1.5">
                    <input type="checkbox" checked={annAmbiguous} onChange={(e) => setAnnAmbiguous(e.target.checked)} />
                    Ambiguous
                  </label>
                </div>

                <textarea
                  rows={2}
                  value={annNotes}
                  onChange={(e) => setAnnNotes(e.target.value)}
                  placeholder="Reviewer notes..."
                  className="w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-xs"
                />

                <div className="flex items-center justify-between">
                  <span className="text-[11px] text-[#64748B]">
                    Recorded annotations for dataset: {annotations.length}
                  </span>
                  <button
                    type="submit"
                    className="rounded-lg bg-[#23354D] px-4 py-2 text-xs font-semibold text-white hover:bg-[#19273A]"
                  >
                    Submit Annotation
                  </button>
                </div>
              </form>
            )}
          </div>
        </div>
      )}

      {/* Latest Run Detailed Quality & Calibration Metrics */}
      {latestRun && (
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-base font-semibold text-[#1B263B]">
                Latest Evaluation Metrics — {latestRun.workflow_name} (n={latestRun.sample_size})
              </h3>
              <p className="text-xs text-[#526075]">
                App {latestRun.app_version || 'N/A'} &bull; Provider: {latestRun.model_provider || 'heuristic'} &bull; Prompt: {latestRun.prompt_version || 'N/A'}
              </p>
            </div>
            {latestMetrics.insufficient_sample_size && (
              <StatusBadge label={`Small sample (n=${latestRun.sample_size} < 10)`} variant="warning" />
            )}
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-6">
            {[
              { k: 'Accuracy', v: latestMetrics.accuracy },
              { k: 'Precision', v: latestMetrics.precision },
              { k: 'Recall', v: latestMetrics.recall },
              { k: 'F1 Score', v: latestMetrics.f1 },
              { k: 'Retrieval Prec', v: latestMetrics.evidence_retrieval_precision },
              { k: 'Citation Acc', v: latestMetrics.citation_accuracy },
              { k: 'Unsupported Rate', v: latestMetrics.unsupported_finding_rate },
              { k: 'Verif Coverage', v: latestMetrics.verification_coverage },
              { k: 'FPR', v: latestMetrics.false_positive_rate },
              { k: 'FNR', v: latestMetrics.false_negative_rate },
              { k: 'Brier Score', v: latestMetrics.calibration?.brier_score },
              { k: 'ECE', v: latestMetrics.calibration?.expected_calibration_error },
            ].map((m) => (
              <div key={m.k} className="rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-3">
                <p className="text-[11px] font-semibold text-[#526075]">{m.k}</p>
                <p className="mt-1 text-lg font-bold text-[#1B263B] tabular-nums">
                  {m.v !== null && m.v !== undefined ? (m.k.includes('Brier') || m.k === 'ECE' ? m.v : `${(m.v * 100).toFixed(1)}%`) : 'N/A'}
                </p>
              </div>
            ))}
          </div>
          {latestMetrics.signals_note && (
            <p className="text-[11px] text-[#64748B]">{latestMetrics.signals_note}</p>
          )}
        </div>
      )}

      {/* Run History Table */}
      <div className="overflow-hidden rounded-xl border border-[#E7E2D8] bg-white shadow-card">
        <div className="border-b border-[#E7E2D8] px-5 py-4">
          <h3 className="text-base font-semibold text-[#1B263B]">Evaluation Run History ({runs.length})</h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="bg-[#FCFBF8] text-xs font-semibold uppercase text-[#526075]">
              <tr>
                <th className="px-5 py-3">Run ID</th>
                <th className="px-5 py-3">Workflow</th>
                <th className="px-5 py-3">Domain</th>
                <th className="px-5 py-3">n</th>
                <th className="px-5 py-3">Accuracy</th>
                <th className="px-5 py-3">F1</th>
                <th className="px-5 py-3">Citation Acc</th>
                <th className="px-5 py-3">Avg Latency</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#F0ECE3]">
              {runs.map((r) => (
                <tr key={r.id}>
                  <td className="px-5 py-3 font-mono text-xs">{r.id}</td>
                  <td className="px-5 py-3 font-medium text-[#1B263B]">{r.workflow_name}</td>
                  <td className="px-5 py-3 text-xs text-[#526075]">{r.domain || 'general'}</td>
                  <td className="px-5 py-3 tabular-nums text-xs">{r.sample_size}</td>
                  <td className="px-5 py-3">
                    <StatusBadge label={`${((r.metrics?.accuracy || 0) * 100).toFixed(1)}%`} variant="success" />
                  </td>
                  <td className="px-5 py-3 tabular-nums text-xs">
                    {r.metrics?.f1 !== null && r.metrics?.f1 !== undefined ? `${(r.metrics.f1 * 100).toFixed(1)}%` : 'N/A'}
                  </td>
                  <td className="px-5 py-3 tabular-nums text-xs">
                    {r.metrics?.citation_accuracy !== null && r.metrics?.citation_accuracy !== undefined
                      ? `${(r.metrics.citation_accuracy * 100).toFixed(1)}%`
                      : 'N/A'}
                  </td>
                  <td className="px-5 py-3 tabular-nums text-xs">{r.avg_latency_ms} ms</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </motion.div>
  );
};
