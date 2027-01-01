"""Built-in image generators.

`auto`, `openai` and `diffusers` are thin adapters over server.render.flux_generator,
looked up at call time (so patching `fg.flux_generator` keeps working) and imported
inside methods (so selecting `stub` never imports torch, httpx or the settings).
"""
from __future__ import annotations

import hashlib
import logging
import random
from typing import TYPE_CHECKING, Any

from server.generation.ports import PanelRequest

if TYPE_CHECKING:
    from PIL.Image import Image

logger = logging.getLogger("comack.image")


def _flux():
    from server.render import flux_generator
    return flux_generator


class AutoImageGenerator:
    """Today's behaviour: the remote image API when FLUX_API_URL is set, else the local
    diffusers pipeline, else None (procedural art)."""

    def generate(self, request: PanelRequest) -> Image | None:
        return _flux().flux_generator.generate_panel_art(
            request.scene_description, request.size,
            art_style=request.art_style, text_anchor=request.text_anchor)

    def release(self) -> None:
        _flux().release_pipeline()


class OpenAIImageGenerator:
    """Only the OpenAI-compatible image API at FLUX_API_URL; the local stack is never touched."""

    def check_ready(self) -> None:
        """Raises when no panel could be drawn whatever is asked (the optional hook the
        compositor calls before a script is paid for)."""
        fg = _flux()
        if not fg.settings.FLUX_API_URL:  # not transient: retrying for minutes cannot help
            raise fg.PanelArtFailed("IMAGE_BACKEND=openai needs FLUX_API_URL, which is not set")

    def generate(self, request: PanelRequest) -> Image | None:
        self.check_ready()
        fg = _flux()
        prompt = fg.panel_art_prompt(request.scene_description, request.art_style,
                                     text_anchor=request.text_anchor)
        for attempt, delay in enumerate((*fg.RETRY_DELAYS_S, None), 1):
            try:
                return fg.flux_generator._generate_via_api(prompt, request.size)
            except Exception as e:
                why = fg.llm.redacted(str(e), fg.settings.FLUX_API_KEY)
                if delay is None:
                    raise fg.PanelArtFailed(
                        f"remote generation failed after {attempt} attempts: {why}") from e
                logger.warning(f"Remote panel attempt {attempt} failed ({why}); retrying in {delay}s.")
                fg.time.sleep(delay)

    def release(self) -> None:
        """Nothing is loaded locally."""


class DiffusersImageGenerator:
    """Only the local diffusers pipeline; None (procedural art) when the stack is not installed."""

    def generate(self, request: PanelRequest) -> Image | None:
        return _flux().flux_generator._generate_local_loop(
            request.scene_description, request.size, request.art_style, request.text_anchor)

    def release(self) -> None:
        _flux().release_pipeline()


# Ink, paper and the four e-paper accents: stub art previews well on the panel.
_INK = (24, 24, 28)
_PAPER = (244, 240, 228)
_ACCENTS = ((196, 48, 40), (232, 188, 40), (44, 88, 168), (56, 132, 76))


class StubImageGenerator:
    """Deterministic placeholder art drawn with PIL alone: a halftone sky over a horizon with
    a few silhouettes, seeded by a hash of the request. No model, GPU or network."""

    def generate(self, request: PanelRequest) -> Image:
        from PIL import Image, ImageDraw
        width, height = (max(1, int(side)) for side in request.size)
        rng = random.Random(_seed(request))
        sky, ground = rng.sample(_ACCENTS, 2)
        horizon = int(height * rng.uniform(0.55, 0.72))
        art = Image.new("RGB", (width, height), _PAPER)
        draw = ImageDraw.Draw(art)
        _halftone(draw, width, horizon, sky, rng)
        draw.rectangle([0, horizon, width, height], fill=ground)
        draw.line([0, horizon, width, horizon], fill=_INK, width=max(1, height // 120))
        for _ in range(rng.randint(2, 4)):
            _silhouette(draw, width, height, horizon, rng)
        return art

    def release(self) -> None:
        """Nothing to free."""


def _seed(request: PanelRequest) -> int:
    key = repr((request.scene_description, tuple(request.size), request.art_style, request.text_anchor))
    return int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:8], "big")


def _halftone(draw, width: int, horizon: int, color, rng: random.Random) -> None:
    """Dots that grow toward the horizon: a printed-comic sky."""
    step = max(6, width // 40)
    phase = rng.randrange(step)
    for row, y in enumerate(range(step // 2, horizon, step)):
        radius = step * 0.45 * (y / max(horizon, 1))
        offset = phase + (step // 2 if row % 2 else 0)
        for x in range(offset - step, width + step, step):
            draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=color)


def _silhouette(draw, width: int, height: int, horizon: int, rng: random.Random) -> None:
    """A standing figure (body and head) with its feet below the horizon."""
    body_h = int(height * rng.uniform(0.18, 0.36))
    body_w = max(2, int(body_h * rng.uniform(0.28, 0.45)))
    x = rng.randint(0, max(0, width - body_w))
    feet = min(height, horizon + int((height - horizon) * rng.uniform(0.2, 0.9)))
    top = feet - body_h
    draw.rectangle([x, top, x + body_w, feet], fill=_INK)
    head = body_w * 0.45
    cx = x + body_w / 2
    draw.ellipse([cx - head, top - 2 * head, cx + head, top], fill=_INK)


def create_auto(settings: Any, **options: Any) -> AutoImageGenerator:
    return AutoImageGenerator()


def create_openai(settings: Any, **options: Any) -> OpenAIImageGenerator:
    return OpenAIImageGenerator()


def create_diffusers(settings: Any, **options: Any) -> DiffusersImageGenerator:
    return DiffusersImageGenerator()


def create_stub(settings: Any, **options: Any) -> StubImageGenerator:
    return StubImageGenerator()
