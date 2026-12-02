# Production Deployment Guide (`PRODUCTION_DEPLOYMENT.md`)

**Status**: `Implemented` (Configuration, Docker Compose, Pooling, Dialect-Aware Migrations, Observability); Live Production Cluster Deployment `Not yet tested`.

## 1. Environment Separation
`Settings.ENVIRONMENT` (`backend/app/core/config.py`) supports:
- `development`: SQLite permitted, local storage, `COOKIE_SECURE=false`.
- `testing`: Isolated test execution.
- `staging`: Requires strong `JWT_SECRET_KEY` (>=32 chars, non-default).
- `production`: Blocks startup unless `JWT_SECRET_KEY` >=32 chars, `DATABASE_URL` is non-SQLite (PostgreSQL), and `COOKIE_SECURE=true`.

## 2. Database & Migrations
- **PostgreSQL Pooling**: `session.py` configures `pool_size=DB_POOL_SIZE` (default 10), `max_overflow=DB_MAX_OVERFLOW` (default 20), and `pool_pre_ping=True`.
- **Safe Migrations**: `run_safe_migrations(engine)` uses SQLAlchemy `inspect(engine)` to add missing columns safely on both SQLite and PostgreSQL without dropping or overwriting user rows.

## 3. Distributed Background Worker Requirements
- Currently, `TaskQueueService` executes via local `asyncio` worker fallback when `REDIS_URL` is unset, backed by `BackgroundTaskRecord` (`idempotency_key`, `retry_count`, `max_retries`), `AgentWorkerLease` (120s TTL), and `AgentExecutionCheckpoint`.
- **Production Requirement**: For horizontal multi-worker scaling, configure `REDIS_URL` and run dedicated Celery/RQ worker processes sharing the PostgreSQL database and S3 object storage (`STORAGE_BACKEND=s3`).

## 4. Storage & Observability
- **Storage**: Set `STORAGE_BACKEND=s3`, `S3_BUCKET`, `S3_REGION` (AES-256 SSE enabled in `StorageService.save_document`).
- **Health & Metrics**:
  - `GET /health` (unauthenticated liveness)
  - `GET /ready` (unauthenticated DB readiness probe)
  - `GET /metrics` (requires `view_monitoring` permission; exposes latency avg/p95, error rate %, worker health, storage health, token consumption, estimated cost, and structured `X-Request-ID` logs without secrets).

## 5. Rollback Procedure
1. Stop application containers (`docker compose down`).
2. Restore pre-deployment PostgreSQL dump (`pg_restore`) or SQLite snapshot (see `BACKUP_AND_RECOVERY.md`).
3. Deploy previous container image tag and verify `/ready` and `/health`.
