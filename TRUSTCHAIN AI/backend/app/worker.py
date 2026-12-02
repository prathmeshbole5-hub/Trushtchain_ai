"""
Standalone distributed background worker entrypoint (`python -m app.worker`).
Polls Redis queue (when REDIS_URL is configured and reachable) or DB-persisted
Queued tasks, recovers stale leases on boot, and handles SIGTERM/SIGINT gracefully.
"""
import asyncio
import json
import logging
import signal
import socket
import uuid
from app.core.config import settings
from app.database.session import SessionLocal
from app.models.security import BackgroundTaskRecord
from app.services.audit_pipeline_service import audit_pipeline_service
from app.services.investigation_service import investigation_service
from app.services.task_queue_service import REDIS_QUEUE_KEY, task_queue_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("trustchain.worker")


def _build_coro_factory(task_type: str, resource_id: str):
    if task_type == "single_document_audit":
        return lambda: audit_pipeline_service.run_pipeline(resource_id)
    if task_type == "multi_document_investigation":
        return lambda: investigation_service.run_investigation_pipeline(resource_id)
    return None


async def run_worker_loop(once: bool = False) -> None:
    worker_id = f"{socket.gethostname()}-{uuid.uuid4().hex[:6]}"
    stop_event = asyncio.Event()

    for sig_name in ("SIGINT", "SIGTERM"):
        if hasattr(signal, sig_name):
            try:
                asyncio.get_running_loop().add_signal_handler(getattr(signal, sig_name), stop_event.set)
            except NotImplementedError:
                pass

    db = SessionLocal()
    try:
        rec_summary = task_queue_service.recover_stale_tasks(db)
        logger.info("Worker %s boot recovery: %s", worker_id, rec_summary)
    finally:
        db.close()

    redis_client = task_queue_service._get_redis_client()
    logger.info("Worker %s started (redis_configured=%s)", worker_id, bool(redis_client))

    while not stop_event.is_set():
        dispatched = False
        if redis_client is not None:
            try:
                item = redis_client.lpop(REDIS_QUEUE_KEY)
                if item:
                    msg = json.loads(item)
                    factory = _build_coro_factory(msg["task_type"], msg["resource_id"])
                    if factory:
                        await task_queue_service._execute_with_retry(msg["task_id"], factory, worker_id=worker_id)
                        dispatched = True
            except Exception as exc:
                logger.warning("Redis poll error (%s); checking DB queue.", type(exc).__name__)

        if not dispatched:
            db = SessionLocal()
            try:
                queued = (
                    db.query(BackgroundTaskRecord)
                    .filter(BackgroundTaskRecord.status == "Queued")
                    .order_by(BackgroundTaskRecord.created_at.asc())
                    .first()
                )
                if queued:
                    factory = _build_coro_factory(queued.task_type, queued.resource_id)
                    if factory:
                        await task_queue_service._execute_with_retry(queued.id, factory, worker_id=worker_id)
                        dispatched = True
            finally:
                db.close()

        if once:
            break
        if not dispatched:
            await asyncio.sleep(settings.WORKER_POLL_INTERVAL_SECONDS)

    await task_queue_service.shutdown()
    logger.info("Worker %s shut down cleanly.", worker_id)


if __name__ == "__main__":
    asyncio.run(run_worker_loop())
