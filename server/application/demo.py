"""Demo seed: an invented household transcript, so a fresh install has something to draw.

Nothing here was ever said by anyone. The lines still go through Intake, the
same privacy gate as real speech.
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Callable

from server.application.ports import Clock

if TYPE_CHECKING:
    from server.application.intake import Intake

DEMO_TRANSCRIPT: tuple[str, ...] = (
    "The kettle has been whistling the same three notes since breakfast.",
    "Somebody moved the good scissors again and nobody will admit it.",
    "I think the houseplant is leaning toward the window on purpose.",
    "We are out of oat milk, and the cat looks suspiciously pleased.",
    "The washing machine finished an hour ago and is still humming to itself.",
    "There is one sock on the stairs and it has been there since Tuesday.",
    "Did you hear the fridge make that noise, like it was clearing its throat?",
    "The recipe says a pinch of salt, but it does not say whose pinch.",
    "I found the missing teaspoon inside the biscuit tin.",
    "The dog barked at the vacuum cleaner and the vacuum cleaner lost.",
    "It is raining sideways, so the umbrella is just for decoration today.",
    "Let's order noodles and pretend we cooked them.",
)

DEMO_LINE_SECONDS = 3.0


def _never() -> bool:
    return False


async def seed_demo_notes(intake: "Intake", device_id: str, *,
                          has_content: Callable[[], bool] = _never,
                          clock: Clock = time.time) -> list[int]:
    """Feed the canned transcript through intake unless notes or comics already exist.
    Returns the stored row ids (empty when skipped)."""
    if has_content():
        return []
    start = clock() - DEMO_LINE_SECONDS * len(DEMO_TRANSCRIPT)
    ids: list[int] = []
    for index, line in enumerate(DEMO_TRANSCRIPT):
        ids += await intake.ingest_text(line, start + index * DEMO_LINE_SECONDS, DEMO_LINE_SECONDS, device_id)
    return ids
