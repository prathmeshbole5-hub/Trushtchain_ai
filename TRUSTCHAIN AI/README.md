# TrustChain AI — Phase 1 Core MVP

TrustChain AI is an AI-powered report auditing and evidence intelligence platform built with **FastAPI + SQLAlchemy (SQLite)** and **React + TypeScript + Vite + Tailwind CSS**.

## Features Implemented (Phase 1)

1. **Smart Report Upload**: Drag-and-drop PDF, DOCX, and TXT upload with file validation and progress tracking.
2. **Document Intelligence & Extraction**: Page-aware extraction using PyMuPDF (PDF), python-docx / XML fallback (DOCX), and structured TXT chunking.
3. **AI Claim Extraction & Classification**: Extracts auditable claims, numerical figures, dates, and entities across 7 categories.
4. **Evidence Intelligence**: Modular TF-IDF + cosine similarity retrieval with LLM-assisted (or transparent heuristic fallback) relationship classification.
5. **Contradiction & Missing Information Detection**: Cross-page numerical/date/statement contradiction detection and rule-based + AI-assisted gap analysis.
6. **Live AI Investigation Experience**: Real-time Server-Sent Events (SSE) timeline and progressive discovery feed across all 8 pipeline stages.
7. **Audit Assessment, Results & History**: Evidence-relative claim statuses, explainable findings, JSON export, and persistent audit ledger.

## Running Locally

### 1. Backend (FastAPI)

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Optional: create `backend/.env` with `OPENAI_API_KEY`, `GEMINI_API_KEY`, or `ANTHROPIC_API_KEY` (or configure at runtime in **Settings**). Without an API key, TrustChain AI runs in transparent **Heuristic / Rule-Based Fallback** mode.

### 2. Frontend (Vite + React)

```powershell
cd frontend
npm run dev
```

Open `http://localhost:5173`.

### 3. Sample Report & Tests

A sample report with a deliberate cross-page discrepancy is included at `samples/q4_operations_cost_audit_sample.txt`.

Run backend tests:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -v
```
