import React, { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  UploadCloud,
  FileText,
  X,
  ArrowRight,
  ShieldCheck,
  AlertCircle,
  CheckCircle2,
  Layers,
  Sliders,
} from 'lucide-react';
import { api } from '../services/api';

const ACCEPTED_EXTS = ['pdf', 'docx', 'txt', 'png', 'jpg', 'jpeg'];
const MAX_SIZE_MB = 25;

const DOMAIN_OPTIONS = [
  { key: 'auto', label: 'Auto-Classify Domain (Recommended)' },
  { key: 'financial', label: 'Financial Documents' },
  { key: 'legal_compliance', label: 'Legal & Compliance' },
  { key: 'scientific_research', label: 'Scientific Research' },
  { key: 'business_operations', label: 'Business Operations' },
  { key: 'technical_engineering', label: 'Technical Engineering' },
];

const MODE_OPTIONS = [
  {
    key: 'single_audit',
    title: 'Standard Live Audit',
    desc: '8-stage real-time SSE audit pipeline for single-document verification.',
  },
  {
    key: 'assisted',
    title: 'Multi-Doc Investigation (Assisted)',
    desc: 'Cross-document contradiction analysis + domain engines + human-approved plan.',
  },
  {
    key: 'autonomous',
    title: 'Multi-Agent Orchestrated',
    desc: 'Full specialist agent DAG + adversarial verification + disagreement tracking.',
  },
];

export const NewAuditPage: React.FC = () => {
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement | null>(null);

  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [investigationName, setInvestigationName] = useState('');
  const [selectedDomain, setSelectedDomain] = useState('auto');
  const [mode, setMode] = useState('single_audit');
  const [showReview, setShowReview] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);

  const validateAndAddFiles = (files: FileList | File[]) => {
    setError(null);
    const next: File[] = [];
    for (const file of Array.from(files)) {
      const ext = file.name.split('.').pop()?.toLowerCase() || '';
      if (!ACCEPTED_EXTS.includes(ext)) {
        setError(`Unsupported file type ".${ext}". Allowed: PDF, DOCX, TXT, PNG, JPG, JPEG.`);
        return;
      }
      if (file.size === 0) {
        setError(`"${file.name}" is empty.`);
        return;
      }
      if (file.size > MAX_SIZE_MB * 1024 * 1024) {
        setError(`"${file.name}" exceeds the ${MAX_SIZE_MB} MB limit.`);
        return;
      }
      next.push(file);
    }
    setSelectedFiles((prev) => {
      const combined = [...prev, ...next];
      if (combined.length > 1 && mode === 'single_audit') {
        setMode('assisted');
      }
      return combined;
    });
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragActive(false);
    if (e.dataTransfer.files?.length) {
      validateAndAddFiles(e.dataTransfer.files);
    }
  };

  const handleLaunch = async () => {
    if (selectedFiles.length === 0 || uploading) return;
    setError(null);
    setUploading(true);
    setUploadProgress(0);

    try {
      if (selectedFiles.length === 1 && mode === 'single_audit') {
        const created = await api.uploadReport(selectedFiles[0], (pct) => setUploadProgress(pct));
        if (selectedDomain !== 'auto') {
          await fetch(`/api/documents/${created.id}/classify-domain`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ selected_domains: [selectedDomain], confirmed_by_user: true }),
          }).catch(() => undefined);
        }
        await api.startAudit(created.id);
        navigate(`/audits/${created.id}/investigate`);
        return;
      }

      // Multi-document or orchestrated investigation flow
      const invTitle =
        investigationName.trim() ||
        (selectedFiles.length === 1
          ? `Investigation: ${selectedFiles[0].name}`
          : `Multi-Doc Investigation (${selectedFiles.length} files)`);

      const invRes = await fetch('/api/investigations', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: invTitle,
          description: `Domain: ${selectedDomain} | Mode: ${mode}`,
        }),
      });
      if (!invRes.ok) {
        const err = await invRes.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to create investigation');
      }
      const inv = await invRes.json();

      for (let i = 0; i < selectedFiles.length; i += 1) {
        const fd = new FormData();
        fd.append('file', selectedFiles[i]);
        fd.append('document_role', i === 0 ? 'Primary Report' : 'Supporting Document');
        const upRes = await fetch(`/api/investigations/${inv.id}/documents`, {
          method: 'POST',
          body: fd,
        });
        if (!upRes.ok) {
          const err = await upRes.json().catch(() => ({}));
          throw new Error(err.detail || `Failed to upload ${selectedFiles[i].name}`);
        }
        const docLink = await upRes.json();
        if (selectedDomain !== 'auto' && docLink?.audit_id) {
          await fetch(`/api/documents/${docLink.audit_id}/classify-domain`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ selected_domains: [selectedDomain], confirmed_by_user: true }),
          }).catch(() => undefined);
        }
        setUploadProgress(Math.round(((i + 1) / selectedFiles.length) * 100));
      }

      await fetch(`/api/investigations/${inv.id}/analyze`, { method: 'POST' });

      if (mode === 'autonomous') {
        await fetch(`/api/orchestrator/investigations/${inv.id}/plan`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            mode: 'autonomous',
            domains: selectedDomain === 'auto' ? null : [selectedDomain],
          }),
        });
      }

      navigate(`/investigations/${inv.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start investigation');
      setUploading(false);
    }
  };

  const formatBytes = (bytes: number) => {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="mx-auto max-w-4xl space-y-6"
    >
      <div>
        <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
          Guided Investigation Setup
        </p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
          Start a New Audit or Multi-Document Investigation
        </h1>
        <p className="mt-1.5 text-sm text-[#526075]">
          Upload one or multiple reports, choose domain &amp; investigation mode, review your configuration, and watch live SSE verification.
        </p>
      </div>

      {/* Dropzone Card */}
      <div className="rounded-xl border border-[#E7E2D8] bg-white p-6 shadow-card space-y-5">
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragActive(true);
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={handleDrop}
          onClick={() => !uploading && inputRef.current?.click()}
          className={`cursor-pointer rounded-xl border-2 border-dashed p-8 text-center transition-all ${
            dragActive
              ? 'border-[#2E8B8B] bg-[#E6F3F3]/40'
              : 'border-[#D8D1C4] bg-[#FCFBF8] hover:border-[#4A6FA5] hover:bg-[#F5F7FA]'
          }`}
        >
          <input
            ref={inputRef}
            type="file"
            multiple
            accept=".pdf,.docx,.txt,.png,.jpg,.jpeg"
            className="hidden"
            onChange={(e) => {
              if (e.target.files?.length) validateAndAddFiles(e.target.files);
              e.target.value = '';
            }}
          />
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-[#EAF1F8] text-[#4A6FA5]">
            <UploadCloud className="h-6 w-6" />
          </div>
          <h3 className="mt-3 text-base font-semibold text-[#1B263B]">
            Drag and drop one or multiple documents, or{' '}
            <span className="text-[#4A6FA5] underline">browse files</span>
          </h3>
          <p className="mt-1 text-xs text-[#526075]">
            Supported: <span className="font-semibold">PDF, DOCX, TXT, PNG, JPG</span> (OCR-ready) &bull; Max {MAX_SIZE_MB} MB per file
          </p>
        </div>

        {/* Selected Files List */}
        {selectedFiles.length > 0 && (
          <div className="space-y-2">
            <p className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
              Documents Queued ({selectedFiles.length})
            </p>
            {selectedFiles.map((file, idx) => (
              <div
                key={`${file.name}-${idx}`}
                className="flex items-center justify-between gap-4 rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] px-4 py-3"
              >
                <div className="flex min-w-0 items-center gap-3">
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#23354D] text-white">
                    <FileText className="h-4 w-4" />
                  </div>
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-[#1B263B]">{file.name}</p>
                    <p className="text-xs text-[#526075]">
                      {file.name.split('.').pop()?.toUpperCase()} &bull; {formatBytes(file.size)} &bull;{' '}
                      {idx === 0 ? 'Primary Report' : 'Supporting Document'}
                    </p>
                  </div>
                </div>
                {!uploading && (
                  <button
                    onClick={() => setSelectedFiles((prev) => prev.filter((_, i) => i !== idx))}
                    className="rounded-lg p-1.5 text-[#64748B] hover:bg-white hover:text-[#C8644B]"
                    aria-label="Remove file"
                  >
                    <X className="h-4 w-4" />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}

        {/* Domain & Investigation Mode Configuration */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 border-t border-[#F0ECE3] pt-4">
          <div>
            <label className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[#526075]">
              <Layers className="h-3.5 w-3.5 text-[#2E8B8B]" /> Document Domain
            </label>
            <select
              value={selectedDomain}
              onChange={(e) => setSelectedDomain(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
            >
              {DOMAIN_OPTIONS.map((d) => (
                <option key={d.key} value={d.key}>
                  {d.label}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[#526075]">
              <Sliders className="h-3.5 w-3.5 text-[#4A6FA5]" /> Workspace Title (Multi-Doc / Orchestrated)
            </label>
            <input
              type="text"
              value={investigationName}
              onChange={(e) => setInvestigationName(e.target.value)}
              placeholder="Optional investigation name..."
              className="mt-1.5 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
            />
          </div>
        </div>

        <div>
          <label className="block text-xs font-semibold uppercase tracking-wider text-[#526075]">
            Investigation Mode
          </label>
          <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-3">
            {MODE_OPTIONS.map((m) => {
              const disabled = m.key === 'single_audit' && selectedFiles.length > 1;
              const active = mode === m.key;
              return (
                <button
                  type="button"
                  key={m.key}
                  disabled={disabled}
                  onClick={() => setMode(m.key)}
                  className={`rounded-xl border p-3.5 text-left transition-all ${
                    active
                      ? 'border-[#2E8B8B] bg-[#E6F3F3]/40 ring-1 ring-[#2E8B8B]/40'
                      : 'border-[#E7E2D8] bg-[#FCFBF8] hover:border-[#C5BDB0]'
                  } ${disabled ? 'opacity-45 cursor-not-allowed' : ''}`}
                >
                  <p className="text-xs font-bold text-[#1B263B]">{m.title}</p>
                  <p className="mt-1 text-[11px] leading-snug text-[#526075]">{m.desc}</p>
                </button>
              );
            })}
          </div>
        </div>

        {showReview && selectedFiles.length > 0 && (
          <div className="rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] p-4 text-xs text-[#1B263B] space-y-1">
            <p className="font-bold text-[#23354D]">Configuration Review</p>
            <p>Files: <strong>{selectedFiles.map((f) => f.name).join(', ')}</strong></p>
            <p>Domain Classification: <strong>{DOMAIN_OPTIONS.find((d) => d.key === selectedDomain)?.label}</strong></p>
            <p>Execution Mode: <strong>{MODE_OPTIONS.find((m) => m.key === mode)?.title}</strong></p>
            <p className="text-[#526075]">Note: All findings will remain evidence-relative and require human judgment before sign-off.</p>
          </div>
        )}

        {uploading && (
          <div className="space-y-1.5">
            <div className="flex justify-between text-xs font-medium text-[#4A6FA5]">
              <span>Uploading &amp; initializing pipeline...</span>
              <span className="tabular-nums">{uploadProgress}%</span>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-[#DCE5EE]">
              <div
                className="h-full rounded-full bg-[#2E8B8B] transition-all duration-200"
                style={{ width: `${uploadProgress}%` }}
              />
            </div>
          </div>
        )}

        {error && (
          <div className="flex items-start gap-2.5 rounded-lg border border-[#F3CBC1] bg-[#FCECE8] p-3.5 text-sm text-[#A84832]">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#F0ECE3] pt-4">
          <div className="flex items-center gap-2 text-xs text-[#526075]">
            <ShieldCheck className="h-4 w-4 text-[#3A8E6B]" />
            <span>Magic-byte validation, SHA-256 hashing &amp; SSE live tracking</span>
          </div>
          <div className="flex items-center gap-2.5">
            {selectedFiles.length > 0 && !uploading && (
              <button
                type="button"
                onClick={() => setShowReview((v) => !v)}
                className="rounded-lg border border-[#D8D1C4] bg-white px-3.5 py-2 text-xs font-semibold text-[#1B263B] hover:bg-[#FCFBF8]"
              >
                {showReview ? 'Hide Summary' : 'Review Config'}
              </button>
            )}
            <button
              disabled={selectedFiles.length === 0 || uploading}
              onClick={handleLaunch}
              className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition-all hover:bg-[#19273A] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {uploading ? 'Starting...' : 'Start Live Investigation'}
              <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </div>
      </div>

      {/* Pipeline Preview Info */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        {[
          {
            title: '1. Document Intelligence',
            desc: 'Extracts page-referenced text, tables, OCR fallback, and structured chunks.',
          },
          {
            title: '2. Evidence & NLI Verification',
            desc: 'Separates retrieval relevance from NLI entailment/contradiction verification.',
          },
          {
            title: '3. Contradictions & Gaps',
            desc: 'Flags cross-page conflicts, unsupported assertions, and missing documentation.',
          },
        ].map((item) => (
          <div key={item.title} className="rounded-xl border border-[#E7E2D8] bg-[#FCFBF8] p-4">
            <div className="flex items-center gap-2 text-xs font-semibold text-[#23354D]">
              <CheckCircle2 className="h-4 w-4 text-[#2E8B8B]" />
              {item.title}
            </div>
            <p className="mt-1.5 text-xs text-[#526075]">{item.desc}</p>
          </div>
        ))}
      </div>
    </motion.div>
  );
};
