export interface AuditStage {
  id: string;
  stage_order: number;
  stage_key: string;
  stage_name: string;
  status: 'pending' | 'in_progress' | 'completed' | 'failed';
  started_at: string | null;
  completed_at: string | null;
  message: string | null;
  metrics: Record<string, unknown>;
}

export interface AuditSummary {
  id: string;
  document_filename: string;
  file_type: string;
  file_size: number;
  page_count: number | null;
  upload_timestamp: string;
  started_at: string | null;
  completed_at: string | null;
  processing_status: 'queued' | 'processing' | 'completed' | 'failed';
  assessment: 'Evidence-supported' | 'Review required' | 'Significant concerns' | null;
  analysis_mode: string;
  error_message: string | null;
  claims_count: number;
  evidence_count: number;
  issues_count: number;
  missing_count: number;
  summary_data: Record<string, unknown>;
}

export interface AuditDetail extends AuditSummary {
  document_metadata: Record<string, unknown>;
  extraction_quality?: Record<string, unknown>;
  embedding_model?: string | null;
  nli_model?: string | null;
  retrieval_config?: Record<string, unknown>;
  recommendations: RecommendationItem[];
  stages: AuditStage[];
}

export interface NumericalValue {
  raw: string;
  value: number;
  currency?: string | null;
  unit?: string | null;
}

export interface ClaimItem {
  id: string;
  audit_id: string;
  claim_code: string;
  text: string;
  category: string;
  page_number: number | null;
  original_context: string | null;
  numerical_values: NumericalValue[];
  entities: string[];
  dates: string[];
  priority: 'high' | 'medium' | 'low';
  status:
    | 'Supported by available evidence'
    | 'Partially supported'
    | 'Contradicted by available evidence'
    | 'Unverified'
    | 'Needs review';
  explanation: string | null;
  extraction_metadata: Record<string, unknown>;
  evidence_count: number;
}

export interface EvidenceItem {
  id: string;
  audit_id: string;
  claim_id: string;
  claim_code?: string | null;
  claim_text?: string | null;
  evidence_code: string;
  evidence_text: string;
  source_document: string;
  page_number: number | null;
  relationship_type: 'Supporting' | 'Contradicting' | 'Neutral' | 'Insufficient to determine';
  similarity_score: number;
  tfidf_score?: number | null;
  semantic_score?: number | null;
  hybrid_score?: number | null;
  retrieval_method?: string | null;
  nli_label?: 'Entailment' | 'Contradiction' | 'Neutral' | string | null;
  nli_entailment_score?: number | null;
  nli_contradiction_score?: number | null;
  nli_neutral_score?: number | null;
  nli_model_name?: string | null;
  verification_status: string;
  rationale: string | null;
  source_metadata: Record<string, unknown>;
}

export interface ConflictingValue {
  claim_code: string;
  page: number | null;
  value: string;
  excerpt: string;
}

export interface AuditIssueItem {
  id: string;
  audit_id: string;
  issue_code: string;
  issue_type: string;
  title: string;
  description: string;
  explanation: string;
  related_claims: string[];
  page_references: number[];
  conflicting_values: ConflictingValue[];
  priority: 'high' | 'medium' | 'low';
  review_status: string;
  what_to_review: string | null;
}

export interface MissingInfoItem {
  id: string;
  audit_id: string;
  gap_code: string;
  title: string;
  description: string;
  why_it_matters: string;
  category: string;
  priority: 'high' | 'medium' | 'low';
  related_claims: string[];
  page_context: string | null;
  availability_note: string;
}

export interface RecommendationItem {
  priority: string;
  category: string;
  title: string;
  action: string;
  page_references: number[];
}

export interface AuditResults {
  audit: AuditDetail;
  claims: ClaimItem[];
  evidence: EvidenceItem[];
  issues: AuditIssueItem[];
  missing_information: MissingInfoItem[];
}

export interface DashboardStats {
  total_reports_audited: number;
  claims_analyzed: number;
  reports_requiring_review: number;
  contradictions_detected: number;
  total_findings_reviewed: number;
  confirmed_findings: number;
  false_positives: number;
  audits_with_feedback: number;
  status_breakdown: { name: string; value: number }[];
  recent_activity: {
    audit_id: string;
    filename: string;
    status: string;
    assessment: string | null;
    timestamp: string;
  }[];
  recent_reports: AuditSummary[];
}

export interface GraphNodeData {
  id: string;
  node_type:
    | 'report'
    | 'claim'
    | 'evidence'
    | 'source'
    | 'contradiction'
    | 'missing_info'
    | 'assessment';
  label: string;
  subtitle: string | null;
  data: Record<string, unknown>;
}

export interface GraphEdgeData {
  id: string;
  source: string;
  target: string;
  relationship: string;
  label: string;
  edge_type: 'contains' | 'supports' | 'contradicts' | 'references' | 'missing' | 'contributes' | string;
}

export interface EvidenceGraph {
  audit_id: string;
  nodes: GraphNodeData[];
  edges: GraphEdgeData[];
  stats: Record<string, number>;
}

export interface SourceItem {
  id: string;
  audit_id: string;
  source_code: string;
  name: string;
  category: string;
  verification_status: string;
  verification_note: string | null;
  verification_timestamp: string | null;
  page_references: number[];
  related_claims: string[];
  evidence_references: string[];
  source_metadata: Record<string, unknown>;
}

export interface ProvenanceRecord {
  id: string;
  entity_type: 'claim' | 'evidence' | string;
  entity_id: string;
  entity_code: string;
  document_id: string;
  source_id: string | null;
  page_number: number | null;
  original_context: string | null;
  extraction_method: string;
  verification_status: string;
  created_at: string;
}

export interface ProvenanceBundle {
  audit_id: string;
  document_filename: string;
  sources: SourceItem[];
  claim_provenance: ProvenanceRecord[];
  evidence_provenance: ProvenanceRecord[];
  verification_limitation_note: string;
}

export interface PageContent {
  audit_id: string;
  page_number: number;
  chunks: {
    chunk_index: number;
    section_title: string | null;
    text: string;
  }[];
}

export interface AuditEventItem {
  id: string;
  audit_id: string;
  event_type: string;
  actor: string;
  message: string;
  details: Record<string, unknown>;
  timestamp: string;
}

export interface DecisionTrace {
  audit_id: string;
  document_id: string;
  document: string;
  document_hash: string | null;
  document_metadata: Record<string, unknown>;
  assessment: string | null;
  claims_analyzed: number;
  evidence_matched: number;
  contradictions_detected: number;
  missing_information: number;
  analysis_mode: string;
  model_provider: string | null;
  model_name: string | null;
  model_version: string;
  prompt_version: string;
  audit_timestamp: string;
  completed_at: string | null;
  processing_duration_seconds: number | null;
  audit_status: string;
  stages: AuditStage[];
  events: AuditEventItem[];
  structured_record: Record<string, unknown>;
}

export interface FeedbackItem {
  id: string;
  audit_id: string;
  finding_id: string;
  finding_code: string | null;
  finding_type: string;
  feedback_category: string;
  reviewer_comment: string | null;
  reviewer_identifier: string;
  verification_status: string;
  error_domain: string | null;
  created_at: string;
}

export interface FeedbackAnalytics {
  total_findings_reviewed: number;
  verified_sample_size: number;
  confirmed_findings: number;
  unconfirmed_findings: number;
  false_positives: number;
  missed_issues: number;
  audits_with_feedback: number;
  metrics_available: boolean;
  metrics_note: string;
  precision: number | null;
  recall: number | null;
  f1_score: number | null;
  false_positive_rate: number | null;
  false_negative_rate: number | null;
  claim_extraction_accuracy: number | null;
  evidence_classification_accuracy: number | null;
  feedback_distribution: { name: string; value: number }[];
  error_categories: { name: string; count: number }[];
  performance_over_time: {
    date: string;
    confirmed: number;
    errors: number;
    confirmation_rate: number;
  }[];
  recent_feedback: FeedbackItem[];
}

export interface ExtractionQuality {
  audit_id: string;
  file_type: string;
  page_count: number | null;
  ocr_used: boolean;
  ocr_engine: string | null;
  ocr_pages: number[];
  tables_extracted: number;
  warnings: string[];
  pages_detail: {
    page_number: number;
    method: string;
    ocr_used: boolean;
    ocr_confidence: number | null;
    char_count: number;
  }[];
}

export interface ModelRegistry {
  active_llm_provider: string;
  active_llm_model: string | null;
  model_version: string;
  prompt_version: string;
  embedding_model: string;
  embedding_backend: string;
  nli_model: string;
  nli_backend: string;
  ocr_backend: string;
  retrieval_config: Record<string, number>;
}

export interface ModelEvaluationItem {
  id: string;
  model_version: string;
  model_provider: string | null;
  embedding_model: string | null;
  nli_model: string | null;
  retrieval_config: Record<string, unknown>;
  sample_size: number;
  precision: number | null;
  recall: number | null;
  f1_score: number | null;
  brier_score: number | null;
  expected_calibration_error: number | null;
  metrics_payload: Record<string, unknown>;
  created_at: string;
}

export interface CalibrationOverview {
  sample_size: number;
  brier_score: number | null;
  expected_calibration_error: number | null;
  reliability_bins: {
    bin: string;
    avg_confidence: number;
    observed_accuracy: number;
    count: number;
  }[];
  confusion_matrix: { tp: number; fp: number; fn: number };
  note: string;
}

export interface ModelComparison {
  comparable: boolean;
  note: string;
  latest?: ModelEvaluationItem;
  previous?: ModelEvaluationItem;
  deltas?: {
    precision_delta: number | null;
    recall_delta: number | null;
    f1_delta: number | null;
    brier_delta: number | null;
  };
  evaluations?: ModelEvaluationItem[];
}

export interface ProviderStatus {
  configured_provider: string;
  active_mode: string;
  ai_available: boolean;
  model_name: string | null;
  has_openai_key: boolean;
  has_gemini_key: boolean;
  has_anthropic_key: boolean;
  note: string;
}

export interface LiveDiscovery {
  id: string;
  timestamp: string;
  kind: 'claim' | 'evidence' | 'contradiction' | 'missing_info';
  code: string;
  title: string;
  summary: string;
  priority?: string;
  relationship?: string;
  page_number?: number | null;
  page_references?: number[];
}
