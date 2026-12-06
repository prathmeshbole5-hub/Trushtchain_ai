import asyncio
import json
from datetime import datetime, timezone
from typing import Any, AsyncGenerator


class StreamingService:
    """
    Manages per-audit SSE event queues and short-term event history
    so live investigation clients receive real-time events without missing early stages.
    """

    def __init__(self) -> None:
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}
        self._history: dict[str, list[dict[str, Any]]] = {}

    def reset_audit_stream(self, audit_id: str) -> None:
        self._history[audit_id] = []

    async def emit(self, audit_id: str, event_type: str, data: dict[str, Any]) -> None:
        history = self._history.setdefault(audit_id, [])
        seq = len(history) + 1
        event = {
            "id": str(seq),
            "sequence_number": seq,
            "event": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "audit_id": audit_id,
            "data": data,
        }
        history.append(event)

        for queue in list(self._subscribers.get(audit_id, [])):
            await queue.put(event)

    async def subscribe(
        self, audit_id: str, last_event_id: int = 0
    ) -> AsyncGenerator[str, None]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers.setdefault(audit_id, []).append(queue)

        try:
            # Replay buffered events after last_event_id so reconnects never duplicate or miss events
            for past_event in list(self._history.get(audit_id, [])):
                if int(past_event.get("sequence_number", 0)) <= last_event_id:
                    continue
                yield self._format_sse(past_event)
                if past_event["event"] in (
                    "audit_completed",
                    "audit_failed",
                    "investigation_completed",
                    "investigation_failed",
                    "investigation_cancelled",
                ):
                    return

            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=20.0)
                    if int(event.get("sequence_number", 0)) <= last_event_id:
                        continue
                    yield self._format_sse(event)
                    if event["event"] in (
                        "audit_completed",
                        "audit_failed",
                        "investigation_completed",
                        "investigation_failed",
                        "investigation_cancelled",
                    ):
                        return
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            subs = self._subscribers.get(audit_id, [])
            if queue in subs:
                subs.remove(queue)

    @staticmethod
    def _format_sse(event: dict[str, Any]) -> str:
        payload = json.dumps(event, default=str)
        return f"id: {event.get('id', '0')}\nevent: {event['event']}\ndata: {payload}\n\n"


streaming_service = StreamingService()
