"""
Sneaky Comic Mode Dispatcher.
Enforces strict room silence (45-60s) before authorizing the reTerminal E1001
to silently refresh its e-Paper screen.
"""
import time
import asyncio
import logging
from typing import Optional, Dict, Any, Awaitable, Callable, List
from server.config import settings
from server.storage import DEFAULT_DEVICE_ID, db
from server.audio.vad import AudioVAD

logger = logging.getLogger("comack.sneaky")


MIN_WAKE_SECONDS = 0.25   # floor between checks, so a nearly-met gate never spins
SPEECH_WAKE_SECONDS = 1.0  # while the room talks the gate cannot be timed: look again soon
MAX_WAKE_SECONDS = 15.0   # SNEAKY_SILENCE_SECONDS is hot-adjustable: a lowered gate is seen this soon


class SneakyDispatcher:
    def __init__(self, vad: AudioVAD, device_id: str = DEFAULT_DEVICE_ID,
                 on_dispatch: Optional[Callable[[Dict[str, Any]], None]] = None,
                 sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep):
        self.vad = vad
        self.device_id = device_id  # the only slot this dispatcher may fill or release
        self.on_dispatch = on_dispatch
        self._sleep = sleep
        self.pending_comic: Optional[Dict[str, Any]] = None
        self._running = False
        self._task: Optional[asyncio.Task] = None

    def start(self):
        """Arm the background silence-monitoring loop. A no-op when already
        running, or when no event loop is live (sync callers drive the loop
        themselves); the next queued comic re-arms it."""
        if self._running:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._running = True
        self._task = asyncio.create_task(self._monitor_loop())

    def stop(self):
        self._running = False
        if self._task and self._task is not _current_task():
            self._task.cancel()  # the monitor itself just falls out of its loop

    def queue_comic(self, comic_dict: Dict[str, Any]):
        """Place a newly generated comic into THIS device's stealth queue."""
        self.pending_comic = comic_dict
        self.start()  # the monitor only runs while something waits to release
        logger.info(
            f"Comic #{comic_dict['issue_number']} placed in STEALTH HOLD for device '{self.device_id}'. "
            f"Waiting for {settings.SNEAKY_SILENCE_SECONDS:.0f}s of continuous silence."
        )

    def force_dispatch(self) -> Optional[Dict[str, Any]]:
        """Bypass the silence requirement and release immediately (for testing)."""
        comic = self.pending_comic or db.get_stealth_hold_comic(self.device_id)
        if comic:
            self._execute_dispatch(comic, forced=True)
            return comic
        return None

    def get_status(self) -> Dict[str, Any]:
        """Return current status of sneaky mode and room audio."""
        silence_sec = self.vad.current_silence_seconds
        required_sec = settings.SNEAKY_SILENCE_SECONDS
        pct = min(100.0, (silence_sec / required_sec) * 100.0) if required_sec > 0 else 100.0
        
        return {
            "device_id": self.device_id,
            "has_stealth_comic": self.pending_comic is not None,
            "pending_issue_number": self.pending_comic["issue_number"] if self.pending_comic else None,
            "pending_series_issue": self.pending_comic.get("series_issue") if self.pending_comic else None,
            "is_speaking": self.vad.is_speaking,
            "current_silence_seconds": round(silence_sec, 1),
            "required_silence_seconds": required_sec,
            "silence_progress_pct": round(pct, 1),
            "ready_to_reveal": (self.pending_comic is not None and silence_sec >= required_sec and not self.vad.is_speaking)
        }

    async def _monitor_loop(self):
        """Watch the room while a comic waits; ends as soon as nothing is pending.
        Held comics from before a restart re-enter through queue_comic
        (DevicePipeline), so an idle slot needs no task and no database."""
        while self._running and self.pending_comic:
            try:
                await self._sleep(self._next_wake_seconds())
                self._release_if_quiet()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in sneaky monitor loop: {e}")
        if self._task is _current_task():
            self._running = False

    def _next_wake_seconds(self) -> float:
        """The silence still owed, rather than a fixed poll."""
        owed = max(MIN_WAKE_SECONDS, settings.SNEAKY_SILENCE_SECONDS - self.vad.current_silence_seconds)
        return min(owed, SPEECH_WAKE_SECONDS if self.vad.is_speaking else MAX_WAKE_SECONDS)

    def _release_if_quiet(self):
        comic = self.pending_comic
        required = settings.SNEAKY_SILENCE_SECONDS
        if not comic or (self.vad.is_speaking and required > 0):
            return  # voice detected: the screen must not update (unless the gate is off)
        silence_duration = self.vad.current_silence_seconds
        if silence_duration >= required:
            logger.info(
                f"STRICT SILENCE DETECTED for device '{self.device_id}' "
                f"({silence_duration:.1f}s >= {required:.0f}s). "
                f"Executing sneaky release of Comic #{comic['issue_number']}!"
            )
            self._execute_dispatch(comic, forced=False)

    def _execute_dispatch(self, comic: Dict[str, Any], forced: bool = False):
        """Mark comic displayed in DB and notify connected devices."""
        silence_sec = self.vad.current_silence_seconds
        db.mark_comic_displayed(comic["id"], silence_seconds=silence_sec)
        self.pending_comic = None
        self.stop()  # nothing pending: the next queued comic re-arms the monitor

        payload = {
            "event": "SNEAKY_COMIC_REFRESH",
            "device_id": self.device_id,
            "issue_number": comic["issue_number"],
            "series_issue": comic.get("series_issue"),
            "panel_count": comic.get("panel_count"),
            "title": comic["title"],
            "silence_seconds": round(silence_sec, 1),
            "forced": forced,
            "bin_url": "/api/comics/current.bin",
            "png_url": "/api/comics/current.png",
            "timestamp": time.time()
        }
        
        if self.on_dispatch:
            self.on_dispatch(payload)


def _current_task() -> Optional[asyncio.Task]:
    try:
        return asyncio.current_task()
    except RuntimeError:
        return None
