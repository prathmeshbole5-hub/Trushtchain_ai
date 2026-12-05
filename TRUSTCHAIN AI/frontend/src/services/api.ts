import {
  AuditDetail,
  AuditResults,
  AuditSummary,
  CalibrationOverview,
  DashboardStats,
  DecisionTrace,
  EvidenceGraph,
  ExtractionQuality,
  FeedbackAnalytics,
  FeedbackItem,
  ModelComparison,
  ModelEvaluationItem,
  ModelRegistry,
  PageContent,
  ProvenanceBundle,
  ProviderStatus,
  SourceItem,
} from '../types/audit';
import { cachedFetchJson, getApiBaseUrl, resolveApiUrl } from './apiBase';

const API_BASE = getApiBaseUrl();

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const err = await res.json();
      if (err?.detail) {
        message = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail);
      }
    } catch {
      // ignore JSON parse errors
    }
    throw new Error(message);
  }
  return res.json() as Promise<T>;
}

export const api = {
  async getDashboard(): Promise<DashboardStats> {
    return cachedFetchJson<DashboardStats>(`${API_BASE}/dashboard`, { ttlMs: 15_000 });
  },

  uploadReport(file: File, onProgress?: (pct: number) => void): Promise<AuditDetail> {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', `${API_BASE}/audits/upload`);
      xhr.withCredentials = true;
      const orgId = localStorage.getItem('tc_active_org_id');
      if (orgId) xhr.setRequestHeader('X-Organization-Id', orgId);
      const token = localStorage.getItem('tc_access_token');
      if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
      const csrfMatch = document.cookie.match(/(?:^|; )tc_csrf_token=([^;]*)/);
      const csrf = csrfMatch ? decodeURIComponent(csrfMatch[1]) : localStorage.getItem('tc_csrf_token');
      if (csrf) xhr.setRequestHeader('X-CSRF-Token', csrf);

      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable && onProgress) {
          onProgress(Math.round((event.loaded / event.total) * 100));
        }
      };

      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(xhr.responseText) as AuditDetail);
          } catch {
            reject(new Error('Invalid response from server'));
          }
        } else {
          try {
            const err = JSON.parse(xhr.responseText);
            reject(new Error(err.detail || `Upload failed (${xhr.status})`));
          } catch {
            reject(new Error(`Upload failed (${xhr.status})`));
          }
        }
      };

      xhr.onerror = () => reject(new Error('Network error while uploading file'));

      const formData = new FormData();
      formData.append('file', file);
      xhr.send(formData);
    });
  },

  async startAudit(auditId: string): Promise<AuditDetail> {
    const res = await fetch(`${API_BASE}/audits/${auditId}/start`, { method: 'POST' });
    return handleResponse<AuditDetail>(res);
  },

  async getAudit(auditId: string): Promise<AuditDetail> {
    const res = await fetch(`${API_BASE}/audits/${auditId}`);
    return handleResponse<AuditDetail>(res);
  },

  async getAuditResults(auditId: string): Promise<AuditResults> {
    return cachedFetchJson<AuditResults>(`${API_BASE}/audits/${auditId}/results`, { ttlMs: 30_000 });
  },

  async listAudits(params?: {
    search?: string;
    assessment?: string;
    status?: string;
  }): Promise<AuditSummary[]> {
    const qs = new URLSearchParams();
    if (params?.search) qs.set('search', params.search);
    if (params?.assessment && params.assessment !== 'all') qs.set('assessment', params.assessment);
    if (params?.status && params.status !== 'all') qs.set('status', params.status);
    const queryStr = qs.toString() ? `?${qs.toString()}` : '';
    return cachedFetchJson<AuditSummary[]>(`${API_BASE}/audits${queryStr}`, { ttlMs: 15_000 });
  },

  getExportUrl(auditId: string): string {
    return resolveApiUrl(`/api/audits/${auditId}/export`);
  },

  getPdfExportUrl(auditId: string): string {
    return resolveApiUrl(`/api/audits/${auditId}/export/pdf`);
  },

  getCsvExportUrl(auditId: string): string {
    return resolveApiUrl(`/api/audits/${auditId}/export/csv`);
  },

  async getEvidenceGraph(auditId: string): Promise<EvidenceGraph> {
    return cachedFetchJson<EvidenceGraph>(`${API_BASE}/audits/${auditId}/graph`, { ttlMs: 30_000 });
  },

  async getProvenance(auditId: string): Promise<ProvenanceBundle> {
    return cachedFetchJson<ProvenanceBundle>(`${API_BASE}/audits/${auditId}/provenance`, { ttlMs: 30_000 });
  },

  async getPageContent(auditId: string, pageNumber: number): Promise<PageContent> {
    return cachedFetchJson<PageContent>(`${API_BASE}/audits/${auditId}/pages/${pageNumber}`, { ttlMs: 60_000 });
  },

  async getDecisionTrace(auditId: string): Promise<DecisionTrace> {
    return cachedFetchJson<DecisionTrace>(`${API_BASE}/audits/${auditId}/trace`, { ttlMs: 30_000 });
  },

  async listAuditFeedback(auditId: string): Promise<FeedbackItem[]> {
    return cachedFetchJson<FeedbackItem[]>(`${API_BASE}/audits/${auditId}/feedback`, { ttlMs: 15_000 });
  },

  async submitFeedback(
    auditId: string,
    payload: {
      finding_id: string;
      finding_code?: string;
      finding_type: string;
      feedback_category: string;
      reviewer_comment?: string;
      reviewer_identifier?: string;
      verification_status?: string;
    }
  ): Promise<FeedbackItem> {
    const res = await fetch(`${API_BASE}/audits/${auditId}/feedback`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    return handleResponse<FeedbackItem>(res);
  },

  async getFeedbackAnalytics(): Promise<FeedbackAnalytics> {
    return cachedFetchJson<FeedbackAnalytics>(`${API_BASE}/feedback/analytics`, { ttlMs: 15_000 });
  },

  async verifySources(auditId: string): Promise<SourceItem[]> {
    const res = await fetch(`${API_BASE}/audits/${auditId}/verify-sources`, {
      method: 'POST',
    });
    return handleResponse<SourceItem[]>(res);
  },

  async getExtractionQuality(auditId: string): Promise<ExtractionQuality> {
    return cachedFetchJson<ExtractionQuality>(`${API_BASE}/audits/${auditId}/extraction-quality`, { ttlMs: 30_000 });
  },

  async getModelRegistry(): Promise<ModelRegistry> {
    return cachedFetchJson<ModelRegistry>(`${API_BASE}/models`, { ttlMs: 60_000 });
  },

  async listModelEvaluations(): Promise<ModelEvaluationItem[]> {
    return cachedFetchJson<ModelEvaluationItem[]>(`${API_BASE}/models/evaluations`, { ttlMs: 20_000 });
  },

  async triggerModelEvaluation(): Promise<ModelEvaluationItem> {
    const res = await fetch(`${API_BASE}/models/evaluate`, { method: 'POST' });
    return handleResponse<ModelEvaluationItem>(res);
  },

  async compareModels(): Promise<ModelComparison> {
    return cachedFetchJson<ModelComparison>(`${API_BASE}/models/compare`, { ttlMs: 20_000 });
  },

  async getModelCalibration(): Promise<CalibrationOverview> {
    return cachedFetchJson<CalibrationOverview>(`${API_BASE}/models/calibration`, { ttlMs: 20_000 });
  },

  getStreamUrl(auditId: string): string {
    return `${API_BASE}/audits/${auditId}/stream`;
  },

  async getProviderStatus(): Promise<ProviderStatus> {
    return cachedFetchJson<ProviderStatus>(`${API_BASE}/settings/provider`, { ttlMs: 20_000 });
  },

  async updateProvider(payload: {
    llm_provider?: string;
    openai_api_key?: string;
    gemini_api_key?: string;
    anthropic_api_key?: string;
  }): Promise<ProviderStatus> {
    const res = await fetch(`${API_BASE}/settings/provider`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    return handleResponse<ProviderStatus>(res);
  },
};
