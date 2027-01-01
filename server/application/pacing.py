"""Comic pacing policy (pure, no I/O beyond the injected state store).

When a device's next comic is due, and how many room notes it consumes. The
clamp/parse/select helpers mirror server.story.transcript_batch and
narrative_engine.lines_wanted exactly (pinned by tests) but take the default as
an argument instead of reading the settings object.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from server.application.ports import StateStore

LINES_WANTED_MIN = 1
LINES_WANTED_MAX = 30


def comic_due(since_last_s: float, have_lines: int, wanted_lines: int, *,
              min_minutes: float, max_minutes: float) -> bool:
    """Generate once the requested room notes are in, bounded by the min/max gap between comics."""
    if since_last_s >= max_minutes * 60:
        return True
    return since_last_s >= min_minutes * 60 and have_lines >= wanted_lines


def lines_wanted_key(device_id: str) -> str:
    """State key holding how many room notes this device's next issue consumes."""
    return f"lines_wanted:{device_id}"


def clamp_lines_wanted(value: int) -> int:
    return max(LINES_WANTED_MIN, min(LINES_WANTED_MAX, value))


def parse_lines_wanted(raw: str | None, default: int) -> int:
    """A persisted lines-wanted value, clamped; the default when missing or unreadable."""
    try:
        return clamp_lines_wanted(int(raw if raw is not None else default))
    except (TypeError, ValueError):
        return clamp_lines_wanted(default)


def select_batch(unprocessed: Sequence[dict[str, Any]], wanted: int) -> list[dict[str, Any]]:
    """Oldest-first notes for this issue; the rest stay queued for a later cycle."""
    return list(unprocessed[: clamp_lines_wanted(wanted)])


def next_lines_wanted(script: Mapping[str, Any], default: int) -> int:
    """The script's requested note count for the next issue, clamped to 1-30."""
    try:
        return clamp_lines_wanted(int(script.get("lines_wanted_next")))
    except (TypeError, ValueError):
        return default


class LinesWanted:
    """Per-device lines-wanted value in the state store: the key lives here once."""

    def __init__(self, state: StateStore, default: int):
        self._state = state
        self._default = default

    def get(self, device_id: str) -> int:
        raw = self._state.get_state(lines_wanted_key(device_id), str(self._default))
        return parse_lines_wanted(raw, self._default)

    def set(self, device_id: str, lines: int) -> None:
        self._state.set_state(lines_wanted_key(device_id), str(lines))
