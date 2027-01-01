"""In-memory fakes for the application ports and the generation stages.

Structural stand-ins (no inheritance, no server imports): use them to exercise
use cases without SQLite, FastAPI, an LLM or a GPU. Each records what it was
given so tests can assert on it.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any


class FakeNotes:
    """NoteStore: rows shaped like the transcripts table."""

    def __init__(self):
        self.rows: list[dict[str, Any]] = []
        self.mark_calls: list[tuple[list[int], int]] = []

    def save_transcript(self, timestamp, duration_seconds, scrambled_text, device_id) -> int:
        note_id = len(self.rows) + 1
        self.rows.append({
            "id": note_id, "timestamp": timestamp, "duration_seconds": duration_seconds,
            "scrambled_text": scrambled_text, "device_id": device_id, "used_in_comic_id": None,
        })
        return note_id

    def get_unprocessed_transcripts(self, device_id=None) -> list[dict[str, Any]]:
        waiting = [r for r in self.rows if r["used_in_comic_id"] is None
                   and (not device_id or r["device_id"] == device_id)]
        return [dict(r) for r in sorted(waiting, key=lambda r: r["timestamp"])]

    def mark_transcripts_used(self, transcript_ids, comic_id) -> None:
        self.mark_calls.append((list(transcript_ids), comic_id))
        for row in self.rows:
            if row["id"] in transcript_ids:
                row["used_in_comic_id"] = comic_id

    @property
    def used(self) -> dict[int, int]:
        """note id -> the comic that consumed it."""
        return {r["id"]: r["used_in_comic_id"] for r in self.rows if r["used_in_comic_id"] is not None}


class FakeComics:
    """ComicStore: keeps every saved comic's arguments plus its assigned id."""

    def __init__(self):
        self.comics: list[dict[str, Any]] = []

    def save_comic(self, issue_number, arc_id, title, layout_type, panel_count, script_json,
                   image_path, bin_path) -> int:
        comic_id = len(self.comics) + 1
        self.comics.append({
            "id": comic_id, "issue_number": issue_number, "arc_id": arc_id, "title": title,
            "layout_type": layout_type, "panel_count": panel_count, "script_json": script_json,
            "image_path": image_path, "bin_path": bin_path,
        })
        return comic_id


class FakeState:
    """StateStore: a dict of strings."""

    def __init__(self, values: dict[str, str] | None = None):
        self.values: dict[str, str] = dict(values or {})

    def get_state(self, key, default=None):
        return self.values.get(key, default)

    def set_state(self, key, value) -> None:
        self.values[key] = value


class FakePublisher:
    """ComicPublisher: one device's release slot."""

    def __init__(self, device_id: str = "default"):
        self.device_id = device_id
        self.queued: list[dict[str, Any]] = []

    @property
    def pending_comic(self) -> dict[str, Any] | None:
        return self.queued[-1] if self.queued else None

    def queue_comic(self, comic_dict) -> None:
        self.queued.append(comic_dict)

    def get_status(self) -> dict[str, Any]:
        pending = self.pending_comic
        return {
            "device_id": self.device_id,
            "has_stealth_comic": pending is not None,
            "pending_issue_number": pending["issue_number"] if pending else None,
        }


class FakeRenderer:
    """PageRenderer: returns fixed paths, or raises `error`. Records scripts and calling threads."""

    def __init__(self, png_path: Path = Path("comic.png"), bin_path: Path = Path("comic.bin"),
                 error: Exception | None = None):
        self.png_path, self.bin_path, self.error = png_path, bin_path, error
        self.scripts: list[dict[str, Any]] = []
        self.threads: list[int] = []

    def compose_comic(self, script):
        self.scripts.append(script)
        self.threads.append(threading.get_ident())
        if self.error:
            raise self.error
        return self.png_path, self.bin_path


class FakeScriptSource:
    """ScriptSource: hands back one script and records the note batches it was given."""

    def __init__(self, script: dict[str, Any]):
        self.script = script
        self.batches: list[list[dict[str, Any]]] = []

    async def generate_comic_script(self, items):
        self.batches.append(list(items))
        return self.script


class RecordingEvents:
    """EventSink: call it like broadcast_event; read `.events`."""

    def __init__(self):
        self.events: list[dict[str, Any]] = []

    def __call__(self, event) -> None:
        self.events.append(event)

    def named(self, name: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e.get("event") == name]


class FakeMiner:
    """NoteMiner: returns `rows`, or the scrambled text itself as one row. Records what it saw."""

    def __init__(self, rows: list[str] | None = None):
        self.rows = rows
        self.seen: list[str] = []

    async def mine(self, scrambled: str) -> list[str]:
        self.seen.append(scrambled)
        return [scrambled] if self.rows is None else list(self.rows)


class FakeSTT:
    """SpeechToText: always hears `text`."""

    def __init__(self, text: str = "the kettle is singing again"):
        self.text = text
        self.calls: list[tuple[int, int]] = []  # (pcm byte count, sample rate)

    def transcribe(self, pcm: bytes, sample_rate: int = 16000) -> str:
        self.calls.append((len(pcm), sample_rate))
        return self.text


class FakeStoryWriter:
    """StoryWriter: returns the given arc and script (None simulates a failed write)."""

    def __init__(self, arc: dict[str, Any] | None = None, script: dict[str, Any] | None = None):
        self.arc, self.script = arc, script
        self.past_arcs: list[Any] = []
        self.briefs: list[Any] = []

    async def invent_arc(self, past_arcs):
        self.past_arcs.append(past_arcs)
        return self.arc

    async def write_script(self, brief):
        self.briefs.append(brief)
        return self.script


class FakeImageGenerator:
    """ImageGenerator: a flat grey RGB image of the requested size (None when `fail`). Counts releases."""

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.requests: list[Any] = []
        self.released = 0

    def generate(self, request):
        self.requests.append(request)
        if self.fail:
            return None
        from PIL import Image

        return Image.new("RGB", tuple(request.size), (128, 128, 128))

    def release(self) -> None:
        self.released += 1
