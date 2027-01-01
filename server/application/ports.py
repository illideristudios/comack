"""Ports the application use cases depend on.

Narrow, structural Protocols: `server.storage.Database` already satisfies the
three stores and `SneakyDispatcher` the publisher, so nothing has to inherit
from these. Use cases import only this module, never FastAPI, the settings
object or a concrete store.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping, Protocol, Sequence

if TYPE_CHECKING:  # stage types are a sibling package: never imported at runtime
    from server.generation.ports import ImageGenerator, NoteMiner, SpeechToText, StoryWriter

Event = dict[str, Any]
EventSink = Callable[[Event], None]
Scrambler = Callable[[str], str]
Clock = Callable[[], float]


class NoteStore(Protocol):
    """Mined room notes: the only text derived from speech that is ever stored."""

    def get_unprocessed_transcripts(self, device_id: str | None = None) -> list[dict[str, Any]]: ...

    def save_transcript(self, timestamp: float, duration_seconds: float, scrambled_text: str,
                        device_id: str) -> int: ...

    def mark_transcripts_used(self, transcript_ids: list[int], comic_id: int) -> None: ...


class ComicStore(Protocol):
    def save_comic(self, issue_number: int, arc_id: int | None, title: str, layout_type: str,
                   panel_count: int, script_json: dict[str, Any], image_path: str, bin_path: str) -> int: ...


class StateStore(Protocol):
    def get_state(self, key: str, default: str | None = None) -> str | None: ...

    def set_state(self, key: str, value: str) -> None: ...


class ScriptSource(Protocol):
    """Writes the next issue's script for one device from its room notes."""

    async def generate_comic_script(self, items: Sequence[Mapping[str, Any]]) -> dict[str, Any]: ...


class PageRenderer(Protocol):
    """Blocking: draws the page and returns (png_path, bin_path)."""

    def compose_comic(self, script: dict[str, Any]) -> tuple[Path, Path]: ...


class ComicPublisher(Protocol):
    """One device's release slot for a finished comic."""

    def queue_comic(self, comic_dict: dict[str, Any]) -> None: ...

    def get_status(self) -> dict[str, Any]: ...


class Miner(Protocol):
    """What Intake needs from the miner stage (structurally a generation NoteMiner)."""

    async def mine(self, scrambled: str) -> list[str]: ...


ScriptSourceFor = Callable[[str], ScriptSource]
ComicPublisherFor = Callable[[str], ComicPublisher]
