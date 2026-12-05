import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { motion } from 'framer-motion';
import {
  DollarSign,
  Scale,
  FlaskConical,
  Play,
  Loader2,
  CheckCircle2,
  AlertTriangle,
  AlertCircle,
  RotateCcw,
  FileText,
  Calculator,
  GitCompareArrows,
  Gauge,
} from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { cachedFetchJson } from '../services/apiBase';
import { investigationApi } from '../services/investigationApi';
import { InvestigationItem } from '../types/investigation';
import { StatusBadge } from '../components/StatusBadge';

type DomainTab = 'financial' | 'legal_compliance' | 'scientific_research';
type ExecutionStatus = 'ready' | 'running' | 'completed' | 'warning' | 'failed';

interface FinancialFindingItem {
  id: string;
  investigation_id?: string;
  finding_type: string;
  financial_item: string;
  reported_value: string;
  expected_value?: string | null;
  difference?: string | null;
  currency?: string | null;
  calculation_method: string;
  page_number?: number | null;
  source_page?: number | null;
  document_filename: string;
  source_document?: string | null;
  uncertainty_note?: string | null;
  recommended_review: string;
  created_at?: string | null;
}

interface ExtractedMonetaryItem {
  label: string;
  canonical_key: string;
  value: number;
  normalized_value: string;
  formatted_value: string;
  currency: string | null;
  unit: string | null;
  tax_basis: string;
  raw: string;
  source_document: string;
  source_page: number | null;
  audit_id: string;
  source_excerpt: string;
}

interface ArithmeticCheckItem {
  check_name: string;
  status: string;
  expected_value: string;
  reported_value: string;
  difference: string;
  currency: string | null;
  source_document: string;
  source_page: number | null;
}

interface CrossDocComparisonItem {
  category: string;
  doc_a: string;
  page_a: number | null;
  label_a: string;
  value_a: string;
  doc_b: string;
  page_b: number | null;
  label_b: string;
  value_b: string;
  difference: string;
  currency: string | null;
  status: string;
}

interface CapacityItem {
  label: string;
  value: number;
  unit: string;
  source_document: string;
  source_page: number | null;
}

interface ComplianceCheckItem {
  document: string;
  rule_id: string;
  description: string;
  severity: string;
  jurisdiction_scope: string;
  status: string;
}

interface ContractClauseItem {
  id: string;
  clause_type: string;
  title: string;
  excerpt: string;
  page_number: number | null;
  document_filename: string;
  parties?: string[];
  effective_date?: string | null;
  expiration_date?: string | null;
  governing_law?: string | null;
}

interface ContractObligationItem {
  id: string;
  description: string;
  responsible_party: string;
  deadline_or_trigger: string;
  source_clause: string;
  page_number: number | null;
  document_filename: string;
  status: string;
}

interface ContractAnalysisData {
  disclaimer?: string;
  run_status?: string | null;
  executed_at?: string | null;
  clauses_count?: number;
  obligations_count?: number;
  compliance_checks?: ComplianceCheckItem[];
  compliance_summary?: {
    total_checks: number;
    located_count: number;
    not_located_count: number;
    needs_review_count: number;
  };
  clauses: ContractClauseItem[];
  obligations: ContractObligationItem[];
}

interface ResearchClaimItem {
  id: string;
  claim_type: string;
  text: string;
  sample_size_value?: number | null;
  statistical_check_status?: string | null;
  page_number?: number | null;
  document_filename: string;
}

interface ResearchCitationItem {
  id: string;
  doi?: string | null;
  title?: string | null;
  authors?: string[];
  publication_year?: string | null;
  venue?: string | null;
  status: string;
  note?: string | null;
  page_number?: number | null;
}

interface ResearchAnalysisData {
  run_status?: string | null;
  executed_at?: string | null;
  research_claims_count?: number;
  citations_checked?: number;
  note?: string;
  research_claims: ResearchClaimItem[];
  citations: ResearchCitationItem[];
}

interface DomainEngineRunRecord {
  id?: string;
  domain_key?: string;
  engine_name: string;
  status: string;
  findings_count: number;
  summary: Record<string, any>;
  executed_at?: string | null;
}

interface KnowledgeGraphSummary {
  entities_count?: number;
  relationships_count?: number;
}

const DOMAIN_OPTIONS = [
  { key: 'financial', label: 'Financial Intelligence' },
  { key: 'legal_compliance', label: 'Contract & Compliance' },
  { key: 'scientific_research', label: 'Research Verification' },
  { key: 'business_operations', label: 'Business & Operations' },
  { key: 'technical_engineering', label: 'Technical & Engineering' },
];

const ENGINE_NAME_TO_DOMAIN_KEY: Record<string, string> = {
  FinancialIntelligenceEngine: 'financial',
  LegalComplianceEngine: 'legal_compliance',
  ResearchVerificationEngine: 'scientific_research',
  BusinessIntelligenceEngine: 'business_operations',
  TechnicalVerificationEngine: 'technical_engineering',
};

function ruleTopicKeywords(ruleId: string): string[] {
  switch (ruleId) {
    case 'COMP-PRIV-001':
      return ['confidential', 'privacy', 'data protection'];
    case 'COMP-TERM-002':
      return ['termination'];
    case 'COMP-LIAB-003':
      return ['liability', 'indemnity'];
    case 'COMP-LAW-004':
      return ['governing law', 'dispute'];
    default:
      return [];
  }
}

export const DomainIntelligencePage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const initialQueryInvId = searchParams.get('investigationId') || '';

  const [investigations, setInvestigations] = useState<InvestigationItem[]>([]);
  const [selectedInvId, setSelectedInvId] = useState('');
  const [selectedDomains, setSelectedDomains] = useState<string[]>([
    'financial',
    'legal_compliance',
    'scientific_research',
  ]);
  const [executionStatus, setExecutionStatus] = useState<ExecutionStatus>('ready');
  const [loadingResults, setLoadingResults] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [tab, setTab] = useState<DomainTab>('financial');

  const [financialData, setFinancialData] = useState<FinancialFindingItem[]>([]);
  const [contractData, setContractData] = useState<ContractAnalysisData | null>(null);
  const [researchData, setResearchData] = useState<ResearchAnalysisData | null>(null);
  const [domainRuns, setDomainRuns] = useState<DomainEngineRunRecord[]>([]);
  const [kgSummary, setKgSummary] = useState<KnowledgeGraphSummary | null>(null);
  const loadSeqRef = useRef(0);

  useEffect(() => {
    let active = true;
    investigationApi
      .listInvestigations()
      .then((rows) => {
        if (!active) return;
        setInvestigations(rows);
        if (rows.length > 0) {
          const preferred =
            rows.find((r) => r.id === initialQueryInvId) ||
            rows.find((r) => r.id === 'INV-E89A2882') ||
            rows[0];
          setSelectedInvId(preferred.id);
        }
      })
      .catch((err) => {
        if (active) setLoadError(err instanceof Error ? err.message : 'Failed to load investigations.');
      });
    return () => {
      active = false;
    };
  }, [initialQueryInvId]);

  const loadDomainData = useCallback(async (invId: string, forceRefresh = false) => {
    if (!invId) return;
    const reqSeq = ++loadSeqRef.current;
    setLoadingResults(true);
    setLoadError(null);
    try {
      const opts = { ttlMs: 25_000, forceRefresh };
      const [finSettled, conSettled, resSettled, runsSettled] = await Promise.allSettled([
        cachedFetchJson<FinancialFindingItem[]>(`/api/investigations/${invId}/financial-analysis`, opts),
        cachedFetchJson<ContractAnalysisData>(`/api/investigations/${invId}/contract-analysis`, opts),
        cachedFetchJson<ResearchAnalysisData>(`/api/investigations/${invId}/research-analysis`, opts),
        cachedFetchJson<DomainEngineRunRecord[]>(`/api/investigations/${invId}/domain-results`, opts),
      ]);

      if (loadSeqRef.current !== reqSeq) return;

      const failedEndpoints: string[] = [];
      if (finSettled.status === 'fulfilled') {
        setFinancialData(Array.isArray(finSettled.value) ? finSettled.value : []);
      } else {
        setFinancialData([]);
        failedEndpoints.push(`financial-analysis (${finSettled.reason?.message || 'error'})`);
      }

      if (conSettled.status === 'fulfilled') {
        setContractData(conSettled.value);
      } else {
        setContractData(null);
        failedEndpoints.push(`contract-analysis (${conSettled.reason?.message || 'error'})`);
      }

      if (resSettled.status === 'fulfilled') {
        setResearchData(resSettled.value);
      } else {
        setResearchData(null);
        failedEndpoints.push(`research-analysis (${resSettled.reason?.message || 'error'})`);
      }

      const loadedRuns: DomainEngineRunRecord[] = [];
      if (runsSettled.status === 'fulfilled') {
        const runsJson = runsSettled.value;
        if (Array.isArray(runsJson)) {
          const seen = new Set<string>();
          for (const r of runsJson) {
            if (!seen.has(r.engine_name)) {
              seen.add(r.engine_name);
              loadedRuns.push({
                ...r,
                domain_key: ENGINE_NAME_TO_DOMAIN_KEY[r.engine_name] || r.engine_name,
              });
            }
          }
        }
        setDomainRuns(loadedRuns);
      } else {
        setDomainRuns([]);
        failedEndpoints.push(`domain-results (${runsSettled.reason?.message || 'error'})`);
      }

      if (failedEndpoints.length > 0) {
        setLoadError(`Unable to load some persisted domain results: ${failedEndpoints.join(', ')}`);
      }
      return loadedRuns;
    } catch (err) {
      if (loadSeqRef.current === reqSeq) {
        setLoadError(err instanceof Error ? err.message : 'Failed to load persisted domain results.');
      }
      return [];
    } finally {
      if (loadSeqRef.current === reqSeq) {
        setLoadingResults(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!selectedInvId) return;
    setFinancialData([]);
    setContractData(null);
    setResearchData(null);
    setDomainRuns([]);
    setKgSummary(null);
    setRunError(null);
    setExecutionStatus('ready');

    loadDomainData(selectedInvId).then((loadedRuns) => {
      if (!loadedRuns || loadedRuns.length === 0) {
        setExecutionStatus('ready');
        return;
      }
      const hasWarning = loadedRuns.some(
        (r) =>
          r.status === 'precondition_failed' ||
          r.status === 'warning' ||
          Boolean(r.summary?.precondition_failed) ||
          (Array.isArray(r.summary?.warnings) && r.summary.warnings.length > 0)
      );
      setExecutionStatus(hasWarning ? 'warning' : 'completed');
    });
  }, [selectedInvId, loadDomainData]);

  const toggleDomain = (key: string) => {
    setSelectedDomains((prev) =>
      prev.includes(key) ? prev.filter((d) => d !== key) : [...prev, key]
    );
  };

  const handleRunEngines = async () => {
    if (!selectedInvId || selectedDomains.length === 0) return;
    setExecutionStatus('running');
    setRunError(null);
    try {
      const res = await fetch(`/api/investigations/${selectedInvId}/run-domain-engines`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ domains: selectedDomains }),
      });

      if (!res.ok) {
        let message = `Domain engine execution failed (HTTP ${res.status})`;
        try {
          const errBody = await res.json();
          if (errBody?.detail) {
            message =
              typeof errBody.detail === 'string' ? errBody.detail : JSON.stringify(errBody.detail);
          }
        } catch {
          // ignore non-JSON error body
        }
        throw new Error(message);
      }

      const payload = await res.json();
      const executed: DomainEngineRunRecord[] = Array.isArray(payload?.engines_executed)
        ? payload.engines_executed
        : [];
      if (payload?.knowledge_graph) {
        setKgSummary(payload.knowledge_graph);
      }

      await loadDomainData(selectedInvId, true);

      if (executed.length === 0) {
        setExecutionStatus('warning');
        setRunError('No registered engines were executed for the selected domains.');
        return;
      }

      const hasPreconditionOrWarning = executed.some(
        (e) =>
          e.status === 'precondition_failed' ||
          e.status === 'warning' ||
          Boolean(e.summary?.precondition_failed) ||
          (Array.isArray(e.summary?.warnings) && e.summary.warnings.length > 0)
      );
      setExecutionStatus(hasPreconditionOrWarning ? 'warning' : 'completed');
    } catch (err) {
      setExecutionStatus('failed');
      setRunError(err instanceof Error ? err.message : 'Domain engine execution failed.');
    }
  };

  const latestRunByEngine = useMemo(() => {
    const map: Record<string, DomainEngineRunRecord> = {};
    for (const run of domainRuns) {
      map[run.engine_name] = run;
    }
    return map;
  }, [domainRuns]);

  const financialRunSummary = latestRunByEngine.FinancialIntelligenceEngine?.summary || null;
  const extractedItems: ExtractedMonetaryItem[] = Array.isArray(financialRunSummary?.extracted_items)
    ? financialRunSummary.extracted_items
    : [];
  const arithmeticChecks: ArithmeticCheckItem[] = Array.isArray(financialRunSummary?.arithmetic_checks)
    ? financialRunSummary.arithmetic_checks
    : [];
  const crossDocComparisons: CrossDocComparisonItem[] = Array.isArray(
    financialRunSummary?.cross_document_comparisons
  )
    ? financialRunSummary.cross_document_comparisons
    : [];
  const capacityItems: CapacityItem[] = Array.isArray(financialRunSummary?.capacity_items)
    ? financialRunSummary.capacity_items
    : [];
  const financialWarnings: string[] = Array.isArray(financialRunSummary?.warnings)
    ? financialRunSummary.warnings
    : [];
  const currenciesDetected: string[] = Array.isArray(financialRunSummary?.currencies_detected)
    ? financialRunSummary.currencies_detected
    : [];

  const legalRunSummary = latestRunByEngine.LegalComplianceEngine?.summary || null;
  const complianceChecks: ComplianceCheckItem[] = useMemo(() => {
    if (Array.isArray(contractData?.compliance_checks)) {
      return contractData.compliance_checks;
    }
    if (Array.isArray(legalRunSummary?.compliance_checks)) {
      return legalRunSummary.compliance_checks;
    }
    return [];
  }, [contractData, legalRunSummary]);

  const complianceSummary = useMemo(() => {
    if (contractData?.compliance_summary) return contractData.compliance_summary;
    const located = complianceChecks.filter((c) => {
      const s = String(c.status || '').toLowerCase();
      return s.includes('located') && !s.includes('not located');
    }).length;
    const notLocated = complianceChecks.filter((c) =>
      String(c.status || '').toLowerCase().includes('not located')
    ).length;
    const needsReview = Math.max(0, complianceChecks.length - located - notLocated);
    return {
      total_checks: complianceChecks.length,
      located_count: located,
      not_located_count: notLocated,
      needs_review_count: needsReview,
    };
  }, [contractData, complianceChecks]);

  const researchRunSummary = latestRunByEngine.ResearchVerificationEngine?.summary || null;
  const researchClaims = researchData?.research_claims || [];
  const researchCitations = researchData?.citations || [];
  const researchClaimsCount =
    researchData?.research_claims_count ??
    researchRunSummary?.research_claims_count ??
    researchClaims.length;
  const researchCitationsCount =
    researchData?.citations_checked ??
    researchRunSummary?.citations_checked ??
    researchCitations.length;

  const extraEngineRuns = useMemo(
    () =>
      domainRuns.filter(
        (r) =>
          r.engine_name !== 'FinancialIntelligenceEngine' &&
          r.engine_name !== 'LegalComplianceEngine' &&
          r.engine_name !== 'ResearchVerificationEngine'
      ),
    [domainRuns]
  );

  const financialTabCount = financialData.length;
  const contractTabCount = complianceChecks.length;
  const researchTabCount = researchClaims.length + researchCitations.length;

  const statusMeta: Record<
    ExecutionStatus,
    { label: string; variant: 'neutral' | 'info' | 'success' | 'warning' | 'danger' }
  > = {
    ready: { label: 'Ready', variant: 'neutral' },
    running: { label: 'Running', variant: 'info' },
    completed: { label: 'Completed', variant: 'success' },
    warning: { label: 'Completed with warnings', variant: 'warning' },
    failed: { label: 'Failed', variant: 'danger' },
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
            <label
              htmlFor="target-investigation-select"
              className="block text-xs font-semibold text-[#526075]"
            >
              Target Investigation
            </label>
            <select
              id="target-investigation-select"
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
            type="button"
            onClick={handleRunEngines}
            disabled={!selectedInvId || selectedDomains.length === 0 || executionStatus === 'running'}
            className="inline-flex items-center gap-2 rounded-lg bg-[#23354D] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
          >
            {executionStatus === 'running' ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Play className="h-4 w-4" />
            )}
            {executionStatus === 'running' ? 'Running Domain Engines...' : 'Run Selected Engines'}
          </button>
        </div>

        <div className="flex flex-wrap gap-2 pt-1">
          {DOMAIN_OPTIONS.map((d) => {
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

        {/* Execution Status & Persisted Engine Telemetry */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#F0ECE3] pt-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold text-[#526075]">Execution Status:</span>
            <StatusBadge
              label={statusMeta[executionStatus].label}
              variant={statusMeta[executionStatus].variant}
            />
            {loadingResults && (
              <span className="inline-flex items-center gap-1 text-xs text-[#526075]">
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> Refreshing persisted results...
              </span>
            )}
            {kgSummary && (
              <span className="text-xs text-[#526075]">
                &bull; Knowledge Graph: {kgSummary.entities_count ?? 0} entities,{' '}
                {kgSummary.relationships_count ?? 0} relationships
              </span>
            )}
          </div>

          {domainRuns.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              {domainRuns.map((run) => {
                const variant =
                  run.status === 'precondition_failed' || run.status === 'failed'
                    ? 'danger'
                    : run.status === 'warning'
                    ? 'warning'
                    : 'success';
                return (
                  <span
                    key={run.engine_name}
                    className="inline-flex items-center gap-1.5 rounded-md border border-[#E7E2D8] bg-[#FCFBF8] px-2.5 py-1 text-[11px] text-[#1B263B]"
                  >
                    <span className="font-semibold">{run.engine_name}</span>
                    <StatusBadge label={run.status} variant={variant} />
                  </span>
                );
              })}
            </div>
          )}
        </div>

        {(runError || loadError) && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#F3CBC1] bg-[#FCECE8] px-3.5 py-2.5 text-xs text-[#A84832]">
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{runError || loadError}</span>
            </div>
            <button
              type="button"
              onClick={runError ? handleRunEngines : () => loadDomainData(selectedInvId)}
              className="inline-flex items-center gap-1 rounded border border-[#A84832]/30 bg-white px-2.5 py-1 text-[11px] font-semibold text-[#A84832] hover:bg-[#FCFBF8]"
            >
              <RotateCcw className="h-3 w-3" /> Retry
            </button>
          </div>
        )}
      </div>

      {/* Domain Result Tabs */}
      <div className="flex flex-wrap gap-1 rounded-xl border border-[#E7E2D8] bg-white p-1.5 shadow-card">
        <button
          type="button"
          onClick={() => setTab('financial')}
          className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-xs font-semibold ${
            tab === 'financial' ? 'bg-[#23354D] text-white' : 'text-[#526075] hover:text-[#1B263B]'
          }`}
        >
          <DollarSign className="h-4 w-4" />
          Financial ({financialTabCount})
        </button>
        <button
          type="button"
          onClick={() => setTab('legal_compliance')}
          className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-xs font-semibold ${
            tab === 'legal_compliance'
              ? 'bg-[#23354D] text-white'
              : 'text-[#526075] hover:text-[#1B263B]'
          }`}
        >
          <Scale className="h-4 w-4" />
          Contract &amp; Compliance ({contractTabCount})
        </button>
        <button
          type="button"
          onClick={() => setTab('scientific_research')}
          className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-xs font-semibold ${
            tab === 'scientific_research'
              ? 'bg-[#23354D] text-white'
              : 'text-[#526075] hover:text-[#1B263B]'
          }`}
        >
          <FlaskConical className="h-4 w-4" />
          Research ({researchTabCount})
        </button>
      </div>

      {/* FINANCIAL TAB */}
      {tab === 'financial' && (
        <div className="space-y-5">
          {financialWarnings.length > 0 && (
            <div className="flex items-start gap-2 rounded-xl border border-[#F0DCB1] bg-[#FBF3E2] p-3.5 text-xs text-[#9A6A16]">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="space-y-1">
                {financialWarnings.map((w, idx) => (
                  <p key={idx}>{w}</p>
                ))}
              </div>
            </div>
          )}

          {/* Summary KPI Strip */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Financial Findings
              </p>
              <p className="mt-1 text-xl font-bold text-[#1B263B]">{financialData.length}</p>
            </div>
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Monetary Items
              </p>
              <p className="mt-1 text-xl font-bold text-[#1B263B]">{extractedItems.length}</p>
            </div>
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Arithmetic Checks
              </p>
              <p className="mt-1 text-xl font-bold text-[#1B263B]">{arithmeticChecks.length}</p>
            </div>
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Cross-Doc Pairs
              </p>
              <p className="mt-1 text-xl font-bold text-[#1B263B]">{crossDocComparisons.length}</p>
            </div>
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Currencies
              </p>
              <p className="mt-1 text-xl font-bold text-[#1B263B]">
                {currenciesDetected.length > 0 ? currenciesDetected.join(', ') : 'None'}
              </p>
            </div>
          </div>

          {/* Persisted Financial Findings */}
          <div className="space-y-3">
            <h2 className="text-sm font-bold text-[#1B263B]">
              Persisted Financial Findings ({financialData.length})
            </h2>
            {financialData.length > 0 ? (
              financialData.map((f) => {
                const isVerifiedZero =
                  f.difference === '0' || f.difference === '0 (0.0%)' || !f.difference;
                const badgeVariant =
                  f.finding_type === 'cross_doc_financial'
                    ? 'danger'
                    : f.finding_type === 'cross_doc_capacity'
                    ? 'warning'
                    : isVerifiedZero
                    ? 'success'
                    : 'warning';
                return (
                  <div
                    key={f.id}
                    className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-2.5"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusBadge
                          label={f.finding_type.replace(/_/g, ' ')}
                          variant={badgeVariant}
                        />
                        <h3 className="text-sm font-bold text-[#1B263B]">{f.financial_item}</h3>
                      </div>
                      <span className="text-xs text-[#526075]">
                        {f.document_filename} (p.{f.page_number ?? '?'})
                      </span>
                    </div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-3 text-xs">
                      <div className="rounded bg-[#FCFBF8] p-2.5">
                        <span className="text-[#526075]">Reported: </span>
                        <span className="font-mono font-bold text-[#1B263B]">
                          {f.reported_value}
                        </span>
                      </div>
                      <div className="rounded bg-[#FCFBF8] p-2.5">
                        <span className="text-[#526075]">Expected / Baseline: </span>
                        <span className="font-mono font-bold text-[#1B263B]">
                          {f.expected_value || 'N/A'}
                        </span>
                      </div>
                      <div className="rounded bg-[#FCFBF8] p-2.5">
                        <span className="text-[#526075]">Difference / Variance: </span>
                        <span
                          className={`font-mono font-bold ${
                            isVerifiedZero ? 'text-[#1D6363]' : 'text-[#C8644B]'
                          }`}
                        >
                          {f.difference || '0'}
                        </span>
                      </div>
                    </div>
                    <p className="text-xs text-[#526075]">
                      <span className="font-semibold text-[#1B263B]">Method: </span>
                      {f.calculation_method} &bull; {f.recommended_review}
                    </p>
                    {f.uncertainty_note && (
                      <p className="rounded bg-[#FCFBF8] px-3 py-2 text-[11px] text-[#526075]">
                        {f.uncertainty_note}
                      </p>
                    )}
                  </div>
                );
              })
            ) : extractedItems.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[#E7E2D8] bg-[#FCFBF8] p-8 text-center text-sm text-[#64748B]">
                No financial findings yet. Click &ldquo;Run Selected Engines&rdquo; above.
              </div>
            ) : (
              <div className="rounded-xl border border-[#E7E2D8] bg-[#FCFBF8] p-4 text-xs text-[#526075]">
                Monetary items were extracted below with zero financial discrepancies detected.
              </div>
            )}
          </div>

          {/* Cross-Document Comparisons */}
          {crossDocComparisons.length > 0 && (
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
              <div className="flex items-center gap-2">
                <GitCompareArrows className="h-4 w-4 text-[#2E8B8B]" />
                <h3 className="text-sm font-bold text-[#1B263B]">
                  Cross-Document Financial &amp; Capacity Comparisons ({crossDocComparisons.length})
                </h3>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-[#E7E2D8] text-[11px] uppercase tracking-wider text-[#526075]">
                      <th className="py-2 pr-3">Category</th>
                      <th className="py-2 pr-3">Document A</th>
                      <th className="py-2 pr-3">Document B</th>
                      <th className="py-2 pr-3">Difference</th>
                      <th className="py-2">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#F0ECE3]">
                    {crossDocComparisons.map((cmp, idx) => (
                      <tr key={idx}>
                        <td className="py-2.5 pr-3 font-medium text-[#1B263B]">{cmp.category}</td>
                        <td className="py-2.5 pr-3 text-[#526075]">
                          <div className="font-semibold text-[#1B263B]">{cmp.value_a}</div>
                          <div>
                            {cmp.doc_a} (p.{cmp.page_a ?? '?'}) &bull; {cmp.label_a}
                          </div>
                        </td>
                        <td className="py-2.5 pr-3 text-[#526075]">
                          <div className="font-semibold text-[#1B263B]">{cmp.value_b}</div>
                          <div>
                            {cmp.doc_b} (p.{cmp.page_b ?? '?'}) &bull; {cmp.label_b}
                          </div>
                        </td>
                        <td className="py-2.5 pr-3 font-mono font-bold text-[#1B263B]">
                          {cmp.difference}
                        </td>
                        <td className="py-2.5">
                          <StatusBadge
                            label={cmp.status}
                            variant={cmp.status === 'matched' ? 'success' : 'danger'}
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Arithmetic Validation Checks */}
          {arithmeticChecks.length > 0 && (
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
              <div className="flex items-center gap-2">
                <Calculator className="h-4 w-4 text-[#2E8B8B]" />
                <h3 className="text-sm font-bold text-[#1B263B]">
                  Arithmetic Validation Results ({arithmeticChecks.length})
                </h3>
              </div>
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                {arithmeticChecks.map((chk, idx) => (
                  <div
                    key={idx}
                    className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3.5 text-xs space-y-1.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-[#1B263B]">{chk.check_name}</span>
                      <StatusBadge
                        label={chk.status}
                        variant={chk.status === 'verified' ? 'success' : 'danger'}
                      />
                    </div>
                    <p className="text-[#526075]">
                      {chk.source_document} (p.{chk.source_page ?? '?'})
                    </p>
                    <p className="font-mono text-[#1B263B]">
                      Expected: {chk.expected_value} | Reported: {chk.reported_value} | Diff:{' '}
                      {chk.difference}
                    </p>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Extracted Monetary Items & Capacity Items */}
          {(extractedItems.length > 0 || capacityItems.length > 0) && (
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-4">
              {extractedItems.length > 0 && (
                <div className="space-y-3">
                  <div className="flex items-center gap-2">
                    <FileText className="h-4 w-4 text-[#2E8B8B]" />
                    <h3 className="text-sm font-bold text-[#1B263B]">
                      Extracted Monetary Values ({extractedItems.length})
                    </h3>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-[#E7E2D8] text-[11px] uppercase tracking-wider text-[#526075]">
                          <th className="py-2 pr-3">Line Item</th>
                          <th className="py-2 pr-3">Normalized Amount</th>
                          <th className="py-2 pr-3">Currency</th>
                          <th className="py-2 pr-3">Tax Basis</th>
                          <th className="py-2">Source Document &amp; Page</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#F0ECE3]">
                        {extractedItems.map((it, idx) => (
                          <tr key={`${it.audit_id}-${idx}`}>
                            <td className="py-2 pr-3 font-medium text-[#1B263B]">{it.label}</td>
                            <td className="py-2 pr-3 font-mono font-bold text-[#1B263B]">
                              {it.formatted_value}
                            </td>
                            <td className="py-2 pr-3">{it.currency || 'Unspecified'}</td>
                            <td className="py-2 pr-3 capitalize">{it.tax_basis}</td>
                            <td className="py-2 text-[#526075]">
                              {it.source_document} (p.{it.source_page ?? '?'})
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {capacityItems.length > 0 && (
                <div className="space-y-2 border-t border-[#F0ECE3] pt-3">
                  <div className="flex items-center gap-2">
                    <Gauge className="h-4 w-4 text-[#2E8B8B]" />
                    <h3 className="text-sm font-bold text-[#1B263B]">
                      Extracted Non-Monetary Capacity Metrics ({capacityItems.length})
                    </h3>
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-3 text-xs">
                    {capacityItems.map((cap, idx) => (
                      <div
                        key={idx}
                        className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3 space-y-1"
                      >
                        <div className="font-semibold text-[#1B263B] capitalize">{cap.label}</div>
                        <div className="font-mono font-bold text-[#23354D]">
                          {cap.value.toLocaleString()} {cap.unit}
                        </div>
                        <div className="text-[#526075]">
                          {cap.source_document} (p.{cap.source_page ?? '?'})
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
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
              <span>{contractData.disclaimer}</span>
            </div>
          )}

          {/* Independent Compliance / Clause / Obligation Counts */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-6">
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Total Checks
              </p>
              <p className="mt-1 text-xl font-bold text-[#1B263B]">
                {complianceSummary.total_checks}
              </p>
            </div>
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Located
              </p>
              <p className="mt-1 text-xl font-bold text-[#1D6363]">
                {complianceSummary.located_count}
              </p>
            </div>
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Not Located
              </p>
              <p className="mt-1 text-xl font-bold text-[#A84832]">
                {complianceSummary.not_located_count}
              </p>
            </div>
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Needs Review
              </p>
              <p className="mt-1 text-xl font-bold text-[#9A6A16]">
                {complianceSummary.needs_review_count}
              </p>
            </div>
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Extracted Clauses
              </p>
              <p className="mt-1 text-xl font-bold text-[#1B263B]">
                {contractData?.clauses?.length || 0}
              </p>
            </div>
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-3.5 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Obligations
              </p>
              <p className="mt-1 text-xl font-bold text-[#1B263B]">
                {contractData?.obligations?.length || 0}
              </p>
            </div>
          </div>

          {/* Compliance Rule Checks */}
          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
            <h3 className="text-base font-semibold text-[#1B263B]">
              Compliance Rule Checks ({complianceChecks.length})
            </h3>
            {complianceChecks.length > 0 ? (
              <div className="space-y-3">
                {complianceChecks.map((chk, idx) => {
                  const statusLow = String(chk.status || '').toLowerCase();
                  const isLocated =
                    statusLow.includes('located') && !statusLow.includes('not located');
                  const statusVariant = isLocated
                    ? 'success'
                    : statusLow.includes('not located')
                    ? 'warning'
                    : 'info';
                  const severityVariant =
                    String(chk.severity || '').toLowerCase() === 'high' ? 'danger' : 'warning';
                  const topicWords = ruleTopicKeywords(chk.rule_id);
                  const relatedClauses = (contractData?.clauses || []).filter(
                    (c) =>
                      c.document_filename === chk.document &&
                      topicWords.some(
                        (kw) =>
                          c.clause_type.toLowerCase().includes(kw) ||
                          c.excerpt.toLowerCase().includes(kw)
                      )
                  );

                  return (
                    <div
                      key={`${chk.rule_id}-${chk.document}-${idx}`}
                      className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-4 text-xs space-y-2"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono font-bold text-[#23354D]">{chk.rule_id}</span>
                          <StatusBadge label={chk.severity} variant={severityVariant} />
                          <StatusBadge label={chk.status} variant={statusVariant} />
                        </div>
                        <span className="font-medium text-[#526075]">{chk.document}</span>
                      </div>
                      <p className="font-semibold text-[#1B263B]">{chk.description}</p>
                      <p className="text-[#526075]">
                        <span className="font-semibold text-[#1B263B]">Applicable Jurisdiction: </span>
                        {chk.jurisdiction_scope}
                      </p>
                      {relatedClauses.length > 0 && (
                        <div className="rounded border border-[#E7E2D8] bg-white p-2.5 text-[11px] text-[#526075]">
                          <span className="font-semibold text-[#1B263B]">
                            Relevant Clause (p.{relatedClauses[0].page_number ?? '?'}):{' '}
                          </span>
                          {relatedClauses[0].excerpt}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            ) : (
              <p className="text-xs text-[#64748B]">
                No compliance checks recorded yet. Click &ldquo;Run Selected Engines&rdquo; above.
              </p>
            )}
          </div>

          {/* Extracted Clauses */}
          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
            <h3 className="text-base font-semibold text-[#1B263B]">
              Extracted Clauses &amp; Excerpts ({contractData?.clauses?.length || 0})
            </h3>
            {contractData?.clauses && contractData.clauses.length > 0 ? (
              <div className="space-y-3">
                {contractData.clauses.map((cl) => (
                  <div
                    key={cl.id}
                    className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3.5 text-xs space-y-1.5"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusBadge label={cl.clause_type} variant="info" />
                        <span className="font-semibold text-[#1B263B]">{cl.title}</span>
                      </div>
                      <span className="text-[#526075]">
                        {cl.document_filename} (p.{cl.page_number ?? '?'})
                      </span>
                    </div>
                    <p className="text-[#526075]">{cl.excerpt}</p>
                    {(cl.governing_law || cl.effective_date || cl.expiration_date) && (
                      <p className="text-[11px] text-[#526075]">
                        {cl.effective_date && `Effective: ${cl.effective_date} `}
                        {cl.expiration_date && `Expiration: ${cl.expiration_date} `}
                        {cl.governing_law && `Governing Law: ${cl.governing_law}`}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-[#64748B]">No contract clauses extracted yet.</p>
            )}
          </div>

          {/* Extracted Obligations */}
          <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
            <h3 className="text-base font-semibold text-[#1B263B]">
              Extracted Obligations ({contractData?.obligations?.length || 0})
            </h3>
            {contractData?.obligations && contractData.obligations.length > 0 ? (
              contractData.obligations.map((ob) => (
                <div
                  key={ob.id}
                  className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3.5 text-xs space-y-1"
                >
                  <div className="flex flex-wrap justify-between gap-2 font-semibold text-[#1B263B]">
                    <span>Party: {ob.responsible_party}</span>
                    <span>Deadline: {ob.deadline_or_trigger}</span>
                  </div>
                  <p className="text-[#526075]">{ob.description}</p>
                  <p className="text-[11px] text-[#64748B]">
                    {ob.document_filename} ({ob.source_clause}) &bull; {ob.status}
                  </p>
                </div>
              ))
            ) : (
              <p className="text-xs text-[#64748B]">
                No explicit party obligation clauses were extracted from these documents. Review the compliance checks and clause excerpts above.
              </p>
            )}
          </div>
        </div>
      )}

      {/* RESEARCH TAB */}
      {tab === 'scientific_research' && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Extracted Research Claims
              </p>
              <p className="mt-1 text-xl font-bold text-[#1B263B]">{researchClaimsCount}</p>
            </div>
            <div className="rounded-xl border border-[#E7E2D8] bg-white p-4 shadow-card">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#526075]">
                Citations Checked
              </p>
              <p className="mt-1 text-xl font-bold text-[#1B263B]">{researchCitationsCount}</p>
            </div>
          </div>

          {researchData?.note && (
            <div className="flex items-center gap-2 rounded-xl border border-[#E7E2D8] bg-[#FCFBF8] p-3.5 text-xs text-[#526075]">
              <AlertTriangle className="h-4 w-4 shrink-0 text-[#9A6A16]" />
              <span>{researchData.note}</span>
            </div>
          )}

          {researchClaims.length === 0 && researchCitations.length === 0 ? (
            <div className="rounded-xl border border-dashed border-[#E7E2D8] bg-[#FCFBF8] p-8 text-center space-y-2">
              <FlaskConical className="mx-auto h-7 w-7 text-[#64748B]" />
              <h3 className="text-sm font-semibold text-[#1B263B]">
                No Research Claims or Citations Extracted
              </h3>
              <p className="mx-auto max-w-xl text-xs text-[#526075]">
                Research Verification completed with 0 research claims and 0 DOI citations detected across the selected documents. Scientific hypotheses, statistical sample checks, and citation metadata appear here when academic or technical research documents are analyzed.
              </p>
            </div>
          ) : (
            <>
              <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
                <h3 className="text-base font-semibold text-[#1B263B]">
                  Research Claims &amp; Statistical Checks ({researchClaims.length})
                </h3>
                {researchClaims.length > 0 ? (
                  researchClaims.map((rc) => (
                    <div
                      key={rc.id}
                      className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3.5 text-xs space-y-1.5"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <StatusBadge label={rc.claim_type} variant="info" />
                          {rc.sample_size_value && <StatusBadge label={`n = ${rc.sample_size_value}`} />}
                          {rc.statistical_check_status && (
                            <StatusBadge label={rc.statistical_check_status} variant="warning" />
                          )}
                        </div>
                        <span className="text-[#526075]">
                          {rc.document_filename} (p.{rc.page_number ?? '?'})
                        </span>
                      </div>
                      <p className="text-[#1B263B]">{rc.text}</p>
                    </div>
                  ))
                ) : (
                  <p className="text-xs text-[#64748B]">No research claims extracted.</p>
                )}
              </div>

              <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-3">
                <h3 className="text-base font-semibold text-[#1B263B]">
                  Citation Metadata Verification ({researchCitations.length})
                </h3>
                {researchCitations.length > 0 ? (
                  researchCitations.map((ct) => (
                    <div
                      key={ct.id}
                      className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3.5 text-xs space-y-1"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono font-bold text-[#4A6FA5]">
                          {ct.doi || 'No DOI'}
                        </span>
                        <StatusBadge
                          label={ct.status}
                          variant={
                            String(ct.status || '').toLowerCase().includes('match')
                              ? 'success'
                              : 'warning'
                          }
                        />
                      </div>
                      {ct.title && <p className="font-semibold text-[#1B263B]">{ct.title}</p>}
                      {(ct.venue || ct.publication_year || (ct.authors && ct.authors.length > 0)) && (
                        <p className="text-[#526075]">
                          {ct.authors && ct.authors.length > 0 ? `${ct.authors.join(', ')} ` : ''}
                          {ct.publication_year ? `(${ct.publication_year}) ` : ''}
                          {ct.venue || ''}
                        </p>
                      )}
                      {ct.note && <p className="text-[#64748B]">{ct.note}</p>}
                    </div>
                  ))
                ) : (
                  <p className="text-xs text-[#64748B]">No DOI citations extracted.</p>
                )}
              </div>
            </>
          )}
        </div>
      )}

      {/* Additional Selected Engine Summaries (Business / Technical) */}
      {extraEngineRuns.length > 0 && (
        <div className="rounded-xl border border-[#E7E2D8] bg-white p-5 shadow-card space-y-2">
          <h3 className="text-sm font-semibold text-[#1B263B]">
            Additional Executed Engines ({extraEngineRuns.length})
          </h3>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 text-xs">
            {extraEngineRuns.map((run) => (
              <div
                key={run.engine_name}
                className="rounded-lg border border-[#F0ECE3] bg-[#FCFBF8] p-3 space-y-1"
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-[#1B263B]">{run.engine_name}</span>
                  <StatusBadge label={run.status} variant="info" />
                </div>
                <p className="text-[#526075]">Findings reported: {run.findings_count}</p>
              </div>
            ))}
          </div>
        </div>
      )}
    </motion.div>
  );
};
