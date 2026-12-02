# Staging Deployment Guide (`STAGING_DEPLOYMENT_GUIDE.md`)

**Status**: `Implemented` & `Configured` (`.env.staging.example`, `docker-compose.staging.yml`, `Dockerfile` healthchecks, `app.database.migrate`, `app.worker`); `Not tested` in a live Docker host because Docker is unavailable on this local Windows workstation.

## 1. Environment Separation
- `ENVIRONMENT=development`: SQLite + local storage + `AUTO_MIGRATE=true`.
- `ENVIRONMENT=testing`: Automated pytest isolation.
- `ENVIRONMENT=staging`: Requires strong `JWT_SECRET_KEY` (>=32 chars), `AUTO_MIGRATE=false`, PostgreSQL, Redis, MinIO/S3.
- `ENVIRONMENT=production`: Requires strong `JWT_SECRET_KEY`, non-SQLite `DATABASE_URL`, `COOKIE_SECURE=true`, `AUTO_MIGRATE=false`.

## 2. Reproducible Staging Startup
1. Copy template and supply real secrets:
   ```bash
   cp .env.staging.example .env.staging
   ```
2. Start infrastructure (`postgres`, `redis`, `minio`) and run explicit migration + app + worker + nginx:
   ```bash
   docker compose -f docker-compose.staging.yml up --build -d
   ```
   - `migrate` runs `python -m app.database.migrate` once before `backend` and `worker` start (`service_completed_successfully`).
   - `backend` and `worker` have `stop_grace_period: 30s` and handle `SIGTERM`/`SIGINT` via `task_queue_service.shutdown()`.

## 3. Verification & Shutdown
- Check liveness/readiness: `curl http://localhost:8000/health` and `curl http://localhost:8000/ready`.
- Graceful shutdown:
  ```bash
  docker compose -f docker-compose.staging.yml down
  ```
