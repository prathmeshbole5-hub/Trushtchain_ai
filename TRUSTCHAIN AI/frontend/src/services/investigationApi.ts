import { EvidenceGraph } from '../types/audit';
import {
  ApprovalRecordItem,
  ChatConversation,
  DocumentComparisonResult,
  InvestigationDocumentItem,
  InvestigationFindingItem,
  InvestigationItem,
  InvestigationResults,
} from '../types/investigation';
import { cachedFetchJson, getApiBaseUrl } from './apiBase';

const API_BASE = getApiBaseUrl();

async function handleRes<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const err = await res.json();
      if (err?.detail) msg = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail);
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const investigationApi = {
  async listInvestigations(): Promise<InvestigationItem[]> {
    return cachedFetchJson<InvestigationItem[]>(`${API_BASE}/investigations`, { ttlMs: 15_000 });
  },

  async createInvestigation(
    name: string,
    description?: string,
    options?: { execution_mode?: 'assisted' | 'autonomous'; selected_domains?: string[] }
  ): Promise<InvestigationItem> {
    const res = await fetch(`${API_BASE}/investigations`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        name,
        description,
        execution_mode: options?.execution_mode,
        selected_domains: options?.selected_domains,
      }),
    });
    return handleRes<InvestigationItem>(res);
  },

  async getInvestigation(id: string): Promise<InvestigationItem> {
    const res = await fetch(`${API_BASE}/investigations/${id}`);
    return handleRes<InvestigationItem>(res);
  },

  async addDocument(
    investigationId: string,
    file: File,
    documentRole: string
  ): Promise<InvestigationDocumentItem> {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('document_role', documentRole);
    const res = await fetch(`${API_BASE}/investigations/${investigationId}/documents`, {
      method: 'POST',
      body: fd,
    });
    return handleRes<InvestigationDocumentItem>(res);
  },

  async removeDocument(investigationId: string, docId: string): Promise<void> {
    const res = await fetch(`${API_BASE}/investigations/${investigationId}/documents/${docId}`, {
      method: 'DELETE',
    });
    await handleRes(res);
  },

  async analyzeInvestigation(
    investigationId: string,
    options?: {
      mode?: 'assisted' | 'autonomous';
      domains?: string[] | null;
      run_domain_engines?: boolean;
      create_assisted_plan?: boolean;
    }
  ): Promise<InvestigationItem> {
    const res = await fetch(`${API_BASE}/investigations/${investigationId}/analyze`, {
      method: 'POST',
      headers: options ? { 'Content-Type': 'application/json' } : undefined,
      body: options ? JSON.stringify(options) : undefined,
    });
    return handleRes<InvestigationItem>(res);
  },

  getStreamUrl(investigationId: string): string {
    return `${API_BASE}/investigations/${investigationId}/stream`;
  },

  async getResults(investigationId: string, forceRefresh = false): Promise<InvestigationResults> {
    return cachedFetchJson<InvestigationResults>(`${API_BASE}/investigations/${investigationId}/results`, {
      ttlMs: 20_000,
      forceRefresh,
    });
  },

  async getGraph(investigationId: string): Promise<EvidenceGraph> {
    return cachedFetchJson<EvidenceGraph>(`${API_BASE}/investigations/${investigationId}/graph`, {
      ttlMs: 30_000,
    });
  },

  async getChat(scopeType: 'investigation' | 'audit', scopeId: string): Promise<ChatConversation> {
    const base = scopeType === 'investigation' ? 'investigations' : 'audits';
    return cachedFetchJson<ChatConversation>(`${API_BASE}/${base}/${scopeId}/chat`, { ttlMs: 10_000 });
  },

  async askChat(
    scopeType: 'investigation' | 'audit',
    scopeId: string,
    question: string,
    auditIdFilter?: string
  ): Promise<ChatConversation> {
    const base = scopeType === 'investigation' ? 'investigations' : 'audits';
    const res = await fetch(`${API_BASE}/${base}/${scopeId}/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, audit_id_filter: auditIdFilter || null }),
    });
    return handleRes<ChatConversation>(res);
  },

  async clearChat(scopeType: 'investigation' | 'audit', scopeId: string): Promise<void> {
    const base = scopeType === 'investigation' ? 'investigations' : 'audits';
    await fetch(`${API_BASE}/${base}/${scopeId}/chat`, { method: 'DELETE' });
  },

  async compareDocuments(
    sourceAuditId: string,
    targetAuditId: string
  ): Promise<DocumentComparisonResult> {
    const res = await fetch(`${API_BASE}/documents/compare`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_audit_id: sourceAuditId, target_audit_id: targetAuditId }),
    });
    return handleRes<DocumentComparisonResult>(res);
  },

  async reviewFinding(
    findingId: string,
    payload: {
      review_status: string;
      assigned_reviewer?: string;
      due_date?: string;
      resolution_note?: string;
      reviewer_identifier?: string;
    }
  ): Promise<InvestigationFindingItem> {
    const res = await fetch(`${API_BASE}/findings/${findingId}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    return handleRes<InvestigationFindingItem>(res);
  },

  async overrideRisk(
    findingId: string,
    riskCategory: string,
    reason: string
  ): Promise<InvestigationFindingItem> {
    const res = await fetch(`${API_BASE}/findings/${findingId}/risk-override`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ risk_category: riskCategory, reason }),
    });
    return handleRes<InvestigationFindingItem>(res);
  },

  async recordApproval(
    investigationId: string,
    approvalStatus: string,
    comment?: string,
    reviewer = 'Lead Reviewer'
  ): Promise<ApprovalRecordItem> {
    const res = await fetch(`${API_BASE}/investigations/${investigationId}/approval`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approval_status: approvalStatus, comment, reviewer }),
    });
    return handleRes<ApprovalRecordItem>(res);
  },

  async createOrchestratorPlan(
    investigationId: string,
    payload: {
      mode: 'manual' | 'assisted' | 'autonomous';
      domains?: string[] | null;
      agents?: string[];
    }
  ): Promise<Record<string, unknown>> {
    const res = await fetch(`${API_BASE}/orchestrator/investigations/${investigationId}/plan`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    return handleRes<Record<string, unknown>>(res);
  },

  async controlOrchestratorPlan(
    investigationId: string,
    action: 'start' | 'pause' | 'resume' | 'cancel'
  ): Promise<Record<string, unknown>> {
    const res = await fetch(`${API_BASE}/orchestrator/investigations/${investigationId}/${action}`, {
      method: 'POST',
    });
    return handleRes<Record<string, unknown>>(res);
  },

  async verifyAgentFinding(findingId: string): Promise<Record<string, unknown>> {
    const res = await fetch(`${API_BASE}/agent-findings/${findingId}/verify`, { method: 'POST' });
    return handleRes<Record<string, unknown>>(res);
  },

  async reviewAgentFinding(
    findingId: string,
    humanReviewStatus: 'Accepted' | 'Rejected' | 'Pending',
    comment?: string
  ): Promise<Record<string, unknown>> {
    const res = await fetch(`${API_BASE}/agent-findings/${findingId}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ human_review_status: humanReviewStatus, comment }),
    });
    return handleRes<Record<string, unknown>>(res);
  },

  async resolveDisagreement(disagreementId: string, resolutionNote: string): Promise<Record<string, unknown>> {
    const res = await fetch(`${API_BASE}/disagreements/${disagreementId}/resolve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ resolution_note: resolutionNote }),
    });
    return handleRes<Record<string, unknown>>(res);
  },
};
