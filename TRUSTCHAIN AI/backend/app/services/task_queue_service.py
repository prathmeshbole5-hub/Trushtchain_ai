import asyncio
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Optional
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.session import SessionLocal
from app.models.maturity import AgentWorkerLease
from app.models.security import BackgroundTaskRecord

logger = logging.getLogger("trustchain.tasks")

REDIS_QUEUE_KEY = "trustchain:task_queue"


class NonRetryingTaskError(RuntimeError):
    """Task error that marks the task Failed immediately without TaskQueueService mini-retries."""


class TaskQueueService:
    """
    Persistent background task manager supporting idempotency, retries with
    exponential backoff, timeouts, lease-backed recovery, Redis queueing
    (when REDIS_URL is configured and reachable), and graceful shutdown.
    """

    def __init__(self) -> None:
        self._active_tasks: dict[str, asyncio.Task] = {}
        self._shutting_down: bool = False

    def startup(self) -> None:
        self._shutting_down = False

    @staticmethod
    def _get_redis_client():
        if not settings.REDIS_URL:
            return None
        try:
            import redis  # type: ignore

            return redis.from_url(settings.REDIS_URL, decode_responses=True, socket_connect_timeout=2)
        except Exception as exc:
            logger.warning("Redis client unavailable (%s)", type(exc).__name__)
            return None

    def ping_redis(self) -> dict[str, Any]:
        if not settings.REDIS_URL:
            return {"configured": False, "connected": False, "status": "not_configured"}
        client = self._get_redis_client()
        if not client:
            return {"configured": True, "connected": False, "status": "client_missing"}
        try:
            ok = bool(client.ping())
            queue_len = int(client.llen(REDIS_QUEUE_KEY)) if ok else 0
            return {"configured": True, "connected": ok, "queue_depth": queue_len, "status": "healthy" if ok else "unhealthy"}
        except Exception as exc:
            return {"configured": True, "connected": False, "status": f"unreachable ({type(exc).__name__})"}

    def _push_to_redis_if_configured(
        self,
        rec: BackgroundTaskRecord,
        dispatch_local: bool,
    ) -> bool:
        if settings.REDIS_URL and not dispatch_local:
            r_client = self._get_redis_client()
            if r_client is not None:
                try:
                    r_client.rpush(
                        REDIS_QUEUE_KEY,
                        json.dumps(
                            {
                                "task_id": rec.id,
                                "organization_id": rec.organization_id,
                                "resource_id": rec.resource_id,
                                "task_type": rec.task_type,
                            }
                        ),
                    )
                    return True
                except Exception as exc:
                    logger.warning(
                        "Redis push failed for %s (%s); falling back to DB/local execution.",
                        rec.id,
                        type(exc).__name__,
                    )
        return False

    def enqueue(
        self,
        db: Session,
        organization_id: str,
        resource_id: str,
        task_type: str,
        coro_factory: Callable[[], Awaitable[None]],
        idempotency_key: Optional[str] = None,
        dispatch_local: bool = True,
        allow_retry_on_failed: bool = False,
    ) -> BackgroundTaskRecord:
        if idempotency_key:
            existing = (
                db.query(BackgroundTaskRecord)
                .filter(BackgroundTaskRecord.idempotency_key == idempotency_key)
                .first()
            )
            if existing:
                if existing.organization_id != organization_id or existing.resource_id != resource_id:
                    raise ValueError("Idempotency key conflict across tenant or resource scope.")
                if existing.status in ("Queued", "Running", "Completed"):
                    return existing
                if existing.status == "Failed" and allow_retry_on_failed:
                    # Atomically re-queue the failed record without violating unique(idempotency_key)
                    updated = (
                        db.query(BackgroundTaskRecord)
                        .filter(
                            BackgroundTaskRecord.id == existing.id,
                            BackgroundTaskRecord.organization_id == organization_id,
                            BackgroundTaskRecord.resource_id == resource_id,
                            BackgroundTaskRecord.status == "Failed",
                        )
                        .update(
                            {
                                BackgroundTaskRecord.status: "Queued",
                                BackgroundTaskRecord.retry_count: 0,
                                BackgroundTaskRecord.progress_pct: 0,
                                BackgroundTaskRecord.error_details: None,
                                BackgroundTaskRecord.completed_at: None,
                            },
                            synchronize_session=False,
                        )
                    )
                    db.commit()
                    db.refresh(existing)
                    if updated == 1:
                        pushed = self._push_to_redis_if_configured(existing, dispatch_local)
                        if not pushed and dispatch_local and not self._shutting_down:
                            task_id = existing.id
                            t = asyncio.create_task(self._execute_with_retry(task_id, coro_factory))
                            self._active_tasks[task_id] = t
                            t.add_done_callback(lambda _: self._active_tasks.pop(task_id, None))
                    return existing
                if existing.status == "Failed":
                    return existing

        rec = BackgroundTaskRecord(
            id=f"TSK-{uuid.uuid4().hex[:8].upper()}",
            organization_id=organization_id,
            resource_id=resource_id,
            task_type=task_type,
            status="Queued",
            idempotency_key=idempotency_key,
            max_retries=settings.TASK_MAX_RETRIES,
            progress_pct=0,
            metadata_json={"queue_backend": "redis" if settings.REDIS_URL else "local_asyncio"},
        )
        db.add(rec)
        try:
            db.commit()
            db.refresh(rec)
        except IntegrityError:
            db.rollback()
            if not idempotency_key:
                raise
            winner = (
                db.query(BackgroundTaskRecord)
                .filter(BackgroundTaskRecord.idempotency_key == idempotency_key)
                .first()
            )
            if winner is None or winner.organization_id != organization_id or winner.resource_id != resource_id:
                raise
            return winner

        if self._push_to_redis_if_configured(rec, dispatch_local):
            return rec

        if dispatch_local and not self._shutting_down:
            task_id = rec.id
            t = asyncio.create_task(self._execute_with_retry(task_id, coro_factory))
            self._active_tasks[task_id] = t
            t.add_done_callback(lambda _: self._active_tasks.pop(task_id, None))
        return rec

    async def _execute_with_retry(
        self,
        task_id: str,
        coro_factory: Callable[[], Awaitable[None]],
        worker_id: str = "api-local-worker",
        session_factory: Optional[Callable[[], Session]] = None,
        retry_on_exception: bool = True,
    ) -> None:
        db = (session_factory or SessionLocal)()
        lease_id: Optional[str] = None
        try:
            rec = db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.id == task_id).first()
            if not rec or rec.status in ("Completed", "Cancelled"):
                return

            now = datetime.now(timezone.utc)
            # Expire any stale active lease atomically before attempting exclusive claim
            stale_leases = (
                db.query(AgentWorkerLease)
                .filter(AgentWorkerLease.task_id == task_id, AgentWorkerLease.status == "active")
                .all()
            )
            for active_lease in stale_leases:
                exp = active_lease.lease_expires_at
                exp_utc = exp.replace(tzinfo=timezone.utc) if exp.tzinfo is None else exp
                if exp_utc > now:
                    logger.info(
                        "Skipping duplicate execution of %s; active lease held by %s",
                        task_id,
                        active_lease.worker_id,
                    )
                    return
                active_lease.status = "expired"
            db.flush()

            lease = AgentWorkerLease(
                id=f"LSE-{uuid.uuid4().hex[:8].upper()}",
                organization_id=rec.organization_id,
                investigation_id=rec.resource_id,
                task_id=task_id,
                worker_id=worker_id,
                status="active",
                lease_expires_at=now + timedelta(seconds=120),
                heartbeat_at=now,
            )
            db.add(lease)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                logger.info("Skipping duplicate execution of %s; concurrent worker claimed lease.", task_id)
                return
            lease_id = lease.id

            attempt = rec.retry_count
            while attempt <= rec.max_retries:
                if self._shutting_down:
                    rec.status = "Queued"
                    rec.error_details = "Interrupted by graceful shutdown; queued for recovery."
                    db.commit()
                    return

                rec.status = "Running"
                rec.started_at = rec.started_at or datetime.now(timezone.utc)
                rec.retry_count = attempt
                rec.progress_pct = 15
                db.commit()

                try:
                    await asyncio.wait_for(coro_factory(), timeout=settings.TASK_TIMEOUT_SECONDS)
                    rec.status = "Completed"
                    rec.progress_pct = 100
                    rec.completed_at = datetime.now(timezone.utc)
                    rec.error_details = None
                    db.commit()
                    return
                except asyncio.CancelledError:
                    rec.status = "Queued"
                    rec.error_details = "Worker task cancelled during shutdown; queued for recovery."
                    db.commit()
                    raise
                except NonRetryingTaskError as exc:
                    rec.status = "Failed"
                    rec.completed_at = datetime.now(timezone.utc)
                    rec.error_details = str(exc)
                    db.commit()
                    return
                except Exception as exc:
                    if not retry_on_exception:
                        rec.status = "Failed"
                        rec.completed_at = datetime.now(timezone.utc)
                        rec.error_details = f"{type(exc).__name__}: {exc}"
                        db.commit()
                        return
                    attempt += 1
                    rec.retry_count = attempt
                    rec.error_details = f"Attempt {attempt} failed: {type(exc).__name__}: {exc}"
                    if attempt > rec.max_retries:
                        rec.status = "Failed"
                        rec.completed_at = datetime.now(timezone.utc)
                        db.commit()
                        logger.error("Task %s exhausted retries (task_id=%s): %s", task_id, task_id, rec.error_details)
                        return
                    db.commit()
                    await asyncio.sleep(min(2 ** attempt, 8))
        finally:
            if lease_id:
                ls = db.query(AgentWorkerLease).filter(AgentWorkerLease.id == lease_id).first()
                if ls and ls.status == "active":
                    ls.status = "released"
                    db.commit()
            db.close()

    def recover_stale_tasks(self, db: Session) -> dict[str, Any]:
        """
        Recovers tasks left in 'Running' after a crash or expired worker lease,
        re-queueing eligible retries without duplicating completed tasks.
        """
        now = datetime.now(timezone.utc)
        running_tasks = db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.status == "Running").all()
        recovered_ids: list[str] = []
        exhausted_ids: list[str] = []
        expired_leases = 0

        for rec in running_tasks:
            leases = (
                db.query(AgentWorkerLease)
                .filter(AgentWorkerLease.task_id == rec.id, AgentWorkerLease.status == "active")
                .all()
            )
            has_live_lease = False
            for ls in leases:
                exp = ls.lease_expires_at.replace(tzinfo=timezone.utc) if ls.lease_expires_at.tzinfo is None else ls.lease_expires_at
                if exp > now:
                    has_live_lease = True
                else:
                    ls.status = "expired"
                    expired_leases += 1
            if has_live_lease:
                continue

            if rec.retry_count < rec.max_retries:
                rec.status = "Queued"
                rec.retry_count += 1
                rec.error_details = "Recovered after stale/expired worker lease."
                recovered_ids.append(rec.id)
            else:
                rec.status = "Failed"
                rec.completed_at = now
                rec.error_details = "Marked failed during recovery: max retries exhausted."
                exhausted_ids.append(rec.id)

        db.commit()
        return {
            "recovered_task_ids": recovered_ids,
            "exhausted_task_ids": exhausted_ids,
            "expired_leases_cleared": expired_leases,
        }

    async def shutdown(self) -> None:
        self._shutting_down = True
        pending = list(self._active_tasks.values())
        if pending:
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        self._active_tasks.clear()

    def worker_health(self, db: Session) -> dict[str, Any]:
        queued = db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.status == "Queued").count()
        running = db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.status == "Running").count()
        failed = db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.status == "Failed").count()
        completed = db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.status == "Completed").count()
        redis_info = self.ping_redis()
        return {
            "worker_mode": "redis_distributed_worker" if settings.REDIS_URL else "local_asyncio_worker",
            "status": "healthy" if (not settings.REDIS_URL or redis_info["connected"]) else "degraded",
            "redis": redis_info,
            "active_in_memory": len(self._active_tasks),
            "queued": queued,
            "running": running,
            "completed": completed,
            "failed": failed,
        }


task_queue_service = TaskQueueService()
