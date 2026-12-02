# Real-World Validation Framework (`REAL_WORLD_VALIDATION.md`)

**Status**: `Implemented` & `Tested` (using synthetic 5-domain validation suites).

## 1. Supported Validation Domains
1. **Financial (`financial`)** — Income statements, balance sheets, cash-flow reconciliations, budgets, invoices (`rw_financial_v1`).
2. **Legal & Compliance (`legal_compliance`)** — Commercial agreements, SLAs, privacy policies, compliance summaries (`rw_legal_compliance_v1`).
3. **Scientific Research (`scientific_research`)** — Experimental cohorts, statistical claims, limitations, DOI citations (`rw_scientific_research_v1`).
4. **Business Operations (`business_operations`)** — Operational KPIs, project progress, supply chain milestones (`rw_business_ops_v1`).
5. **Technical Engineering (`technical_engineering`)** — System architecture, encryption specs, API contracts, SLA topologies (`rw_tech_engineering_v1`).

## 2. Dataset Governance & Schema
Stored in `evaluation_dataset_versions`, `evaluation_samples`, and `evaluation_annotations`:
- Metadata: `dataset_key`, `name`, `version`, `domain`, `description`, `document_references`, `document_hashes` (SHA-256), `source_licensing`, `split` (`development | validation | test`), `annotation_status`, `validation_status` (`Draft | Approved`), `reviewer_identity`, `changelog`.
- Privacy & Tenant Isolation: All dataset, sample, annotation, import, and export endpoints filter strictly by `organization_id` from verified `AuthContext`.
- Safe Import/Export: `/api/evaluation/datasets/import` validates UTF-8, file size (<= 5 MB), row limits (<= 1000), required columns (`input_text`, `expected_label`), and allowed labels. CSV exports neutralize spreadsheet formula prefixes (`=`, `+`, `-`, `@`).

## 3. Human Annotation Workflow
- Lifecycle: `Pending -> In Review -> Annotated -> Approved`.
- Permission Gate: `review_findings` required to annotate; `approve_investigation` required to set `Approved`.
- Non-Destructive History: Annotating an already-approved sample creates a new `EvaluationAnnotation` row with `supersedes_annotation_id` pointing to the prior approved record rather than overwriting historical ground truth.
- Supported Labels: `Correct claim`, `Incorrect claim`, `Supported claim`, `Contradicted claim`, `Insufficient evidence`, `Missing information`, `Unsupported assertion` (plus Phase 8 NLI labels `Entailment`, `Contradiction`, `Neutral`).
