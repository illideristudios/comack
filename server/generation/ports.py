"""The four replaceable generation stages, as structural Protocols.

A plugin is any object with these methods; it does not need to import this module.
Scrambling is not a stage: it is the privacy gate and always runs in the core.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping, Protocol, Sequence, runtime_checkable

if TYPE_CHECKING:
    from PIL.Image import Image


@dataclass(frozen=True)
class PanelRequest:
    """One panel to draw. `size` is (width, height) in pixels; the image may come back at the
    model's own resolution with about that aspect ratio (the compositor fits it)."""
    scene_description: str
    size: tuple[int, int]
    art_style: str = ""
    text_anchor: str = "top"


@dataclass(frozen=True)
class ScriptBrief:
    """Everything a writer gets for one issue: the arc row, this issue's number within the
    arc, the arc's earlier comics (oldest first) and the room notes chosen for this issue."""
    arc: Mapping[str, Any]
    series_issue: int
    arc_comics: Sequence[Mapping[str, Any]]
    mined_elements: Sequence[str]


@runtime_checkable
class SpeechToText(Protocol):
    def transcribe(self, pcm: bytes, sample_rate: int = 16000) -> str:
        """Blocking (callers run it in a worker thread). `pcm` is 16-bit mono.
        Returns '' when nothing was heard or the decode failed; never raises for those."""
        ...


@runtime_checkable
class NoteMiner(Protocol):
    async def mine(self, scrambled: str) -> list[str]:
        """Turn text into the rows that get stored. The text is already scrambled: a miner
        never sees the raw transcript. A row a miner cannot finish is dropped, not returned
        in a less-transformed state; [] means nothing to store."""
        ...


@runtime_checkable
class StoryWriter(Protocol):
    """Writes; has no storage access. The engine owns arcs, lengths and issue numbers."""

    async def invent_arc(self, past_arcs: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
        """A new series bible (title, genre, premise, tone, art_style, optional cast) unlike
        the past arcs (oldest first), or None when the writer produced nothing (the next
        cycle retries)."""
        ...

    async def write_script(self, brief: ScriptBrief) -> Mapping[str, Any] | None:
        """The next issue's script (title, layout_type, panels, lines_wanted_next), or None
        when the writer produced nothing."""
        ...


@runtime_checkable
class ImageGenerator(Protocol):
    def generate(self, request: PanelRequest) -> Image | None:
        """Blocking. An RGB image, or None when this generator cannot draw at all (the caller
        draws procedural art). Raises PanelArtFailed (server.render.flux_generator) when
        every attempt failed and the comic should not be published."""
        ...

    def release(self) -> None:
        """Free whatever generate loaded (called after each comic). Safe to call repeatedly."""
        ...
