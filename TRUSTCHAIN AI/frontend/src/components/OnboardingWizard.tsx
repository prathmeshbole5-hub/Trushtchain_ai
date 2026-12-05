import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import { useAuth } from '../context/AuthContext';
import { invalidateApiCache } from '../services/apiBase';
import {
  ShieldCheck,
  FileSearch,
  Layers,
  CheckCircle2,
  AlertTriangle,
  Users,
  Rocket,
  X,
  ArrowRight,
  ArrowLeft,
} from 'lucide-react';

interface OnboardingWizardProps {
  initialStep?: number;
  onClose: () => void;
  onComplete: () => void;
  onSkip: () => void;
}

const STEPS = [
  {
    title: 'Welcome to TrustChain AI',
    subtitle: 'Evidence-relative document auditing & verification',
    icon: ShieldCheck,
    body: 'TrustChain AI audits complex financial, legal, scientific, operational, and technical documents. Every finding stays traceable to exact page citations and never invents unsupported facts.',
    highlights: [
      'Deterministic + AI-assisted claim extraction and verification',
      'Tamper-evident SHA-256 audit trails and organization isolation',
      'Explicit separation between AI output and human verification',
    ],
  },
  {
    title: 'Document Auditing Workflow',
    subtitle: '8 transparent pipeline stages streamed in real time',
    icon: FileSearch,
    body: 'Upload PDF, DOCX, TXT, or scanned images. TrustChain extracts page-aware chunks, identifies auditable claims, retrieves supporting or contradicting evidence, and checks for documentation gaps.',
    highlights: [
      'Real-time Server-Sent Events (SSE) progress with replay recovery',
      'Cross-document contradiction and version comparison support',
      '15-section PDF, JSON, and CSV deliverable exports',
    ],
  },
  {
    title: 'Five Supported Domains',
    subtitle: 'Domain-specific verification engines',
    icon: Layers,
    body: 'Documents are automatically classified across five specialized domains so the right deterministic and verification checks are applied:',
    highlights: [
      'Financial: arithmetic checks, budget variance, ledger reconciliation',
      'Legal & Compliance: contract clauses, obligations, governing law',
      'Scientific Research: sample sizes, statistical results, DOI citations',
      'Business Operations & Technical Engineering: KPIs, SLAs, architecture & security specs',
    ],
  },
  {
    title: 'Evidence Verification & Provenance',
    subtitle: 'Relevance is never confused with truth',
    icon: CheckCircle2,
    body: 'Every retrieved passage separates topical similarity (TF-IDF + semantic score) from verification outcome (NLI entailment/contradiction, arithmetic check, or external source check).',
    highlights: [
      'High similarity alone never marks a claim as supported',
      'Each evidence item exposes source, page reference, method, and limitations',
      'Adversarial verification challenges specialist agent findings',
    ],
  },
  {
    title: 'Results, Uncertainty & Limitations',
    subtitle: 'Honest reporting without arbitrary trust scores',
    icon: AlertTriangle,
    body: 'TrustChain AI surfaces insufficient evidence, contradictions, missing information, and agent disagreements explicitly rather than hiding uncertainty inside a single opaque number.',
    highlights: [
      'AI-generated vs evidence-supported vs human-confirmed statuses stay separate',
      'Multi-agent agreement never auto-verifies an unsupported finding',
      'Uncertainty and limitations remain visible in all executive PDF reports',
    ],
  },
  {
    title: 'Human Review & Sign-Off',
    subtitle: 'Role-based oversight for high-stakes decisions',
    icon: Users,
    body: 'Reviewers and Organization Admins can inspect claim provenance, override risk categories with rationale, resolve agent disagreements, and record formal investigation approvals.',
    highlights: [
      'Pending -> In Review -> Annotated -> Approved annotation lifecycle',
      'Full attribution of who reviewed, overrode, or approved each item',
      'Feedback loop feeds real calibration and Evaluation Lab metrics',
    ],
  },
  {
    title: 'Create Your First Investigation',
    subtitle: 'Ready to launch an audit or run the guided demo',
    icon: Rocket,
    body: 'Start by uploading one or more documents in New Audit, or explore the Launch Readiness & Demo page to run an end-to-end synthetic verification walkthrough.',
    highlights: [
      'Upload single or multiple documents with domain selection',
      'Choose Standard Audit, Assisted Orchestration, or Autonomous mode',
      'You can reopen this Product Tour anytime from the sidebar',
    ],
  },
];

export const OnboardingWizard: React.FC<OnboardingWizardProps> = ({
  initialStep = 0,
  onClose,
  onComplete,
  onSkip,
}) => {
  const navigate = useNavigate();
  const { markOnboardingState } = useAuth();
  const [step, setStep] = useState(Math.min(Math.max(initialStep, 0), STEPS.length - 1));
  const [saving, setSaving] = useState(false);

  const current = STEPS[step];
  const Icon = current.icon;

  const persistProgress = async (nextStep: number, completed?: boolean, skipped?: boolean) => {
    setSaving(true);
    try {
      const res = await fetch('/api/onboarding/progress', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ step: nextStep, completed, skipped }),
      });
      if (res.ok) {
        const data = await res.json().catch(() => null);
        invalidateApiCache('/api/onboarding/status');
        invalidateApiCache('/api/auth/me');
        markOnboardingState({
          onboarding_step: data?.onboarding_step ?? nextStep,
          onboarding_completed: data?.onboarding_completed ?? (completed ?? undefined),
          onboarding_skipped: data?.onboarding_skipped ?? (skipped ?? undefined),
        });
      }
    } catch {
      // Non-blocking UI persistence fallback when offline
    } finally {
      setSaving(false);
    }
  };

  const handleNext = async () => {
    if (step < STEPS.length - 1) {
      const nxt = step + 1;
      setStep(nxt);
      await persistProgress(nxt);
    } else {
      await persistProgress(STEPS.length - 1, true, false);
      onComplete();
    }
  };

  const handleSkip = async () => {
    await persistProgress(step, false, true);
    onSkip();
  };

  const handleStartFirst = async () => {
    await persistProgress(STEPS.length - 1, true, false);
    onComplete();
    navigate('/new-audit');
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[#1B263B]/55 p-4 backdrop-blur-[2px]">
      <motion.div
        initial={{ opacity: 0, scale: 0.97, y: 8 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        className="w-full max-w-2xl overflow-hidden rounded-2xl border border-[#E7E2D8] bg-white shadow-xl"
      >
        <div className="flex items-center justify-between border-b border-[#E7E2D8] bg-[#23354D] px-6 py-4 text-white">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[#2E8B8B]">
              <Icon className="h-5 w-5 text-white" />
            </div>
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-wider text-[#9BB0C9]">
                Product Onboarding &bull; Step {step + 1} of {STEPS.length}
              </p>
              <h2 className="text-base font-bold text-white">{current.title}</h2>
            </div>
          </div>
          <button
            onClick={onClose}
            aria-label="Close onboarding"
            className="rounded-lg p-1.5 text-white/70 hover:bg-white/10 hover:text-white"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="p-6 space-y-5">
          {/* Progress indicator */}
          <div className="flex gap-1.5">
            {STEPS.map((s, idx) => (
              <button
                key={s.title}
                onClick={() => setStep(idx)}
                className={`h-1.5 flex-1 rounded-full transition-colors ${
                  idx <= step ? 'bg-[#2E8B8B]' : 'bg-[#E7E2D8]'
                }`}
                aria-label={`Go to step ${idx + 1}`}
              />
            ))}
          </div>

          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
              {current.subtitle}
            </p>
            <p className="mt-2 text-sm leading-relaxed text-[#1B263B]">{current.body}</p>
          </div>

          <ul className="space-y-2 rounded-xl border border-[#E7E2D8] bg-[#FCFBF8] p-4">
            {current.highlights.map((item) => (
              <li key={item} className="flex items-start gap-2.5 text-xs text-[#334155]">
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#3A8E6B]" />
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#E7E2D8] bg-[#F7F5EF] px-6 py-4">
          <button
            onClick={handleSkip}
            disabled={saving}
            className="text-xs font-semibold text-[#526075] hover:text-[#1B263B]"
          >
            Skip onboarding
          </button>
          <div className="flex items-center gap-2.5">
            {step > 0 && (
              <button
                onClick={() => setStep(step - 1)}
                className="inline-flex items-center gap-1 rounded-lg border border-[#D8D1C4] bg-white px-3.5 py-2 text-xs font-semibold text-[#1B263B] hover:bg-[#FCFBF8]"
              >
                <ArrowLeft className="h-3.5 w-3.5" /> Back
              </button>
            )}
            {step === STEPS.length - 1 ? (
              <>
                <button
                  onClick={handleNext}
                  disabled={saving}
                  className="rounded-lg border border-[#D8D1C4] bg-white px-4 py-2 text-xs font-semibold text-[#1B263B] hover:bg-[#FCFBF8]"
                >
                  Finish
                </button>
                <button
                  onClick={handleStartFirst}
                  disabled={saving}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#23354D] px-4 py-2 text-xs font-semibold text-white hover:bg-[#19273A]"
                >
                  Create First Investigation <ArrowRight className="h-3.5 w-3.5" />
                </button>
              </>
            ) : (
              <button
                onClick={handleNext}
                disabled={saving}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#23354D] px-4 py-2 text-xs font-semibold text-white hover:bg-[#19273A]"
              >
                Next <ArrowRight className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        </div>
      </motion.div>
    </div>
  );
};
