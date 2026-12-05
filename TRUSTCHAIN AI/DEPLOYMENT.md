# TrustChain AI — Production Deployment Guide

## 1. Architecture Overview (Public Production)

| Component | Platform | Configuration Summary |
| --- | --- | --- |
| **Frontend** | **Vercel** (`frontend/` root directory) | React 18 + TypeScript + Vite static SPA (`dist`), SPA fallback via [frontend/vercel.json](frontend/vercel.json), calls backend via `VITE_API_BASE_URL`. |
| **Backend API** | **Render** (`backend/` root, single instance) | FastAPI + Uvicorn Docker container ([backend/Dockerfile](backend/Dockerfile)), `region: singapore`, `numInstances: 1`, in-process `asyncio` workers & SSE streams. |
| **Database** | **Supabase PostgreSQL** (`ap-southeast-2`) | SSL-enforced Session Pooler connection (`?sslmode=require`), `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=5`, `AUTO_MIGRATE=false`. |
| **Object Storage** | **Supabase S3-Compatible Private Bucket** | `STORAGE_PROVIDER=supabase_s3`, `S3_REGION=ap-southeast-2`, `S3_BUCKET_NAME=trustchain-documents` (`Public bucket = OFF`). |

> **Important**: External cryptographic anchoring must remain disabled on free tier (`ANCHOR_MODE=disabled`, `ANCHOR_TSA_ENABLED=false`, `ANCHOR_WORM_ENABLED=false`, `ANCHOR_S3_PROVIDER_MODE=disabled`). Supabase Storage is not AWS S3 Object Lock `COMPLIANCE` WORM storage.

---

## 2. Same-Origin API Proxy vs. Authenticated Streaming Architecture

### Evaluation of Vercel Same-Origin Rewrites
Using Vercel `rewrites` (`/api/:path* -> https://<render-host>/api/:path*`) puts REST calls on the Vercel origin, which helps cookie scope. However, **static Vercel rewrites alone fail two strict requirements** for TrustChain AI:
1. **Multi-Organization Header Forwarding (`X-Organization-Id`)**: Native browser `EventSource` cannot send custom headers (`Authorization: Bearer` or `X-Organization-Id`) even on a same-origin rewrite, so SSE streams fail or read only the first organization membership whenever a user switches organizations.
2. **SSE Buffering & Proxy Timeouts**: Vercel static/serverless proxy layers impose execution/idle timeouts (10s–60s on Hobby) and do not guarantee unbuffered chunk delivery over 30–60s Render cold starts or 42s+ live audit pipelines.

### Implemented Solution (`fetch` + `ReadableStream` SSE Client + Poll Fallback)
All live streaming views (`InvestigationPage`, `InvestigationWorkspacePage`, `OrchestratorPage`) use [`subscribeSseStream`](frontend/src/services/sseClient.ts) backed by `fetch()` + `ReadableStream`:
- Sends **`Authorization: Bearer`**, active **`X-Organization-Id`**, **`X-CSRF-Token`**, and `credentials: 'include'` cleanly across origins.
- Parses incremental SSE frames (`id:`, `event:`, `data:`) with zero buffering and ignores `: keep-alive` 20-second heartbeat comments cleanly.
- Sends **`Last-Event-ID`** automatically on reconnect and activates a safe **`onPollFallback`** status poller if an intermediate proxy drops the stream.
- Cancels cleanly on unmount via `AbortController`.

**Optional Reverse Proxy Configuration**: When `VITE_API_BASE_URL` is left blank (local Vite dev/preview via [frontend/vite.config.ts](frontend/vite.config.ts), or Nginx/Cloudflare/Vercel custom-domain reverse proxy routing `/api`, `/health`, `/ready`, `/metrics`), all `fetch` requests, file uploads, PDF downloads, and `subscribeSseStream` streams route transparently through `/api/...` on the frontend origin.

---

## 3. Supabase Production Configuration

1. **PostgreSQL (`ap-southeast-2`)**:
   - Confirm schema and indexes are applied (already provisioned with 61 tables + performance indexes).
   - If applying future additive migrations manually before a release:
     ```powershell
     $env:ENVIRONMENT="production"
     $env:DATABASE_URL="postgresql+psycopg2://USER:PASSWORD@HOST:5432/postgres?sslmode=require"
     $env:JWT_SECRET_KEY="<32+-char-random-secret>"
     $env:CHECKPOINT_SIGNING_KEY="<distinct-32+-char-random-secret>"
     python -m app.database.migrate
     ```
   - Keep `AUTO_MIGRATE=false` in Render. Production startup refuses `sslmode=disable` and auto-applies `sslmode=require` if omitted.
   - Always cap `DB_POOL_SIZE=5` and `DB_MAX_OVERFLOW=5` on Render so Supabase Session Pooler connections (`port 5432`) are never exhausted.
2. **Supabase S3 Storage (`ap-southeast-2`)**:
   - Ensure bucket `trustchain-documents` has **Public bucket toggled OFF**.
   - Never expose `S3_ACCESS_KEY_ID` or `S3_SECRET_ACCESS_KEY` to `frontend/.env*` or Vercel `VITE_*` variables.

---

## 4. Generating Required Production Secrets

Generate **two distinct** >=32-character secrets locally (never commit or paste into `render.yaml` or `.env.staging`):

```bash
python -c "import secrets; print('JWT_SECRET_KEY=' + secrets.token_urlsafe(48)); print('CHECKPOINT_SIGNING_KEY=' + secrets.token_urlsafe(48))"
```

Startup validation blocks boot if `CHECKPOINT_SIGNING_KEY == JWT_SECRET_KEY` or either key is under 32 characters.

---

## 5. Render Backend Setup (`render.yaml`)

Deploy via [render.yaml](render.yaml) (Docker runtime, `rootDir: backend`, `region: singapore`, `plan: free`, `numInstances: 1`, `healthCheckPath: /health`).

### Variables Pre-Configured in `render.yaml` (Automatic)
- `ENVIRONMENT=production` (disables `/docs`, `/redoc`, `/openapi.json` by default and blocks dev defaults)
- `AUTO_MIGRATE=false`
- `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=5`, `REDIS_URL=""`
- `CHECKPOINT_REQUIRE_SEPARATE_KEY=true`, `CHECKPOINT_SIGNING_KEY_ID=trustchain-checkpoint-v1`
- `COOKIE_SECURE=true`, `COOKIE_SAMESITE=none`, `CSRF_ENABLED=true`
- `STORAGE_PROVIDER=supabase_s3`, `S3_BUCKET_NAME=trustchain-documents`, `S3_REGION=ap-southeast-2`, `S3_PRESIGN_EXPIRY_SECONDS=300`
- `MALWARE_SCAN_ENABLED=true`
- `ANCHOR_MODE=disabled`, `ANCHOR_TSA_ENABLED=false`, `ANCHOR_WORM_ENABLED=false`, `ANCHOR_S3_PROVIDER_MODE=disabled`
- `LLM_PROVIDER=auto`

### Variables That MUST Be Configured Manually in Render Dashboard (`sync: false`)
| Variable | Description |
| --- | --- |
| `DATABASE_URL` | Supabase PostgreSQL URI (`postgresql+psycopg2://...?sslmode=require`). |
| `JWT_SECRET_KEY` | Random >=32-char signing secret for access JWTs. |
| `CHECKPOINT_SIGNING_KEY` | Distinct >=32-char HMAC secret for audit checkpoint signing. |
| `S3_ENDPOINT_URL` | Complete HTTPS Supabase S3 endpoint (`https://<project-ref>.storage.supabase.co/storage/v1/s3`). |
| `S3_ACCESS_KEY_ID` | Supabase Storage S3 access key ID. |
| `S3_SECRET_ACCESS_KEY` | Supabase Storage S3 secret access key. |
| `CORS_ORIGINS` | Exact Vercel production origin (`https://<your-app>.vercel.app`, no trailing slash or `*`). |
| `CORS_ORIGIN_REGEX` | Optional regex for Vercel preview URLs (`^https://<project>-[a-z0-9-]+\.vercel\.app$`). |
| `OPENAI_API_KEY` / `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` | Optional live LLM key(s); heuristic fallback activates automatically when unset. |

---

## 6. Vercel Frontend Setup

1. Create a Vercel project connected to this repository with **Root Directory** = `frontend`.
2. Verify build settings match [frontend/vercel.json](frontend/vercel.json):
   - Framework Preset: `Vite`
   - Build Command: `npm run build`
   - Output Directory: `dist`
3. Configure **Manual Dashboard Environment Variable** in Vercel **before** deploying (Vite bakes env vars at build time):
   - `VITE_API_BASE_URL=https://<your-render-service>.onrender.com` (no trailing slash; never put backend secrets in `VITE_*`).

---

## 7. Recommended Deployment Order

1. **Verify Supabase**: Confirm database tables exist and `trustchain-documents` bucket is private (`Public bucket = OFF`).
2. **Deploy Render Backend**: Push repo -> create Web Service from `render.yaml` -> enter all Render manual variables (`DATABASE_URL`, `JWT_SECRET_KEY`, `CHECKPOINT_SIGNING_KEY`, `S3_*`, LLM keys, temporary `CORS_ORIGINS=http://localhost:5173`).
3. **Verify Backend Health & Readiness**: Confirm `GET /health` and `GET /ready` return HTTP `200`.
4. **Deploy Vercel Frontend**: Configure Root Directory `frontend` and `VITE_API_BASE_URL=https://<your-render-service>.onrender.com` -> deploy.
5. **Finalize CORS**: Set `CORS_ORIGINS=https://<your-vercel-app>.vercel.app` (and `CORS_ORIGIN_REGEX` if previews are enabled) in Render -> wait for automatic restart.

---

## 8. Health, Readiness, Auth & SSE Smoke Tests

1. **Health & Readiness**:
   - `GET https://<render-url>/health` -> `200 {"status": "ok", ...}`
   - `GET https://<render-url>/ready` -> `200 {"ready": true, "database": "ok", "database_dialect": "postgresql", "storage": "healthy"}`
   - `GET https://<render-url>/docs` -> `404 Not Found` (verifying production API docs hiding).
2. **Auth & Org Isolation Smoke Test**:
   - Open `https://<vercel-app>.vercel.app`: verify Sign In renders immediately (`0` `/api/auth/me` `401` calls).
   - Register an isolated test user (`smoke_<id>@example.com`), dismiss onboarding, reload page (`page.reload()`), verify modal remains dismissed, create a second organization, switch orgs cleanly, sign out, and confirm protected routes redirect back to Sign In with cache cleared.
3. **SSE Streaming & PDF Export Smoke Test** *(in the isolated test org, never modifying existing demo data)*:
   - Upload a small `.txt` or `.pdf` report via **New Audit** -> confirm `GET /api/audits/<id>/stream` delivers stage updates, transitions to **View Audit Results** without buffering, and exports valid PDF bytes (`%PDF-`) with `Content-Disposition` filename preserved.
4. **Read-Only Existing Demo Check**:
   - Verify existing demo investigation `INV-27206676` and audit `AUD-1BC7435C` load claims, contradictions, Evidence Graph, Domain Intelligence, and PDF exports cleanly.

---

## 9. Rollback Instructions

- **Frontend (Vercel)**: Vercel Dashboard -> Deployments -> select last known good deployment -> **Promote to Production** (instant rollback).
- **Backend (Render)**: Render Dashboard -> Events/Deploys -> **Rollback** to previous healthy build. Keep `AUTO_MIGRATE=false`.
- **Database (Supabase)**: `run_safe_migrations` only performs additive changes (`ADD COLUMN` / `CREATE INDEX IF NOT EXISTS`). Previous backend releases stay compatible; only restore from a pre-release `pg_dump -F c` backup if data corruption occurs.
