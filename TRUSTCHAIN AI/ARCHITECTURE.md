# TrustChain AI — System Architecture (Phases 1–5)

- **Frontend**: React 18, TypeScript, Vite, Tailwind CSS, Framer Motion, Recharts, React Flow (`@xyflow/react`), with `AuthContext` managing session state, CSRF headers, and organization switching.
- **Backend**: FastAPI + SQLAlchemy (SQLite in dev, PostgreSQL in production), modular services under `backend/app/services/`:
  - `document_service.py` & `ocr_service.py`: PDF/DOCX/TXT/Image extraction + PIL preprocessing + OCR.
  - `claim_extraction_service.py`, `semantic_retrieval_service.py`, `nli_verification_service.py`, `evidence_service.py`: Hybrid TF-IDF + Semantic retrieval & NLI claim-evidence verification.
  - `contradiction_service.py`, `missing_information_service.py`, `audit_assessment_service.py`: Single-document contradictions, gaps, and explainable assessment.
  - `cross_document_service.py` & `investigation_service.py`: Multi-document workspaces and cross-document discrepancy detection.
  - `assistant_service.py`: Grounded RAG conversational assistant.
  - `version_comparison_service.py`: Side-by-side document diff & claim impact analysis.
  - `risk_review_service.py`: Multi-factor risk scoring, finding review, and human approval workflow.
  - `integrity_service.py`: SHA-256 hash-chained `AuditEvent` log & signed checkpoints.
  - `storage_service.py` & `task_queue_service.py`: Secure upload validation, storage abstraction, and retryable background tasks.
