# Production Operations Runbook (`PRODUCTION_OPERATIONS_RUNBOOK.md`)

**Status**: `Implemented` & `Documented`.

## 1. Health & Telemetry Endpoints
- `GET /health`: Unauthenticated process liveness (`{"status": "ok", "version": "0.9.0-phase9"}`).
- `GET /ready`: Unauthenticated readiness checking DB (`SELECT 1`), Redis (`PING` when `REDIS_URL` set), and S3 (`head_bucket` when `STORAGE_BACKEND=s3`). Returns `503` if any required dependency is unhealthy.
- `GET /metrics`: Requires `view_monitoring` permission; exposes `p50`/`p95`/`p99` latency, `error_rate_pct`, `worker` queue depth/failed tasks, `storage` status, `ai_provider` telemetry, `token_consumption`, and `estimated_cost_usd`.
- Correlation IDs: Every HTTP response carries `X-Request-ID`; structured JSON logs redact `Bearer` tokens, API keys, and passwords via `redact_sensitive_text()`.

## 2. Operational Incident Procedures
- **Recover Stuck Tasks**: Call `POST /api/ops/tasks/recover` (`manage_org`) to expire dead worker leases and re-queue eligible `Running` tasks, or `POST /api/orchestrator/{investigation_id}/recover`.
- **Restart Failed Worker**: Restart the `worker` container (`docker compose -f docker-compose.staging.yml restart worker`); boot recovery automatically checks stale leases.
- **Disable Unhealthy AI Provider**: Call `POST /api/settings/provider` with `{"llm_provider": "heuristic"}` or switch `LLM_PROVIDER` env var to force deterministic fallback without downtime.
- **Rotate Secrets**: Update `JWT_SECRET_KEY` / `S3_SECRET_KEY` in secret manager, invalidate `refresh_tokens` (`UPDATE refresh_tokens SET revoked = true`), and restart `backend` + `worker`.
- **Restore Database**: Stop `backend` and `worker`, restore checksummed dump (`pg_restore --clean --if-exists`), run `POST /api/integrity/verify` on critical audits, and restart services.
- **Recover Document Storage**: Re-sync S3 objects from versioned bucket/replica and verify `StorageService.verify_document_hash()`.
- **Rollback Deployment**: `docker compose -f docker-compose.staging.yml down`, restore pre-migration DB snapshot if schema changed, and deploy previous image tag.
