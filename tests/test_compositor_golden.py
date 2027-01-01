"""Pixel-exact pins of the composed page, captured from the compositor before its panels
were drawn at their bounding boxes and before it took its image generator by injection.

The hashes cover the 1-bit .bin the E1001 shows and the full-colour page it was dithered
from. Lettering uses Pillow's built-in bitmap font so the pins hold on any machine (the
real lookup prefers whatever system TTF exists).
"""
import hashlib

import pytest
from PIL import Image, ImageFont

import server.render.comic_compositor as compositor_module
import server.render.lettering as lettering
from server.layouts import LAYOUTS
from server.render import flux_generator as fg
from server.render.comic_compositor import comic_compositor

# (layout, model art?) -> (sha256 of issue.bin, sha256 of the colour page's RGB bytes), on arm64
GOLDEN = {
    ("diagonal-split", True): (
        "6af0c9047cf889c5911469cd93be8aabcc605bdbca819a4d19d1d73cce323e48",
        "e2465cb3cf3b6db04ba8378c3bfa0c1cd14c08c1671840612b346f528b28a547"),
    ("slanted-tiers", False): (
        "e394d3c15b435331104e2e98dadefb918313ad03f33cfa01e1a3105960d66be3",
        "f32f6d5b16ca681f9eb64edf46fda7fd8fc6c63825570ceb811c7ed0614ee26d"),
    ("splash-inset", True): (
        "78cd2c436183449d9d5c5b2b2593ada888b6234ef41743a089615bd7b4964aa4",
        "00779b6f2c6867ca068611ff52eaf491b6553add2b9509999c818d8b63a9cfa0"),
    ("two-columns", True): (
        "d8c8f8f68a168f49c15c54ff88d453a91e5226d149f938238bdeff62e2fdc17b",
        "cfa6d47d71eadb4832e5e018b9e47b0bd78de9ab4e65eb32d3e4a691fcad314b"),
}

# Pillow's contrast step rounds differently on x86-64 (see test_dither_spectra6.py), which moves
# a few dots of the 1-bit page where there is model art. The colour page is the same everywhere.
X86_64_BIN = {
    "diagonal-split": "179fe3c97398b36730f21bb529554a6feb1ae1a2daba4a0c81ec52f5f96dff4b",
    "splash-inset": "156df2793ad93523e1088976fb282e2b38ac82bf53d064901f64ad1ac8fdbc76",
    "two-columns": "a4059d9bf95e5d7c9b478f09a6d31bb74126175a8e87f78b46c7898cc0601de5",
}


def fake_panel_art(scene_description, target_size, art_style="", text_anchor="top"):
    """A fixed colour ramp at a resolution that is not the panel's (so fit_cover works)."""
    art = Image.new("RGB", (160, 96))
    art.putdata([((x * 3) % 256, (y * 5) % 256, (x + y + len(scene_description)) % 256)
                 for y in range(96) for x in range(160)])
    return art


def script(layout):
    panels = [{
        "panel_number": n,
        "scene_description": f"Scene {n}: a turnip hums.",
        "narration": "Meanwhile in Sector 4B..." if n == 1 else None,
        "speech_balloons": [{"character": "Agent Banjo", "text": "Is that what I think it is?"}],
        "sound_effect": "HUMMM" if n % 2 else None,
        "text_anchor": "bottom-left" if n == 2 else "top",
    } for n in range(1, len(LAYOUTS[layout][1]) + 1)]
    return {"issue_number": 7, "series_issue": 3, "arc_title": "Turnip Noir", "title": "Golden",
            "layout_type": layout, "art_style": "woodcut", "panels": panels}


class Latin1BitmapFont:
    """Pillow's bitmap font only knows Latin-1; the banner's bullet becomes '?'."""

    def __init__(self):
        self._font = ImageFont.load_default_imagefont()

    @staticmethod
    def _latin1(text):
        return text.encode("latin-1", "replace").decode("latin-1")

    def getmask(self, text, *args, **kwargs):
        return self._font.getmask(self._latin1(text), *args, **kwargs)

    def getbbox(self, text, *args, **kwargs):
        return self._font.getbbox(self._latin1(text), *args, **kwargs)

    def getlength(self, text, *args, **kwargs):
        return self._font.getlength(self._latin1(text), *args, **kwargs)


@pytest.fixture
def pinned_rendering(tmp_path, monkeypatch):
    bitmap_font = Latin1BitmapFont()
    for module in (compositor_module, lettering):
        monkeypatch.setattr(module, "get_font", lambda size, bold=False: bitmap_font)
    monkeypatch.setattr(compositor_module, "COMICS_DIR", tmp_path)
    monkeypatch.setattr(compositor_module, "dither_spectra6", lambda page: (page, bytes(192000)))
    return tmp_path


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("layout,model_art", sorted(GOLDEN))
def test_composed_page_is_pixel_identical(layout, model_art, pinned_rendering, monkeypatch):
    monkeypatch.setattr(fg.flux_generator, "generate_panel_art",
                        fake_panel_art if model_art else lambda *a, **k: None)
    monkeypatch.setattr(fg, "release_pipeline", lambda: None)

    _, bin_path = comic_compositor.compose_comic(script(layout))

    with Image.open(pinned_rendering / "issue_0007_color.png") as page:
        colour = page.convert("RGB").tobytes()
    expected_bin, expected_colour = GOLDEN[(layout, model_art)]
    assert sha(colour) == expected_colour
    assert sha(bin_path.read_bytes()) in {expected_bin, X86_64_BIN.get(layout, expected_bin)}
