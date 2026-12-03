"""Stream answer deltas from one submitted workflow to its HTTP caller."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any, Final

import anyio
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from log import get_logger
from utils.streaming_sse import format_stream_data

logger = get_logger(__name__)

_STATUS_INTERVAL: Final = 1.0
_KEEPALIVE_INTERVAL: Final = 15.0
STREAM_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    200: {
        "description": "Workflow events when streaming is true.",
        "content": {"text/event-stream": {"schema": {"type": "string"}}},
    }
}


class WorkflowTextChannel:
    """Bounded per-submission channel. A disconnected reader releases pending writers."""

    def __init__(self) -> None:
        """Create the channel before the runner can produce its first delta."""
        self.sender, self.receiver = anyio.create_memory_object_stream[dict[str, Any]](
            64
        )

    async def on_text(self, output_key: str, attempt: int, delta: str) -> None:
        """Deliver answer text for one step attempt while the client is connected."""
        try:
            await self.sender.send(
                {"output_key": output_key, "attempt": attempt, "delta": delta}
            )
        except (anyio.BrokenResourceError, anyio.ClosedResourceError):
            # Disconnecting only ends observation. The submitted run still completes.
            pass

    def close(self) -> None:
        """Release both ends, including a producer blocked on a full channel."""
        self.receiver.close()
        self.sender.close()


class WorkflowStreamingResponse(StreamingResponse):
    """SSE response for an accepted workflow, including its stored terminal result."""

    def __init__(
        self,
        workflow_id: str,
        executor: Any,
        channel: WorkflowTextChannel,
        headers: dict[str, str],
    ) -> None:
        """Bind the response to the exact runner and workflow started for this request."""
        self.channel = channel
        super().__init__(
            self._events(workflow_id, executor),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", **headers},
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Detach the reader even if sending headers or a body chunk fails."""
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.channel.close()

    async def _events(self, workflow_id: str, executor: Any) -> AsyncIterator[str]:
        """Emit deltas immediately and close on terminal status or an approval pause."""

        def event(name: str, **data: Any) -> str:
            """Encode one JSON event using the service's SSE envelope."""
            return format_stream_data(
                {"event": name, "data": {"workflow_id": workflow_id, **data}}
            )

        yield event("workflow.started", status="running")
        loop = asyncio.get_running_loop()
        next_check = loop.time() + _STATUS_INTERVAL
        last_sent = loop.time()
        while True:
            if loop.time() >= next_check:
                try:
                    state = await executor.get_status(workflow_id)
                except Exception:  # pylint: disable=broad-exception-caught
                    logger.warning(
                        "Could not read status for streamed workflow %s", workflow_id
                    )
                    yield event(
                        "stream.error", message="Could not read workflow status"
                    )
                    return
                if state.is_terminal or state.status == "paused":
                    # The last delta can arrive during the status lookup.
                    while True:
                        try:
                            delta = self.channel.receiver.receive_nowait()
                        except anyio.WouldBlock:
                            break
                        yield event("response.delta", **delta)
                    yield event(
                        "workflow." + state.status,
                        status=state.status,
                        steps=state.steps,
                    )
                    return
                next_check = loop.time() + _STATUS_INTERVAL
            try:
                async with asyncio.timeout_at(next_check):
                    delta = await self.channel.receiver.receive()
            except TimeoutError:
                if loop.time() - last_sent >= _KEEPALIVE_INTERVAL:
                    yield ": keep-alive\n\n"
                    last_sent = loop.time()
            else:
                yield event("response.delta", **delta)
                last_sent = loop.time()
