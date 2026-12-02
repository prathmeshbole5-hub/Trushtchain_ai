# Distributed Worker & Recovery Validation (`WORKER_RECOVERY_TESTS.md`)

**Status**:
- Task persistence, idempotency deduplication, lease expiration, stale `Running` recovery, retry exhaustion, and graceful shutdown: `Implemented` & `Passed` (tested locally against DB-backed task queue).
- Standalone worker entrypoint (`python -m app.worker`) & Redis `BLPOP`/`RPUSH` integration: `Implemented` & `Configured`; live Redis server test `Blocked` (`redis-server` unavailable locally).

## 1. Verified Worker Behaviors (`test_phase9_14_worker_lease_recovery_idempotency_and_exhaustion`)
1. **Idempotency / Duplicate Prevention**: Enqueueing two tasks with the same `idempotency_key` returns the existing `BackgroundTaskRecord` without creating a second task.
2. **Stale Lease & Crash Recovery**: A task left in `status="Running"` with an expired `AgentWorkerLease` is recovered by `task_queue_service.recover_stale_tasks(db)` back to `Queued` with `retry_count` incremented and expired lease marked `expired`.
3. **Retry Exhaustion**: A stale `Running` task with `retry_count >= max_retries` transitions to `Failed` cleanly with explicit `error_details`.
4. **Restart Lifecycle Reset**: `task_queue_service.startup()` resets `_shutting_down = False` on lifespan start, and `shutdown()` cancels/awaits active in-flight tasks on `SIGTERM`/`SIGINT`.
5. **Duplicate Finding Prevention**: `AuditPipelineService` deletes prior partial rows for `audit_id` inside its run before inserting claims/evidence/issues, preventing duplicate findings on retry.
