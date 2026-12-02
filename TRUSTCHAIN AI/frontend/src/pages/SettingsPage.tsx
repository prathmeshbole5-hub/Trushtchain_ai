import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { Cpu, KeyRound, CheckCircle2, Info, Plug, RefreshCw, Unplug } from 'lucide-react';
import { api } from '../services/api';
import { ProviderStatus } from '../types/audit';
import { StatusBadge } from '../components/StatusBadge';

export const SettingsPage: React.FC = () => {
  const [status, setStatus] = useState<ProviderStatus | null>(null);
  const [provider, setProvider] = useState('auto');
  const [openaiKey, setOpenaiKey] = useState('');
  const [geminiKey, setGeminiKey] = useState('');
  const [anthropicKey, setAnthropicKey] = useState('');
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [connectors, setConnectors] = useState<any[]>([]);
  const [connMsg, setConnMsg] = useState<string | null>(null);

  const loadConnectors = async () => {
    const res = await fetch('/api/connectors');
    if (res.ok) setConnectors(await res.json());
  };

  useEffect(() => {
    api.getProviderStatus().then((res) => {
      setStatus(res);
      setProvider(res.configured_provider || 'auto');
    });
    loadConnectors();
  }, []);

  const handleInitConnector = async (connectorType: string) => {
    setConnMsg(null);
    const res = await fetch('/api/connectors/configure', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ connector_type: connectorType }),
    });
    const body = await res.json().catch(() => ({}));
    setConnMsg(res.ok ? `Connector '${connectorType}' registered (status: ${body.status}).` : (body.detail || 'Update failed'));
    await loadConnectors();
  };

  const handleDisconnectConnector = async (connectorId: string) => {
    setConnMsg(null);
    const res = await fetch(`/api/connectors/${connectorId}/disconnect`, { method: 'POST' });
    if (res.ok) setConnMsg('Connector disconnected and credentials revoked.');
    await loadConnectors();
  };

  const handleSyncConnector = async (connectorId: string) => {
    setConnMsg(null);
    const res = await fetch(`/api/connectors/${connectorId}/sync`, { method: 'POST' });
    const body = await res.json().catch(() => ({}));
    setConnMsg(body.error || (body.synced ? 'Sync completed.' : 'Sync skipped.'));
    await loadConnectors();
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setSavedMsg(null);
    try {
      const updated = await api.updateProvider({
        llm_provider: provider,
        ...(openaiKey ? { openai_api_key: openaiKey } : {}),
        ...(geminiKey ? { gemini_api_key: geminiKey } : {}),
        ...(anthropicKey ? { anthropic_api_key: anthropicKey } : {}),
      });
      setStatus(updated);
      setOpenaiKey('');
      setGeminiKey('');
      setAnthropicKey('');
      setSavedMsg('Provider settings updated for this runtime session.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="mx-auto max-w-3xl space-y-6"
    >
      <div>
        <p className="text-xs font-semibold uppercase tracking-wider text-[#526075]">
          Platform Configuration
        </p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B]">Settings</h1>
        <p className="mt-1 text-sm text-[#526075]">
          Manage TrustChain AI’s LLM provider abstraction and inspect active analysis mode.
        </p>
      </div>

      {/* Current Mode Status */}
      {status && (
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-[#EAF1F8] text-[#4A6FA5]">
                <Cpu className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-base font-semibold text-[#1B263B]">Active Analysis Engine</h2>
                <p className="text-xs text-[#526075]">{status.note}</p>
              </div>
            </div>
            <StatusBadge
              label={status.ai_available ? `AI: ${status.active_mode.toUpperCase()}` : 'Heuristic Fallback'}
              variant={status.ai_available ? 'success' : 'warning'}
              size="md"
            />
          </div>
        </div>
      )}

      {/* Runtime Provider Form */}
      <form
        onSubmit={handleSave}
        className="rounded-xl border border-[#E7E2D8] bg-white p-6 shadow-card space-y-5"
      >
        <div className="flex items-center gap-2 text-base font-semibold text-[#1B263B]">
          <KeyRound className="h-4 w-4 text-[#2E8B8B]" />
          <span>LLM Provider Configuration</span>
        </div>

        <div>
          <label className="block text-xs font-semibold uppercase tracking-wider text-[#526075]">
            Preferred Provider
          </label>
          <select
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
            className="mt-1.5 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
          >
            <option value="auto">Auto-detect configured API key</option>
            <option value="openai">OpenAI</option>
            <option value="gemini">Google Gemini</option>
            <option value="anthropic">Anthropic Claude</option>
            <option value="heuristic">Heuristic / Rule-Based Fallback Only</option>
          </select>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div>
            <label className="block text-xs font-semibold text-[#526075]">
              OpenAI Key {status?.has_openai_key && '(Configured)'}
            </label>
            <input
              type="password"
              value={openaiKey}
              onChange={(e) => setOpenaiKey(e.target.value)}
              placeholder="sk-..."
              className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-semibold text-[#526075]">
              Gemini Key {status?.has_gemini_key && '(Configured)'}
            </label>
            <input
              type="password"
              value={geminiKey}
              onChange={(e) => setGeminiKey(e.target.value)}
              placeholder="AIza..."
              className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-semibold text-[#526075]">
              Anthropic Key {status?.has_anthropic_key && '(Configured)'}
            </label>
            <input
              type="password"
              value={anthropicKey}
              onChange={(e) => setAnthropicKey(e.target.value)}
              placeholder="sk-ant-..."
              className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm"
            />
          </div>
        </div>

        <div className="flex items-start gap-2 rounded-lg bg-[#FCFBF8] p-3 text-xs text-[#526075]">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#4A6FA5]" />
          <span>
            Keys entered here are stored in backend memory for the current session only. For persistent configuration, set{' '}
            <code className="font-mono text-[#1B263B]">OPENAI_API_KEY</code>,{' '}
            <code className="font-mono text-[#1B263B]">GEMINI_API_KEY</code>, or{' '}
            <code className="font-mono text-[#1B263B]">ANTHROPIC_API_KEY</code> in{' '}
            <code className="font-mono text-[#1B263B]">backend/.env</code>.
          </span>
        </div>

        {savedMsg && (
          <div className="flex items-center gap-2 rounded-lg border border-[#C6E5D6] bg-[#E7F4EE] p-3 text-xs font-medium text-[#286B4F]">
            <CheckCircle2 className="h-4 w-4" />
            {savedMsg}
          </div>
        )}

        <div className="flex justify-end">
          <button
            type="submit"
            disabled={saving}
            className="rounded-lg bg-[#23354D] px-4 py-2 text-sm font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
          >
            {saving ? 'Saving...' : 'Save Configuration'}
          </button>
        </div>
      </form>

      {/* Organization Integration Connectors */}
      <div className="rounded-xl border border-[#E7E2D8] bg-white p-6 shadow-card space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-base font-semibold text-[#1B263B]">
            <Plug className="h-4 w-4 text-[#2E8B8B]" />
            <span>External Document Connectors</span>
          </div>
          <span className="text-[11px] text-[#526075]">Organization-scoped &bull; Encrypted credential vault</span>
        </div>

        {connMsg && (
          <div className="rounded-lg border border-[#DCE5EE] bg-[#F7FAFC] p-3 text-xs text-[#355A8A]">
            {connMsg}
          </div>
        )}

        <div className="space-y-3">
          {connectors.map((c) => (
            <div
              key={c.connector_type}
              className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#E7E2D8] bg-[#FCFBF8] p-4"
            >
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-bold text-[#1B263B]">{c.display_name}</span>
                  <StatusBadge
                    label={c.status}
                    variant={c.status === 'Connected' ? 'success' : c.status === 'Error' ? 'danger' : 'warning'}
                  />
                </div>
                <p className="text-xs text-[#526075]">{c.description}</p>
                <p className="text-[11px] text-[#64748B]">
                  Scopes: {(c.scopes || []).join(', ')} &bull; Env OAuth configured: {c.oauth_env_configured ? 'Yes' : 'No'}
                </p>
                {c.last_error && <p className="text-[11px] text-[#A84832]">{c.last_error}</p>}
              </div>
              <div className="flex items-center gap-2">
                {!c.id ? (
                  <button
                    type="button"
                    onClick={() => handleInitConnector(c.connector_type)}
                    className="rounded-lg border border-[#D8D1C4] bg-white px-3 py-1.5 text-xs font-semibold text-[#1B263B] hover:bg-[#F7F5EF]"
                  >
                    Register Connector
                  </button>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={() => handleSyncConnector(c.id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-[#D8D1C4] bg-white px-3 py-1.5 text-xs font-semibold text-[#1B263B]"
                    >
                      <RefreshCw className="h-3.5 w-3.5" /> Sync Check
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDisconnectConnector(c.id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-[#F3CBC1] bg-[#FCECE8] px-3 py-1.5 text-xs font-semibold text-[#A84832]"
                    >
                      <Unplug className="h-3.5 w-3.5" /> Revoke
                    </button>
                  </>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>
    </motion.div>
  );
};
