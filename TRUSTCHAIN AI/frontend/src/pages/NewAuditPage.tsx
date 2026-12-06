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

const STANDARD_MODE = {
  title: 'Standard Live Audit',
  desc: '8-stage real-time SSE audit pipeline for single-document verification.',
};

export const NewAuditPage: React.FC = () => {
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement | null>(null);

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [selectedDomain, setSelectedDomain] = useState('auto');
  const [showReview, setShowReview] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [launchStatus, setLaunchStatus] = useState('Uploading & initializing pipeline...');

  const validateAndSelectFile = (files: FileList | File[]) => {
    setError(null);
    const list = Array.from(files);
    if (list.length === 0) return;
    if (list.length > 1) {
      setError('Standard Live Audit verifies one document at a time. Please select a single file.');
      return;
    }

    const file = list[0];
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
    setSelectedFile(file);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragActive(false);
    if (e.dataTransfer.files?.length) {
      validateAndSelectFile(e.dataTransfer.files);
    }
  };

  const handleLaunch = async () => {
    if (!selectedFile || uploading) return;
    setError(null);
    setUploading(true);
    setUploadProgress(0);
    setLaunchStatus(`Uploading ${selectedFile.name}...`);

    try {
      const created = await api.uploadReport(selectedFile, (pct) => setUploadProgress(pct));
      if (selectedDomain !== 'auto') {
        await fetch(`/api/documents/${created.id}/classify-domain`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ selected_domains: [selectedDomain], confirmed_by_user: true }),
        }).catch(() => undefined);
      }
      setLaunchStatus('Starting 8-stage SSE live audit...');
      await api.startAudit(created.id);
      navigate(`/audits/${created.id}/investigate`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start audit');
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
          Guided Audit Setup
        </p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
          Start a New Live Audit
        </h1>
        <p className="mt-1.5 text-sm text-[#526075]">
          Upload a report, choose the document domain, review your configuration, and watch live 8-stage SSE verification.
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
            accept=".pdf,.docx,.txt,.png,.jpg,.jpeg"
            className="hidden"
            onChange={(e) => {
              if (e.target.files?.length) validateAndSelectFile(e.target.files);
              e.target.value = '';
            }}
          />
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-[#EAF1F8] text-[#4A6FA5]">
            <UploadCloud className="h-6 w-6" />
          </div>
          <h3 className="mt-3 text-base font-semibold text-[#1B263B]">
            Drag and drop a document, or{' '}
            <span className="text-[#4A6FA5] underline">browse files</span>
          </h3>
          <p className="mt-1 text-xs text-[#526075]">
            Supported: <span className="font-semibold">PDF, DOCX, TXT, PNG, JPG</span> (OCR-ready) &bull; Max {MAX_SIZE_MB} MB per file
          </p>
        </div>

        {/* Selected File Preview */}
        {selectedFile && (
          <div className="space-y-2">
            <p className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
              Document Queued
            </p>
            <div className="flex items-center justify-between gap-4 rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] px-4 py-3">
              <div className="flex min-w-0 items-center gap-3">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#23354D] text-white">
                  <FileText className="h-4 w-4" />
                </div>
                <div className="min-w-0">
                  <p className="truncate text-sm font-semibold text-[#1B263B]">{selectedFile.name}</p>
                  <p className="text-xs text-[#526075]">
                    {selectedFile.name.split('.').pop()?.toUpperCase()} &bull; {formatBytes(selectedFile.size)} &bull; Primary Report
                  </p>
                </div>
              </div>
              {!uploading && (
                <button
                  type="button"
                  onClick={() => setSelectedFile(null)}
                  className="rounded-lg p-1.5 text-[#64748B] hover:bg-white hover:text-[#C8644B]"
                  aria-label="Remove file"
                >
                  <X className="h-4 w-4" />
                </button>
              )}
            </div>
          </div>
        )}

        {/* Domain Classification */}
        <div className="border-t border-[#F0ECE3] pt-4">
          <label
            htmlFor="document-domain-select"
            className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[#526075]"
          >
            <Layers className="h-3.5 w-3.5 text-[#2E8B8B]" /> Document Domain
          </label>
          <select
            id="document-domain-select"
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

        {/* Investigation Mode */}
        <div>
          <label className="block text-xs font-semibold uppercase tracking-wider text-[#526075]">
            Investigation Mode
          </label>
          <div className="mt-2 rounded-xl border border-[#2E8B8B] bg-[#E6F3F3]/40 p-4 ring-1 ring-[#2E8B8B]/40">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-sm font-bold text-[#1B263B]">{STANDARD_MODE.title}</p>
              <span className="inline-flex items-center gap-1 rounded-full bg-white/80 px-2.5 py-0.5 text-[11px] font-semibold text-[#2E8B8B] border border-[#2E8B8B]/25">
                Active Pipeline
              </span>
            </div>
            <p className="mt-1 text-xs leading-relaxed text-[#526075]">{STANDARD_MODE.desc}</p>
          </div>
        </div>

        {showReview && selectedFile && (
          <div className="rounded-xl border border-[#DCE5EE] bg-[#F7FAFC] p-4 text-xs text-[#1B263B] space-y-1">
            <p className="font-bold text-[#23354D]">Configuration Review</p>
            <p>File: <strong>{selectedFile.name}</strong></p>
            <p>Domain Classification: <strong>{DOMAIN_OPTIONS.find((d) => d.key === selectedDomain)?.label}</strong></p>
            <p>Execution Mode: <strong>{STANDARD_MODE.title}</strong></p>
            <p className="text-[#526075]">Note: All findings will remain evidence-relative and require human judgment before sign-off.</p>
          </div>
        )}

        {uploading && (
          <div className="space-y-1.5">
            <div className="flex justify-between text-xs font-medium text-[#4A6FA5]">
              <span>{launchStatus}</span>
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
            {selectedFile && !uploading && (
              <button
                type="button"
                onClick={() => setShowReview((v) => !v)}
                className="rounded-lg border border-[#D8D1C4] bg-white px-3.5 py-2 text-xs font-semibold text-[#1B263B] hover:bg-[#FCFBF8]"
              >
                {showReview ? 'Hide Summary' : 'Review Config'}
              </button>
            )}
            <button
              type="button"
              disabled={!selectedFile || uploading}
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
