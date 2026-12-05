import { getApiBaseUrl, parseJsonError } from './apiBase';
import {
  GeneratedReportDetail,
  GeneratedReportSummary,
  GenerateReportRequest,
} from '../types/reportVersions';

const API_BASE = getApiBaseUrl();

export const reportVersionApi = {
  async generateImpactReport(payload: GenerateReportRequest): Promise<GeneratedReportDetail> {
    const res = await fetch(`${API_BASE}/reports/impact/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return parseJsonError(res, 'Failed to generate Version Change Impact Report');
    return res.json() as Promise<GeneratedReportDetail>;
  },

  async generateUpdatedAuditReport(payload: GenerateReportRequest): Promise<GeneratedReportDetail> {
    const res = await fetch(`${API_BASE}/reports/audit/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return parseJsonError(res, 'Failed to generate Updated Audit Report');
    return res.json() as Promise<GeneratedReportDetail>;
  },

  async listVersions(params?: {
    source_audit_id?: string;
    target_audit_id?: string;
    investigation_id?: string;
    report_type?: string;
  }): Promise<GeneratedReportSummary[]> {
    const qs = new URLSearchParams();
    if (params?.source_audit_id) qs.set('source_audit_id', params.source_audit_id);
    if (params?.target_audit_id) qs.set('target_audit_id', params.target_audit_id);
    if (params?.investigation_id) qs.set('investigation_id', params.investigation_id);
    if (params?.report_type) qs.set('report_type', params.report_type);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    const res = await fetch(`${API_BASE}/reports/versions${suffix}`);
    if (!res.ok) return parseJsonError(res, 'Failed to load report versions');
    return res.json() as Promise<GeneratedReportSummary[]>;
  },

  async getReport(reportId: string): Promise<GeneratedReportDetail> {
    const res = await fetch(`${API_BASE}/reports/${reportId}`);
    if (!res.ok) return parseJsonError(res, 'Failed to load report details');
    return res.json() as Promise<GeneratedReportDetail>;
  },

  async fetchArtifactBlob(reportId: string, format: 'pdf' | 'docx'): Promise<{ blob: Blob; filename: string }> {
    const res = await fetch(`${API_BASE}/reports/${reportId}/download?format=${format}`);
    if (!res.ok) {
      await parseJsonError(res, `Failed to download ${format.toUpperCase()} report`);
    }
    const disp = res.headers.get('Content-Disposition') || '';
    const match = disp.match(/filename="?([^"]+)"?/i);
    const filename = match ? match[1] : `trustchain_report_${reportId}.${format}`;
    const blob = await res.blob();
    return { blob, filename };
  },

  async downloadArtifact(reportId: string, format: 'pdf' | 'docx'): Promise<string> {
    const { blob, filename } = await this.fetchArtifactBlob(reportId, format);
    const blobUrl = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = blobUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(blobUrl), 5_000);
    return filename;
  },
};
