# TrustChain AI — Deployment Guide

## Local Development
1. Copy `.env.example` to `backend/.env` and customize as needed.
2. Start backend:
   ```powershell
   cd backend
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
   ```
3. Start frontend:
   ```powershell
   cd frontend
   npm run dev
   ```

## Production Docker Compose
1. Copy `.env.example` to `.env`, set `ENVIRONMENT=production`, a strong `JWT_SECRET_KEY` (>=32 chars), `COOKIE_SECURE=true`, and `POSTGRES_PASSWORD`.
2. Build and launch:
   ```bash
   docker compose up --build -d
   ```
3. Access the application on port `80` (nginx proxies `/api/`, `/health`, `/ready`, `/metrics` to the FastAPI backend).
