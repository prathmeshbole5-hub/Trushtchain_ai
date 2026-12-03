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
import { getApiBaseUrl, resolveApiUrl } from './apiBase';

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
    const res = await fetch(`${API_BASE}/dashboard`);
    return handleResponse<DashboardStats>(res);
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
    const res = await fetch(`${API_BASE}/audits/${auditId}/results`);
    return handleResponse<AuditResults>(res);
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
    const res = await fetch(`${API_BASE}/audits${queryStr}`);
    return handleResponse<AuditSummary[]>(res);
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
    const res = await fetch(`${API_BASE}/audits/${auditId}/graph`);
    return handleResponse<EvidenceGraph>(res);
  },

  async getProvenance(auditId: string): Promise<ProvenanceBundle> {
    const res = await fetch(`${API_BASE}/audits/${auditId}/provenance`);
    return handleResponse<ProvenanceBundle>(res);
  },

  async getPageContent(auditId: string, pageNumber: number): Promise<PageContent> {
    const res = await fetch(`${API_BASE}/audits/${auditId}/pages/${pageNumber}`);
    return handleResponse<PageContent>(res);
  },

  async getDecisionTrace(auditId: string): Promise<DecisionTrace> {
    const res = await fetch(`${API_BASE}/audits/${auditId}/trace`);
    return handleResponse<DecisionTrace>(res);
  },

  async listAuditFeedback(auditId: string): Promise<FeedbackItem[]> {
    const res = await fetch(`${API_BASE}/audits/${auditId}/feedback`);
    return handleResponse<FeedbackItem[]>(res);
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
    const res = await fetch(`${API_BASE}/feedback/analytics`);
    return handleResponse<FeedbackAnalytics>(res);
  },

  async verifySources(auditId: string): Promise<SourceItem[]> {
    const res = await fetch(`${API_BASE}/audits/${auditId}/verify-sources`, {
      method: 'POST',
    });
    return handleResponse<SourceItem[]>(res);
  },

  async getExtractionQuality(auditId: string): Promise<ExtractionQuality> {
    const res = await fetch(`${API_BASE}/audits/${auditId}/extraction-quality`);
    return handleResponse<ExtractionQuality>(res);
  },

  async getModelRegistry(): Promise<ModelRegistry> {
    const res = await fetch(`${API_BASE}/models`);
    return handleResponse<ModelRegistry>(res);
  },

  async listModelEvaluations(): Promise<ModelEvaluationItem[]> {
    const res = await fetch(`${API_BASE}/models/evaluations`);
    return handleResponse<ModelEvaluationItem[]>(res);
  },

  async triggerModelEvaluation(): Promise<ModelEvaluationItem> {
    const res = await fetch(`${API_BASE}/models/evaluate`, { method: 'POST' });
    return handleResponse<ModelEvaluationItem>(res);
  },

  async compareModels(): Promise<ModelComparison> {
    const res = await fetch(`${API_BASE}/models/compare`);
    return handleResponse<ModelComparison>(res);
  },

  async getModelCalibration(): Promise<CalibrationOverview> {
    const res = await fetch(`${API_BASE}/models/calibration`);
    return handleResponse<CalibrationOverview>(res);
  },

  getStreamUrl(auditId: string): string {
    return `${API_BASE}/audits/${auditId}/stream`;
  },

  async getProviderStatus(): Promise<ProviderStatus> {
    const res = await fetch(`${API_BASE}/settings/provider`);
    return handleResponse<ProviderStatus>(res);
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
