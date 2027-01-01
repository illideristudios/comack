"""
Event fan-out to the /ws/events subscribers (web UI, simulator, firmware).

An event is serialised once. Every subscriber owns a bounded queue and one
writer task, so events reach a socket in publish order, a slow socket delays
nobody else (it loses its own oldest events instead), and a socket whose send
raises is dropped on the spot.
"""
import asyncio
import json
import logging
from typing import Any, Dict, Optional, Protocol, Set

from server.tasks import spawn

logger = logging.getLogger("comack.events")

QUEUE_SIZE = 64


class Subscriber(Protocol):
    async def send_text(self, text: str) -> None: ...


class _Channel:
    """One subscriber's outbox and the task draining it."""

    def __init__(self, queue_size: int):
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=queue_size)
        self.writer: Optional[asyncio.Task] = None

    def offer(self, text: str) -> None:
        if self.queue.full():
            self.queue.get_nowait()  # drop-oldest: a stalled client wants the newest state
        self.queue.put_nowait(text)

    def close(self) -> None:
        if self.writer is None or self.writer.done():
            return
        try:
            self.writer.cancel()
        except RuntimeError:
            pass  # its event loop is already closed; the task died with it


class EventHub:
    """`subscribers` is the membership: a socket added to or discarded from the
    set directly is honoured on the next publish."""

    def __init__(self, queue_size: int = QUEUE_SIZE):
        self.subscribers: Set[Subscriber] = set()
        self._queue_size = queue_size
        self._channels: Dict[Subscriber, _Channel] = {}

    def subscribe(self, ws: Subscriber) -> None:
        self.subscribers.add(ws)

    def unsubscribe(self, ws: Subscriber) -> None:
        self.subscribers.discard(ws)
        channel = self._channels.pop(ws, None)
        if channel is not None:
            channel.close()

    def publish(self, event: Dict[str, Any]) -> None:
        """Queue `event` for every subscriber. Never blocks and never raises on
        a bad socket; without a running event loop there is nobody to write to."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        text = json.dumps(event)
        for ws in [ws for ws in self._channels if ws not in self.subscribers]:
            self.unsubscribe(ws)
        for ws in list(self.subscribers):
            self._channel_for(ws).offer(text)

    def _channel_for(self, ws: Subscriber) -> _Channel:
        channel = self._channels.get(ws)
        if channel is None or channel.writer.done():  # new, or its loop has since ended
            channel = self._channels[ws] = _Channel(self._queue_size)
            channel.writer = spawn(self._write(ws, channel), name="event-writer")
        return channel

    async def _write(self, ws: Subscriber, channel: _Channel) -> None:
        try:
            while True:
                await ws.send_text(await channel.queue.get())
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.info("Dropping event subscriber after a failed send: %s", error)
            if self._channels.get(ws) is channel:
                self.unsubscribe(ws)
