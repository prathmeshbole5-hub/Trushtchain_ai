export interface InvestigationDocumentItem {
  id: string;
  investigation_id: string;
  audit_id: string;
  document_role: string;
  added_at: string;
  document_filename: string;
  file_type: string;
  page_count: number | null;
  processing_status: string;
  assessment: string | null;
  claims_count: number;
}

export interface InvestigationFindingItem {
  id: string;
  investigation_id: string;
  finding_code: string;
  finding_type: string;
  title: string;
  description: string;
  explanation: string;
  related_documents: string[];
  related_claims: string[];
  page_references: { document: string; audit_id: string; page: number | null }[];
  conflicting_values: {
    document: string;
    claim_code: string;
    page: number | null;
    value: string;
    excerpt: string;
  }[];
  risk_score: number;
  risk_category: 'Critical' | 'High' | 'Medium' | 'Low' | 'Informational' | string;
  risk_rationale: string | null;
  risk_override_reason: string | null;
  review_status: 'Open' | 'Under review' | 'Resolved' | 'Rejected' | 'Escalated' | string;
  assigned_reviewer: string | null;
  due_date: string | null;
  resolution_note: string | null;
  created_at: string;
}

export interface ApprovalRecordItem {
  id: string;
  investigation_id: string;
  previous_status: string;
  new_status: string;
  reviewer: string;
  comment: string | null;
  created_at: string;
}

export interface InvestigationItem {
  id: string;
  name: string;
  description: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  processing_status: 'draft' | 'processing' | 'completed' | 'failed' | string;
  assessment: string | null;
  approval_status: string;
  summary_data: Record<string, unknown>;
  recommendations: { priority: string; title: string; action: string }[];
  error_message: string | null;
  documents: InvestigationDocumentItem[];
  findings_count: number;
}

export interface DomainRunSummary {
  id: string;
  engine_name: string;
  status: string;
  findings_count: number;
  summary: Record<string, unknown>;
  executed_at: string | null;
}

export interface OrchestrationPlanItem {
  id: string;
  mode: string;
  status: string;
  selected_domains: string[];
  selected_agents: string[];
  execution_limits: Record<string, unknown>;
  plan_summary: string | null;
  approved_by: string | null;
  created_at: string | null;
  completed_at: string | null;
}

export interface OrchestrationTaskItem {
  id: string;
  task_order: number;
  stage_group: number;
  agent_id: string;
  task_name: string;
  depends_on: string[];
  status: string;
  output_summary: string | null;
  error_message: string | null;
}

export interface AgentFindingItem {
  id: string;
  agent_id: string;
  finding_code: string;
  category: string;
  description: string;
  evidence_references: string[];
  document_references: string[];
  verification_status: string;
  confidence: number;
  uncertainty: string | null;
  limitations: string | null;
  recommended_action: string | null;
  human_review_status: string;
}

export interface AgentDisagreementItem {
  id: string;
  finding_a_id: string;
  finding_b_id: string | null;
  disagreement_type: string;
  description: string;
  resolving_evidence: string | null;
  status: string;
  resolution_note: string | null;
}

export interface OrchestrationConsensusItem {
  investigation_id: string;
  consolidated_assessment?: string;
  total_agent_findings: number;
  verification_breakdown: Record<string, number>;
  unresolved_disagreements_count: number;
  total_disagreements_count: number;
  total_tasks_count?: number;
  completed_tasks_count?: number;
  failed_tasks_count?: number;
  failed_tasks?: { task_id: string; agent_id: string; task_name: string; error_message: string }[];
  reasoning_summary: string;
  limitations: string;
}

export interface OrchestrationBundle {
  plan: OrchestrationPlanItem;
  tasks: OrchestrationTaskItem[];
  findings: AgentFindingItem[];
  disagreements: AgentDisagreementItem[];
  consensus: OrchestrationConsensusItem | null;
}

export interface InvestigationResults {
  investigation: InvestigationItem;
  findings: InvestigationFindingItem[];
  claims: {
    id: string;
    audit_id: string;
    document_filename: string;
    claim_code: string;
    text: string;
    category: string;
    page_number: number | null;
    status: string;
  }[];
  approvals: ApprovalRecordItem[];
  domain_runs?: DomainRunSummary[];
  orchestration?: OrchestrationBundle | null;
}

export interface ChatCitation {
  audit_id: string;
  document_name: string;
  page_number: number | null;
  relevance_score: number;
  excerpt: string;
}

export interface ChatMessageItem {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  citations: ChatCitation[];
  limitations: string | null;
  created_at: string;
}

export interface ChatConversation {
  id: string;
  scope_type: string;
  scope_id: string;
  title: string;
  messages: ChatMessageItem[];
}

export interface DocumentComparisonResult {
  id: string;
  document_group_id: string | null;
  source_audit_id: string;
  target_audit_id: string;
  source_filename: string;
  target_filename: string;
  text_diff_summary: {
    added_count: number;
    removed_count: number;
    modified_count: number;
    unchanged_count: number;
    added_blocks: string[];
    removed_blocks: string[];
    modified_blocks: { before: string; after: string }[];
  };
  numerical_changes: {
    category: string;
    before: string[];
    after: string[];
    context: string;
  }[];
  claim_changes: {
    change_type: 'Added' | 'Removed' | 'Modified';
    previous_claim: string | null;
    new_claim: string | null;
    category: string;
    page_before: number | null;
    page_after: number | null;
    impact_note: string;
  }[];
  evidence_changes: {
    source_evidence_count: number;
    target_evidence_count: number;
    delta: number;
  };
  impact_summary: {
    source_assessment: string | null;
    target_assessment: string | null;
    requires_reviewer_confirmation: boolean;
    note: string;
    comparison_summary?: string;
    financial_impact?: {
      has_changes?: boolean;
      quantity_changes?: { before: string; after: string; context: string }[];
      unit_price_changes?: { before: string; after: string; context: string }[];
      total_value_changes?: { category: string; before: string; after: string; context: string }[];
      currency_differences?: { baseline_currencies: string[]; updated_currencies: string[]; note: string }[];
      arithmetic_inconsistencies?: {
        document: string;
        financial_item: string;
        reported_value: string;
        expected_value?: string | null;
        difference?: string | null;
        page_number?: number | null;
        note: string;
      }[];
      potential_financial_exposure?: {
        source_document: string;
        item: string;
        variance: string;
        currency?: string;
        page_number?: number | null;
        evidence_basis: string;
      }[];
    };
    compliance_impact?: {
      has_impacts?: boolean;
      missing_approvals?: { document: string; gap_code: string; topic: string; description: string; severity: string }[];
      changed_contractual_obligations?: {
        document: string;
        source_clause: string;
        responsible_party: string;
        deadline_or_trigger: string;
        description: string;
        status: string;
        page_number?: number | null;
      }[];
      evidence_gaps?: { document: string; gap_code: string; topic: string; description: string; severity: string }[];
      policy_change_signals?: {
        change_type: string;
        category: string;
        keywords: string[];
        summary: string;
        page_before?: number | null;
        page_after?: number | null;
      }[];
    };
    evidence_reverification_requirements?: {
      subject: string;
      change_type: string;
      category: string;
      page_reference?: number | null;
      reason: string;
      verification_status: string;
    }[];
  };
  created_at: string;
}
