import React, { useState } from 'react';
import { ShieldCheck, Lock, Mail, User, Building2, AlertCircle } from 'lucide-react';
import { useAuth } from '../context/AuthContext';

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
    <div className="flex min-h-screen items-center justify-center bg-[#F7F5EF] p-4">
      <div className="w-full max-w-md rounded-2xl border border-[#E7E2D8] bg-white p-8 shadow-card">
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
    </div>
  );
};
