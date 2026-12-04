# TrustChain AI — Deployment Guide

## 1. Local Development
1. Copy `backend/.env.example` (or `.env.example`) to `backend/.env` and customize as needed.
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

---

## 2. Strictly Free-Tier Preview Deployment ($0/month)

| Component | Service | Plan | Notes |
|---|---|---|---|
| Frontend | **Vercel** | Hobby Free | Static Vite SPA (`frontend/`), `VITE_API_BASE_URL` |
| Backend API | **Render** | Free Web Service | Single Docker instance (`plan: free`, sleeps on idle) |
| PostgreSQL | **Neon** | Free | `DATABASE_URL` with `?sslmode=require`, `DB_POOL_SIZE=5` |
| Object Storage | **Cloudflare R2** | Free tier | S3-compatible private bucket (`STORAGE_BACKEND=s3`, `S3_REGION=auto`) |
| Redis (Optional) | **Upstash** | Free tier | Optional `rediss://` TLS URL; leave `REDIS_URL=""` to save quota |
| Background Worker | None (in-API) | — | Standard audits/investigations execute in API `asyncio`; keep `ANCHOR_MODE=disabled` |

### Step A: Neon PostgreSQL Setup & Manual Migration Checklist
1. Create a Neon Free project (PostgreSQL 16).
2. Copy **two** connection strings from Neon:
   - **Direct (unpooled)** URL (`...aws.neon.tech/neondb?sslmode=require`) for manual DDL migration.
   - **Pooled** URL (`...-pooler.aws.neon.tech/neondb?sslmode=require`) for Render `DATABASE_URL`.
3. **Never** enable `AUTO_MIGRATE=true` on the Render web service (`AUTO_MIGRATE=false` is enforced).
4. Run the idempotent additive migration once manually against the direct Neon URL before opening traffic:
   ```powershell
   $env:ENVIRONMENT="production"
   $env:DATABASE_URL="postgresql://USER:PASSWORD@HOST/neondb?sslmode=require"
   $env:JWT_SECRET_KEY="<32+-char-random-secret>"
   $env:CHECKPOINT_SIGNING_KEY="<distinct-32+-char-random-secret>"
   python -m app.database.migrate
   ```
5. Verify tables, partial unique indexes, and seeded `ORG-DEFAULT`:
   ```sql
   SELECT COUNT(*) FROM organizations WHERE id = 'ORG-DEFAULT';
   ```
6. **Quotas & Retention Warning**: Neon Free suspends compute after ~5 minutes of inactivity (cold reconnect ~0.5–2s; handled via `pool_pre_ping=True` and `pool_recycle=240`) and caps storage/compute hours (`0.5 GiB` storage). Do not rely on Neon Free for indefinite production audit/legal retention without snapshots (`pg_dump -F c`).
7. **Backup / Rollback**: Take a `pg_dump -F c` backup before applying future migrations. Because `run_safe_migrations` uses additive `ALTER TABLE ... ADD COLUMN` and `CREATE INDEX IF NOT EXISTS`, rollbacks restore the dump rather than dropping columns automatically.

### Step B: Object Storage Setup (Cloudflare R2 or Supabase S3)

#### Option 1 — Cloudflare R2
1. Create a **private** Cloudflare R2 bucket (do **not** enable public `r2.dev` URLs or public bucket policies).
2. Create an R2 API Token with **Object Read & Write** scoped strictly to that bucket.
3. Configure in Render:
   - `STORAGE_BACKEND=s3`
   - `S3_BUCKET=<bucket-name>`
   - `S3_ENDPOINT_URL=https://<ACCOUNT_ID>.r2.cloudflarestorage.com`
   - `S3_REGION=auto`
   - `S3_ACCESS_KEY=<r2-access-key-id>`
   - `S3_SECRET_KEY=<r2-secret-access-key>`

#### Option 2 — Supabase Storage (S3-Compatible Private Bucket)
1. In **Supabase Dashboard → Storage**, create a **private** bucket named `trustchain-documents` (keep **Public bucket** toggled **OFF** so objects are never anonymously accessible; TrustChain AI serves documents only via authenticated backend reads and short-lived presigned URLs).
2. In **Supabase Dashboard → Storage → Settings (S3 Access Keys)**, copy your complete S3 Endpoint URL (e.g. `https://<project-ref>.storage.supabase.co/storage/v1/s3` or the exact URL shown in your project's S3 section), note the bucket region (e.g. `ap-southeast-2`), and generate a new S3 Access Key ID + Secret Access Key.
3. Configure in `backend/.env` (local) or **Render Dashboard → Environment** (never in `frontend/.env*` or Vercel `VITE_*` variables):
   ```env
   STORAGE_PROVIDER=supabase_s3
   S3_ENDPOINT_URL=<EXACT_SUPABASE_S3_ENDPOINT>
   S3_REGION=ap-southeast-2
   S3_BUCKET_NAME=trustchain-documents
   S3_ACCESS_KEY_ID=<YOUR_SUPABASE_S3_ACCESS_KEY_ID>
   S3_SECRET_ACCESS_KEY=<YOUR_SUPABASE_S3_SECRET_ACCESS_KEY>
   ```
   *(The backend automatically maps `STORAGE_PROVIDER=supabase_s3`, `S3_BUCKET_NAME`, `S3_ACCESS_KEY_ID`, and `S3_SECRET_ACCESS_KEY` onto its canonical S3 storage client with `s3v4` signatures and path-style addressing, while also accepting `STORAGE_BACKEND=s3`, `S3_BUCKET`, `S3_ACCESS_KEY`, and `S3_SECRET_KEY`.)*
4. **Supabase Free-Tier Quotas & Limitations**:
   - Supabase Free includes **1 GB** storage, **5 GB** egress, and a **50 MB** default global file size limit (TrustChain AI also enforces `MAX_FILE_SIZE_MB=25` by default).
   - Free-tier Supabase projects may pause after 7 days of inactivity, causing temporary storage unavailability until woken.
   - **Important**: Neither Cloudflare R2 nor Supabase Storage provides **AWS S3 Object Lock (`COMPLIANCE` mode) WORM** guarantees. **Do NOT represent Supabase Storage as WORM.** Always keep `ANCHOR_MODE=disabled`, `ANCHOR_WORM_ENABLED=false`, and `ANCHOR_S3_PROVIDER_MODE=disabled` on free-tier deployments.
5. **Verify Uploads & Downloads**:
   - Call `GET /ready` and confirm `"storage": "healthy"` (confirming `head_bucket` passes against your private bucket).
   - Sign in, upload a small PDF/DOCX/TXT via **New Audit** or **Investigations**, and confirm in Supabase Storage UI that the object exists under `documents/<organization_id>/<organization_id>_<uuid>.<ext>`.
   - Trigger authenticated download/export in the UI (`GET /api/audits/{audit_id}/source` / report view) and confirm the uploaded bytes are retrieved intact without making the bucket public.

### Step C: Optional Upstash Redis Setup
- TrustChain AI uses `redis.from_url(REDIS_URL, decode_responses=True, socket_connect_timeout=2)` (`redis==5.2.1`), which supports Upstash TLS endpoints (`rediss://default:<TOKEN>@<HOST>.upstash.io:6379`).
- **Recommendation for $0 quota**: Leave `REDIS_URL` empty (`""`) on Render Free. Without a separate worker process, leaving `REDIS_URL` empty preserves authoritative DB task tracking (`local_asyncio_worker`) and avoids consuming Upstash daily commands on `/ready` or `/metrics` probes.

### Step D: Render Free Web Service
1. Create a single Free Web Service from [render.yaml](render.yaml) (Docker runtime, `rootDir: backend`, `plan: free`, `numInstances: 1`, `healthCheckPath: /health`).
2. Add all `sync: false` secrets in the Render Environment dashboard (`DATABASE_URL`, `JWT_SECRET_KEY`, `CHECKPOINT_SIGNING_KEY`, `S3_*`, `CORS_ORIGINS`).
3. Keep `ENVIRONMENT=production`, `AUTO_MIGRATE=false`, `ANCHOR_MODE=disabled`, `COOKIE_SECURE=true`, `COOKIE_SAMESITE=none`, `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=5`.
4. **Cold-start & Ephemeral Disk Limitations**: Render Free sleeps after ~15 minutes of inactivity (first request wakes container in ~30–60s) and wipes local container filesystem on restart/redeploy. All uploaded files must go to R2 (`STORAGE_BACKEND=s3`), which is enforced at runtime when `ENVIRONMENT=production`.

### Step E: Vercel Hobby Frontend
1. Import the repository on Vercel with **Root Directory** = `frontend` (`vercel.json` is in `frontend/vercel.json`).
2. Verify settings: Framework `Vite`, Build Command `npm run build`, Output Directory `dist`.
3. Add **only** `VITE_API_BASE_URL=https://<your-render-service>.onrender.com` (never add secrets or server API keys to `VITE_*` variables).
4. Update Render `CORS_ORIGINS` with the exact `https://<your-vercel-app>.vercel.app` URL.

### Step F: Preview Deployment Verification Checklist
1. Open Vercel app directly and hard-refresh `/login`, `/integrity`, `/investigations` (SPA fallback returns `index.html`).
2. Register first user & log in; verify `/api/auth/me` persists, test logout cookie clearing.
3. Confirm `CORS` headers allow Vercel origin cleanly and unauthenticated requests return `401`.
4. Upload a PDF/TXT on **New Audit** & **Investigations**; verify file exists in R2 bucket under `documents/<org_id>/`.
5. Run an audit and confirm SSE live progress + results load. Wait 15+ minutes for Render sleep/wake (or redeploy) and verify stored audit & R2 document retrieval still succeed.
6. Create and verify a local-only integrity checkpoint (`POST /api/integrity/{org_id}/checkpoint`, `POST /api/integrity/verify`) confirming `anchor_status=local_only`, `local_checkpoint_valid=true`, and `externally_anchored=false`.
7. Test authenticated PDF/JSON/CSV report downloads via UI export buttons.

---

## 3. Production Docker Compose (Self-Hosted)
1. Copy `.env.example` to `.env`, set `ENVIRONMENT=production`, strong >=32-char `JWT_SECRET_KEY` and `CHECKPOINT_SIGNING_KEY`, `COOKIE_SECURE=true`, and PostgreSQL credentials.
2. Run `python -m app.database.migrate`, then launch `docker compose up --build -d`.
