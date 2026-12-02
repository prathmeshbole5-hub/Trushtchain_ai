import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import {
  DollarSign,
  Scale,
  FlaskConical,
  Play,
  Loader2,
  CheckCircle2,
  AlertTriangle,
} from 'lucide-react';
import { investigationApi } from '../services/investigationApi';
import { InvestigationItem } from '../types/investigation';
import { StatusBadge } from '../components/StatusBadge';

type DomainTab = 'financial' | 'legal_compliance' | 'scientific_research';

export const DomainIntelligencePage: React.FC = () => {
  const [investigations, setInvestigations] = useState<InvestigationItem[]>([]);
  const [selectedInvId, setSelectedInvId] = useState('');
  const [selectedDomains, setSelectedDomains] = useState<string[]>([
    'financial',
    'legal_compliance',
    'scientific_research',
  ]);
  const [running, setRunning] = useState(false);
  const [tab, setTab] = useState<DomainTab>('financial');

  const [financialData, setFinancialData] = useState<any[]>([]);
  const [contractData, setContractData] = useState<any>(null);
  const [researchData, setResearchData] = useState<any>(null);

  useEffect(() => {
    investigationApi.listInvestigations().then((rows) => {
      setInvestigations(rows);
      if (rows.length > 0) setSelectedInvId(rows[0].id);
    });
  }, []);

  const loadDomainData = async (invId: string) => {
    if (!invId) return;
    const [finRes, conRes, resRes] = await Promise.all([
      fetch(`/api/investigations/${invId}/financial-analysis`),
      fetch(`/api/investigations/${invId}/contract-analysis`),
      fetch(`/api/investigations/${invId}/research-analysis`),
    ]);
    if (finRes.ok) setFinancialData(await finRes.json());
    if (conRes.ok) setContractData(await conRes.json());
    if (resRes.ok) setResearchData(await resRes.json());
  };

  useEffect(() => {
    if (selectedInvId) loadDomainData(selectedInvId);
  }, [selectedInvId]);

  const toggleDomain = (key: string) => {
    setSelectedDomains((prev) =>
      prev.includes(key) ? prev.filter((d) => d !== key) : [...prev, key]
    );
  };

  const handleRunEngines = async () => {
    if (!selectedInvId || selectedDomains.length === 0) return;
    setRunning(true);
    try {
      await fetch(`/api/investigations/${selectedInvId}/run-domain-engines`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ domains: selectedDomains }),
      });
      await loadDomainData(selectedInvId);
    } finally {
      setRunning(false);
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22 }}
      className="space-y-6"
    >
      <div>
        <p className="text-xs font-semibold uppercase tracking-wider text-[#2E8B8B]">
          Specialized Verification Engines
        </p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#1B263B] sm:text-3xl">
          Domain Intelligence Workspace
        </h1>
        <p className="mt-1 text-sm text-[#526075]">
          Select an investigation, confirm applicable domains, and run Financial, Contract &amp; Compliance, and Research engines.
        </p>
      </div>

      {/* Investigation & Domain Selector */}
      <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="flex-1 min-w-[240px]">
            <label className="block text-xs font-semibold text-[#526075]">
              Target Investigation
            </label>
            <select
              value={selectedInvId}
              onChange={(e) => setSelectedInvId(e.target.value)}
              className="mt-1 w-full rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3 py-2 text-sm text-[#1B263B]"
            >
              {investigations.map((inv) => (
                <option key={inv.id} value={inv.id}>
                  {inv.name} ({inv.id})
                </option>
              ))}
              {investigations.length === 0 && <option value="">No investigations available</option>}
            </select>
          </div>
          <button
            onClick={handleRunEngines}
            disabled={!selectedInvId || selectedDomains.length === 0 || running}
            className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
          >
            {running ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
            {running ? 'Running Domain Engines...' : 'Run Selected Engines'}
          </button>
        </div>

        <div className="flex flex-wrap gap-2 pt-1">
          {[
            { key: 'financial', label: 'Financial Intelligence' },
            { key: 'legal_compliance', label: 'Contract & Compliance' },
            { key: 'scientific_research', label: 'Research Verification' },
            { key: 'business_operations', label: 'Business & Operations' },
            { key: 'technical_engineering', label: 'Technical & Engineering' },
          ].map((d) => {
            const active = selectedDomains.includes(d.key);
            return (
              <button
                key={d.key}
                type="button"
                onClick={() => toggleDomain(d.key)}
                className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold transition-all ${
                  active
                    ? 'border-[#2E8B8B] bg-[#E6F3F3] text-[#1D6363]'
                    : 'border-[#E0D9CC] bg-[#FCFBF8] text-[#526075]'
                }`}
              >
                {active && <CheckCircle2 className="h-3.5 w-3.5" />}
                {d.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Domain Result Tabs */}
      <div className="flex gap-1 rounded-xl border border-[#E7E2D8] bg-white p-1.5 shadow-card">
        <button
          onClick={() => setTab('financial')}
          className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-xs font-semibold ${
            tab === 'financial' ? 'bg-[#23354D] text-white' : 'text-[#526075]'
          }`}
        >
          <DollarSign className="h-4 w-4" />
          Financial ({financialData.length})
        </button>
        <button
          onClick={() => setTab('legal_compliance')}
          className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-xs font-semibold ${
            tab === 'legal_compliance' ? 'bg-[#23354D] text-white' : 'text-[#526075]'
          }`}
        >
          <Scale className="h-4 w-4" />
          Contract &amp; Compliance ({contractData?.obligations?.length || 0})
        </button>
        <button
          onClick={() => setTab('scientific_research')}
          className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-xs font-semibold ${
            tab === 'scientific_research' ? 'bg-[#23354D] text-white' : 'text-[#526075]'
          }`}
        >
          <FlaskConical className="h-4 w-4" />
          Research ({researchData?.research_claims?.length || 0})
        </button>
      </div>

      {/* FINANCIAL TAB */}
      {tab === 'financial' && (
        <div className="space-y-3">
          {financialData.length > 0 ? (
            financialData.map((f) => (
              <div key={f.id} className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <StatusBadge label={f.finding_type.replace('_', ' ')} variant="info" />
                    <h3 className="text-sm font-bold text-[#1B263B]">{f.financial_item}</h3>
                  </div>
                  <span className="text-xs text-[#526075]">
                    {f.document_filename} (p.{f.page_number ?? '?'})
                  </span>
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-3 text-xs">
                  <div className="rounded bg-[#FCFBF8] p-2.5">
                    <span className="text-[#526075]">Reported: </span>
                    <span className="font-mono font-bold text-[#1B263B]">{f.reported_value}</span>
                  </div>
                  <div className="rounded bg-[#FCFBF8] p-2.5">
                    <span className="text-[#526075]">Expected / Budget: </span>
                    <span className="font-mono font-bold text-[#1B263B]">{f.expected_value || 'N/A'}</span>
                  </div>
                  <div className="rounded bg-[#FCFBF8] p-2.5">
                    <span className="text-[#526075]">Difference / Variance: </span>
                    <span className="font-mono font-bold text-[#C8644B]">{f.difference || '0'}</span>
                  </div>
                </div>
                <p className="text-xs text-[#526075]">
                  <span className="font-semibold text-[#1B263B]">Method: </span>
                  {f.calculation_method} &bull; {f.recommended_review}
                </p>
              </div>
            ))
          ) : (
            <div className="rounded-xl border border-dashed border-[#E7E2D8] bg-[#FCFBF8] p-8 text-center text-sm text-[#64748B]">
              No financial findings yet. Click "Run Selected Engines" above.
            </div>
          )}
        </div>
      )}

      {/* CONTRACT & COMPLIANCE TAB */}
      {tab === 'legal_compliance' && (
        <div className="space-y-4">
          {contractData?.disclaimer && (
            <div className="flex items-center gap-2 rounded-xl border border-[#F0DCB1] bg-[#FBF3E2] p-3.5 text-xs text-[#9A6A16]">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              {contractData.disclaimer}
            </div>
          )}
          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
            <h3 className="text-base font-semibold text-[#1B263B]">
              Extracted Obligations ({contractData?.obligations?.length || 0})
            </h3>
            {contractData?.obligations?.length > 0 ? (
              contractData.obligations.map((ob: any) => (
                <div key={ob.id} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3.5 text-xs space-y-1">
                  <div className="flex justify-between font-semibold text-[#1B263B]">
                    <span>Party: {ob.responsible_party}</span>
                    <span>Deadline: {ob.deadline_or_trigger}</span>
                  </div>
                  <p className="text-[#526075]">{ob.description}</p>
                </div>
              ))
            ) : (
              <p className="text-xs text-[#64748B]">No contract obligations extracted yet.</p>
            )}
          </div>
        </div>
      )}

      {/* RESEARCH TAB */}
      {tab === 'scientific_research' && (
        <div className="space-y-4">
          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
            <h3 className="text-base font-semibold text-[#1B263B]">
              Research Claims &amp; Statistical Checks ({researchData?.research_claims?.length || 0})
            </h3>
            {researchData?.research_claims?.map((rc: any) => (
              <div key={rc.id} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3.5 text-xs space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge label={rc.claim_type} variant="info" />
                  {rc.sample_size_value && <StatusBadge label={`n = ${rc.sample_size_value}`} />}
                  {rc.statistical_check_status && <StatusBadge label={rc.statistical_check_status} variant="warning" />}
                </div>
                <p className="text-[#1B263B]">{rc.text}</p>
              </div>
            ))}
          </div>

          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
            <h3 className="text-base font-semibold text-[#1B263B]">
              Citation Metadata Verification ({researchData?.citations?.length || 0})
            </h3>
            {researchData?.citations?.map((ct: any) => (
              <div key={ct.id} className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3.5 text-xs space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-bold text-[#4A6FA5]">{ct.doi}</span>
                  <StatusBadge label={ct.status} />
                </div>
                {ct.title && <p className="font-semibold text-[#1B263B]">{ct.title}</p>}
                <p className="text-[#64748B]">{ct.note}</p>
              </div>
            ))}
          </div>
        </div>
      )}
    </motion.div>
  );
};
