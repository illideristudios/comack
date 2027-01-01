"""Generate one comic for one device: notes -> script -> page -> store -> queue.

Locking is the caller's job: the house-wide generation lock stays where the
GPU and the issue-number sequence are owned.
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any

from server.application.pacing import LinesWanted, next_lines_wanted, select_batch
from server.application.ports import (
    Clock,
    ComicPublisherFor,
    ComicStore,
    EventSink,
    NoteStore,
    PageRenderer,
    ScriptSourceFor,
    StateStore,
)

logger = logging.getLogger("comack.application.comic_pipeline")

STEALTH_HOLD = "STEALTH_HOLD"


class ComicPipeline:
    def __init__(self, notes: NoteStore, comics: ComicStore, state: StateStore,
                 script_for: ScriptSourceFor, renderer: PageRenderer,
                 publisher_for: ComicPublisherFor, events: EventSink,
                 default_lines_wanted: int, clock: Clock = time.time):
        self._notes = notes
        self._comics = comics
        self._script_for = script_for
        self._renderer = renderer
        self._publisher_for = publisher_for
        self._events = events
        self._default_lines_wanted = default_lines_wanted
        self._lines_wanted = LinesWanted(state, default_lines_wanted)
        self._clock = clock

    async def generate(self, device_id: str) -> dict[str, Any]:
        """One comic for `device_id`, queued in that device's release slot."""
        logger.info(f"Executing comic generation cycle for device '{device_id}'...")
        await self._check_renderer()
        batch = self._take_batch(device_id)
        script = await self._script_for(device_id).generate_comic_script(batch)
        # Off the event loop: rendering waits for VRAM and runs for minutes; audio must keep flowing.
        png_path, bin_path = await asyncio.to_thread(self._renderer.compose_comic, script)
        comic_id = self._save(script, png_path, bin_path)
        self._lines_wanted.set(device_id, next_lines_wanted(script, self._default_lines_wanted))
        self._mark_used(batch, comic_id)
        record = self._record(comic_id, device_id, script)
        self._publish(device_id, record)
        return record

    async def _check_renderer(self) -> None:
        """Fail before the script is paid for when the page could not be drawn anyway. Optional
        for a renderer; in a worker thread, since it may have to build the image stage."""
        check = getattr(self._renderer, "check_ready", None)
        if callable(check):
            await asyncio.to_thread(check)

    def _take_batch(self, device_id: str) -> list[dict[str, Any]]:
        """Honor the previous issue's lines_wanted_next, oldest notes first."""
        unprocessed = self._notes.get_unprocessed_transcripts(device_id)
        wanted = self._lines_wanted.get(device_id)
        batch = select_batch(unprocessed, wanted)
        logger.info(
            f"Gathered {len(batch)} dialogue snippets for this cycle "
            f"(wanted {wanted}; {len(unprocessed) - len(batch)} left queued)."
        )
        return batch

    def _save(self, script: dict[str, Any], png_path: Path, bin_path: Path) -> int:
        return self._comics.save_comic(
            issue_number=script["issue_number"],
            arc_id=script["arc_id"],
            title=script["title"],
            layout_type=script["layout_type"],
            panel_count=script["panel_count"],
            script_json=script,
            image_path=str(png_path),
            bin_path=str(bin_path),
        )

    def _mark_used(self, batch: list[dict[str, Any]], comic_id: int) -> None:
        """Only the notes this issue consumed."""
        if batch:
            self._notes.mark_transcripts_used([note["id"] for note in batch], comic_id)

    def _record(self, comic_id: int, device_id: str, script: dict[str, Any]) -> dict[str, Any]:
        issue = script["issue_number"]
        return {
            "id": comic_id,
            "issue_number": issue,
            "series_issue": script["series_issue"],
            "device_id": device_id,
            "title": script["title"],
            "layout_type": script["layout_type"],
            "panel_count": script["panel_count"],
            "created_at": self._clock(),
            "status": STEALTH_HOLD,
            "script": script,
            "png_url": f"/api/comics/{issue}/png",
            "bin_url": f"/api/comics/{issue}/bin",
        }

    def _publish(self, device_id: str, record: dict[str, Any]) -> None:
        self._publisher_for(device_id).queue_comic(record)
        self._events({
            "event": "NEW_COMIC_QUEUED",
            "comic": record,
            "status": self._publisher_for(device_id).get_status(),
        })
