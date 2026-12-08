import React, { useState } from 'react';
import {
  ShieldCheck,
  Lock,
  Mail,
  User,
  Building2,
  AlertCircle,
  Info,
  UserPlus,
  KeyRound,
  FolderCheck,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';

const GETTING_STARTED_STEPS = [
  {
    step: '1',
    title: 'Step 1 – Create Your Account',
    icon: UserPlus,
    points: [
      'Select the "Create Account" option on the authentication panel.',
      'Enter your full name, email address, password (min. 8 characters), and optional organization name.',
      'Click "Create Account & Workspace" to complete registration.',
    ],
  },
  {
    step: '2',
    title: 'Step 2 – Sign In Securely',
    icon: KeyRound,
    points: [
      'Your account is activated immediately after registration — no separate email verification step is required.',
      'When returning to TrustChain AI, keep the "Sign In" tab selected.',
      'Enter your registered email address and password to authenticate.',
    ],
  },
  {
    step: '3',
    title: 'Step 3 – Access Your Workspace',
    icon: FolderCheck,
    points: [
      'Once authenticated, you are redirected automatically to your TrustChain AI workspace.',
      'Start live audits, upload documents, and explore verification findings across your organization.',
    ],
  },
];

export const AuthPage: React.FC = () => {
  const { login, register } = useAuth();
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [email, setEmail] = useState('');
  const [fullName, setFullName] = useState('');
  const [orgName, setOrgName] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      if (mode === 'login') {
        await login(email, password);
      } else {
        await register(email, fullName, password, orgName);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Authentication failed');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#F7F5EF] px-4 py-8 sm:px-6 lg:px-8">
      <div className="grid w-full max-w-5xl grid-cols-1 items-start gap-6 lg:grid-cols-12 lg:gap-8">
        {/* Authentication Card */}
        <div className="mx-auto w-full max-w-md rounded-2xl border border-[#E7E2D8] bg-white p-6 shadow-card sm:p-8 lg:col-span-5 lg:max-w-none">
          <div className="flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-[#23354D] text-white">
              <ShieldCheck className="h-6 w-6 text-[#2E8B8B]" />
            </div>
            <div>
              <h1 className="text-xl font-bold text-[#1B263B]">TrustChain AI</h1>
              <p className="text-xs text-[#526075]">Enterprise Report Auditing &amp; Verification</p>
            </div>
          </div>

          <div className="mt-6 flex rounded-lg border border-[#E7E2D8] bg-[#FCFBF8] p-1">
            <button
              type="button"
              onClick={() => {
                setMode('login');
                setError(null);
              }}
              className={`flex-1 rounded-md py-1.5 text-xs font-semibold transition-all ${
                mode === 'login' ? 'bg-[#23354D] text-white' : 'text-[#526075]'
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              onClick={() => {
                setMode('register');
                setError(null);
              }}
              className={`flex-1 rounded-md py-1.5 text-xs font-semibold transition-all ${
                mode === 'register' ? 'bg-[#23354D] text-white' : 'text-[#526075]'
              }`}
            >
              Create Account
            </button>
          </div>

          <form onSubmit={handleSubmit} className="mt-5 space-y-4">
            {mode === 'register' && (
              <>
                <div>
                  <label className="block text-xs font-semibold text-[#526075]">Full Name</label>
                  <div className="relative mt-1">
                    <User className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                    <input
                      type="text"
                      required
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                      placeholder="Alex Rivera"
                      className="w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] py-2 pl-9 pr-3 text-sm"
                    />
                  </div>
                </div>
                <div>
                  <label className="block text-xs font-semibold text-[#526075]">
                    Organization Name (Optional)
                  </label>
                  <div className="relative mt-1">
                    <Building2 className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                    <input
                      type="text"
                      value={orgName}
                      onChange={(e) => setOrgName(e.target.value)}
                      placeholder="Leave blank to join Default Organization"
                      className="w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] py-2 pl-9 pr-3 text-sm"
                    />
                  </div>
                </div>
              </>
            )}

            <div>
              <label className="block text-xs font-semibold text-[#526075]">Email Address</label>
              <div className="relative mt-1">
                <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="auditor@organization.com"
                  className="w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] py-2 pl-9 pr-3 text-sm"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-semibold text-[#526075]">Password</label>
              <div className="relative mt-1">
                <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                <input
                  type="password"
                  required
                  minLength={8}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Minimum 8 characters"
                  className="w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] py-2 pl-9 pr-3 text-sm"
                />
              </div>
            </div>

            {error && (
              <div className="flex items-start gap-2 rounded-lg border border-[#F3CBC1] bg-[#FCECE8] p-3 text-xs text-[#A84832]">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-lg bg-[#23354D] py-2.5 text-sm font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
            >
              {submitting
                ? 'Authenticating...'
                : mode === 'login'
                ? 'Sign In to Workspace'
                : 'Create Account & Workspace'}
            </button>
          </form>
        </div>

        {/* How to Get Started Instruction Box */}
        <aside
          aria-label="How to Get Started"
          className="mx-auto w-full max-w-md rounded-2xl border border-[#E7E2D8] bg-white p-6 shadow-card sm:p-8 lg:col-span-7 lg:max-w-none"
        >
          <div className="flex items-start gap-3.5 border-b border-[#F0ECE3] pb-5">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-[#2E8B8B]/20 bg-[#E6F3F3] text-[#2E8B8B]">
              <Info className="h-5 w-5" />
            </div>
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-wider text-[#2E8B8B]">
                How to Get Started
              </p>
              <h2 className="mt-0.5 text-lg font-bold text-[#1B263B] sm:text-xl">
                New to TrustChain AI? Get Started in 3 Steps
              </h2>
            </div>
          </div>

          <ol className="mt-5 space-y-4">
            {GETTING_STARTED_STEPS.map((item) => {
              const StepIcon = item.icon;
              return (
                <li
                  key={item.step}
                  className="rounded-xl border border-[#EFEAE0] bg-[#FCFBF8] p-4 transition-colors hover:border-[#D8D1C4]"
                >
                  <div className="flex items-center gap-3">
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-[#23354D] text-xs font-bold text-white">
                      {item.step}
                    </span>
                    <StepIcon className="h-4 w-4 shrink-0 text-[#2E8B8B]" />
                    <h3 className="text-sm font-semibold text-[#1B263B]">{item.title}</h3>
                  </div>
                  <ul className="mt-2.5 space-y-1.5 pl-9 text-xs leading-relaxed text-[#526075] list-disc">
                    {item.points.map((pt) => (
                      <li key={pt}>{pt}</li>
                    ))}
                  </ul>
                </li>
              );
            })}
          </ol>

          <div className="mt-5 flex items-center gap-2 border-t border-[#F0ECE3] pt-4 text-xs text-[#526075]">
            <ShieldCheck className="h-4 w-4 shrink-0 text-[#2E8B8B]" />
            <p>Already have an account? Simply sign in using your registered credentials.</p>
          </div>
        </aside>
      </div>
    </div>
  );
};
