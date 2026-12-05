export type GeneratedReportType = 'version_impact_report' | 'updated_audit_report';

export interface GeneratedReportSummary {
  id: string;
  organization_id: string;
  investigation_id: string | null;
  comparison_id: string | null;
  baseline_audit_id: string;
  updated_audit_id: string;
  baseline_filename: string;
  updated_filename: string;
  report_type: GeneratedReportType | string;
  report_title: string;
  report_version_number: number;
  report_version_label: string;
  generation_status: string;
  reviewer_approval_status: string;
  generated_by: string | null;
  pdf_size_bytes: number | null;
  docx_size_bytes: number | null;
  has_pdf: boolean;
  has_docx: boolean;
  content_sha256: string | null;
  created_at: string;
}

export interface GeneratedReportDetail extends GeneratedReportSummary {
  report_payload_json: Record<string, any>;
}

export interface GenerateReportRequest {
  source_audit_id: string;
  target_audit_id: string;
  comparison_id?: string | null;
  investigation_id?: string | null;
  regenerate_from_report_id?: string | null;
}
