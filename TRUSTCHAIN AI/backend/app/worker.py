"""
Standalone distributed background worker entrypoint (`python -m app.worker`).
Polls Redis queue (when REDIS_URL is configured and reachable) or DB-persisted
Queued tasks, recovers stale leases on boot, runs bounded external checkpoint
anchoring & retry sweeps, preserves unknown task messages without loss, and
handles SIGTERM/SIGINT gracefully.
"""
import asyncio
import json
import logging
import signal
import socket
from typing import Any, Callable, Optional
import uuid
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.session import SessionLocal
from app.models.security import BackgroundTaskRecord
from app.services.anchoring.coordinator import AnchorCoordinator
from app.services.audit_pipeline_service import audit_pipeline_service
from app.services.investigation_service import investigation_service
from app.services.task_queue_service import (
    REDIS_QUEUE_KEY,
    NonRetryingTaskError,
    task_queue_service,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("trustchain.worker")

SUPPORTED_TASK_TYPES = (
    "single_document_audit",
    "multi_document_investigation",
    "external_checkpoint_anchor",
)
_MAX_REDIS_SCAN_PER_CYCLE = 50


async def _run_external_checkpoint_anchor(
    checkpoint_id: str,
    organization_id: Optional[str] = None,
    *,
    session_factory: Callable[[], Session] = SessionLocal,
    coordinator: Optional[AnchorCoordinator] = None,
) -> None:
    if not isinstance(checkpoint_id, str) or not checkpoint_id.strip():
        raise NonRetryingTaskError("external_checkpoint_anchor task missing valid checkpoint_id resource_id.")
    coord = coordinator or AnchorCoordinator()
    res = await asyncio.to_thread(
        coord.anchor_checkpoint_with_factory,
        session_factory,
        checkpoint_id.strip(),
        expected_organization_id=organization_id,
    )
    if res.anchor_status == "anchored" and res.externally_anchored is True:
        return
    raise NonRetryingTaskError(
        f"{res.anchor_status}: {res.last_error or 'external checkpoint anchoring did not verify'}"
    )


def _build_coro_factory(
    task_type: str,
    resource_id: str,
    *,
    organization_id: Optional[str] = None,
    session_factory: Callable[[], Session] = SessionLocal,
    coordinator: Optional[AnchorCoordinator] = None,
):
    if task_type == "single_document_audit":
        return lambda: audit_pipeline_service.run_pipeline(resource_id)
    if task_type == "multi_document_investigation":
        return lambda: investigation_service.run_investigation_pipeline(resource_id)
    if task_type == "external_checkpoint_anchor":
        return lambda: _run_external_checkpoint_anchor(
            resource_id,
            organization_id=organization_id,
            session_factory=session_factory,
            coordinator=coordinator,
        )
    return None


def _poll_next_redis_task(redis_client: Any) -> Optional[dict[str, Any]]:
    """
    Pops the next supported task from Redis without discarding unknown task types.
    Unknown task messages are re-queued intact so no messages are lost.
    """
    queue_len = int(redis_client.llen(REDIS_QUEUE_KEY) or 0)
    if queue_len <= 0:
        return None
    scan_limit = min(queue_len, _MAX_REDIS_SCAN_PER_CYCLE)
    for _ in range(scan_limit):
        raw_item = redis_client.lpop(REDIS_QUEUE_KEY)
        if raw_item is None:
            return None
        try:
            msg = json.loads(raw_item)
        except Exception:
            # Preserve malformed/foreign payloads rather than silently discarding
            redis_client.rpush(REDIS_QUEUE_KEY, raw_item)
            continue

        task_type = msg.get("task_type") if isinstance(msg, dict) else None
        if (
            not isinstance(msg, dict)
            or task_type not in SUPPORTED_TASK_TYPES
            or not msg.get("task_id")
            or not msg.get("resource_id")
        ):
            redis_client.rpush(REDIS_QUEUE_KEY, raw_item)
            continue
        return msg
    return None


async def process_worker_cycle(
    *,
    worker_id: str,
    redis_client: Optional[Any] = None,
    session_factory: Callable[[], Session] = SessionLocal,
    coordinator: Optional[AnchorCoordinator] = None,
    enable_retry_sweep: bool = True,
) -> bool:
    """
    Executes a single bounded worker poll/dispatch cycle across Redis, DB task queue,
    and external checkpoint retry sweeps. Returns True if work was dispatched.
    """
    dispatched = False
    if redis_client is not None:
        try:
            msg = _poll_next_redis_task(redis_client)
            if msg is not None:
                factory = _build_coro_factory(
                    msg["task_type"],
                    msg["resource_id"],
                    organization_id=msg.get("organization_id"),
                    session_factory=session_factory,
                    coordinator=coordinator,
                )
                if factory:
                    await task_queue_service._execute_with_retry(
                        msg["task_id"],
                        factory,
                        worker_id=worker_id,
                        session_factory=session_factory,
                        retry_on_exception=(msg["task_type"] != "external_checkpoint_anchor"),
                    )
                    dispatched = True
        except Exception as exc:
            logger.warning("Redis poll error (%s); checking DB queue.", type(exc).__name__)

    if not dispatched:
        db = session_factory()
        try:
            queued = (
                db.query(BackgroundTaskRecord)
                .filter(
                    BackgroundTaskRecord.status == "Queued",
                    BackgroundTaskRecord.task_type.in_(SUPPORTED_TASK_TYPES),
                )
                .order_by(BackgroundTaskRecord.created_at.asc())
                .first()
            )
            if queued:
                factory = _build_coro_factory(
                    queued.task_type,
                    queued.resource_id,
                    organization_id=queued.organization_id,
                    session_factory=session_factory,
                    coordinator=coordinator,
                )
                if factory:
                    await task_queue_service._execute_with_retry(
                        queued.id,
                        factory,
                        worker_id=worker_id,
                        session_factory=session_factory,
                        retry_on_exception=(queued.task_type != "external_checkpoint_anchor"),
                    )
                    dispatched = True
        finally:
            db.close()

    if not dispatched and enable_retry_sweep:
        coord = coordinator or AnchorCoordinator()
        if coord.anchor_mode != "disabled":
            sweep_results = await asyncio.to_thread(coord.run_retry_sweep, session_factory, limit=5)
            if sweep_results:
                dispatched = True

    return dispatched


async def run_worker_loop(
    once: bool = False,
    *,
    session_factory: Callable[[], Session] = SessionLocal,
    coordinator: Optional[AnchorCoordinator] = None,
    redis_client: Optional[Any] = None,
) -> None:
    worker_id = f"{socket.gethostname()}-{uuid.uuid4().hex[:6]}"
    task_queue_service.startup()
    stop_event = asyncio.Event()

    for sig_name in ("SIGINT", "SIGTERM"):
        if hasattr(signal, sig_name):
            try:
                asyncio.get_running_loop().add_signal_handler(getattr(signal, sig_name), stop_event.set)
            except NotImplementedError:
                pass

    db = session_factory()
    try:
        rec_summary = task_queue_service.recover_stale_tasks(db)
        logger.info("Worker %s boot recovery: %s", worker_id, rec_summary)
    finally:
        db.close()

    active_redis = redis_client if redis_client is not None else task_queue_service._get_redis_client()
    logger.info("Worker %s started (redis_configured=%s)", worker_id, bool(active_redis))

    while not stop_event.is_set():
        dispatched = await process_worker_cycle(
            worker_id=worker_id,
            redis_client=active_redis,
            session_factory=session_factory,
            coordinator=coordinator,
            enable_retry_sweep=True,
        )
        if once:
            break
        if not dispatched:
            await asyncio.sleep(settings.WORKER_POLL_INTERVAL_SECONDS)

    await task_queue_service.shutdown()
    logger.info("Worker %s shut down cleanly.", worker_id)


if __name__ == "__main__":
    asyncio.run(run_worker_loop())
