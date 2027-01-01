"""
800x480 Comic Page Compositor and E-Paper Dithering Engine.
Assembles comic pages from common layouts (LAYOUTS), renders speech balloons, narrator boxes,
and sound effects, then applies Floyd-Steinberg error-diffusion dithering.
Outputs both PNG preview and 48,000-byte 1-bit packed binary for the reTerminal E1001.
"""
import math
import os
import threading
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from PIL import Image, ImageChops, ImageDraw, ImageFilter
from server.config import settings, COMICS_DIR
from server.generation import runtime
from server.generation.ports import ImageGenerator, PanelRequest
from server.layouts import LAYOUTS, resolve_layout
from server.render.dither_spectra6 import dither_spectra6
from server.render.lettering import draw_lettering, get_font
from server.render.panel_prompt import normalize_text_anchor

WIDTH = settings.DISPLAY_WIDTH   # 800
HEIGHT = settings.DISPLAY_HEIGHT # 480
_TILE_MARGIN = 2


def fit_cover(image: Image.Image, size: Tuple[int, int]) -> Image.Image:
    """Scale `image` to cover `size` without stretching, then center-crop.

    FLUX returns its own aspect ratio; the panel box is a different shape.
    Stretching made characters look squished — cover keeps proportions and
    fills the panel (edges may clip; empty letterbox bars would look worse).
    """
    tw, th = size
    if tw <= 0 or th <= 0:
        return image
    sw, sh = image.size
    if sw <= 0 or sh <= 0:
        return Image.new("RGB", (tw, th), (255, 255, 255))
    scale = max(tw / sw, th / sh)
    nw = max(1, round(sw * scale))
    nh = max(1, round(sh * scale))
    scaled = image.resize((nw, nh), Image.Resampling.LANCZOS)
    left = max(0, (nw - tw) // 2)
    top = max(0, (nh - th) // 2)
    return scaled.crop((left, top, left + tw, top + th))


def dither_to_1bit_monochrome(image: Image.Image) -> Tuple[Image.Image, bytes]:
    """
    Apply high-contrast Floyd-Steinberg error diffusion dithering.
    Returns: (monochrome_pil_image, packed_48000_bytes)
    """
    from PIL import ImageOps, ImageEnhance
    gray = image.convert("L")
    # Enhance contrast and stretch dynamic range for punchy e-ink blacks and whites
    gray = ImageOps.autocontrast(gray, cutoff=1)
    gray = ImageEnhance.Contrast(gray).enhance(1.2)
    dithered = gray.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
    
    # Mode "1" tobytes() is already the EPD format: 1 bit/pixel, MSB first, 100 bytes/row, 1 = White
    return dithered, dithered.tobytes()


_color_bin_locks: Dict[Path, threading.Lock] = {}
_color_bin_locks_guard = threading.Lock()


def _color_bin_lock(out: Path) -> threading.Lock:
    """One lock per colour bin: two requests for an issue must not both dither it."""
    with _color_bin_locks_guard:
        return _color_bin_locks.setdefault(out, threading.Lock())


def _issue_stem(issue_number: int) -> Path:
    return COMICS_DIR / f"issue_{issue_number:04d}"


def color_bin_source(issue_number: int) -> Optional[Path]:
    """The page a colour bin is dithered from: the saved full-color page, else the 1-bit
    page for issues that predate it, else None."""
    stem = _issue_stem(issue_number)
    return next((p for p in (Path(f"{stem}_color.png"), Path(f"{stem}.png")) if p.exists()), None)


def _is_newer(out: Path, source: Path) -> bool:
    return out.exists() and out.stat().st_mtime_ns > source.stat().st_mtime_ns


def _write_atomically(out: Path, data: bytes) -> None:
    """Readers see the old file or the new one, never a partial write."""
    partial = out.with_name(out.name + ".tmp")
    partial.write_bytes(data)
    os.replace(partial, out)


def build_color_bin(issue_number: int, *, force: bool = False) -> Path:
    """Write the 192,000-byte Spectra 6 image (4 bits per pixel) for the E1002 and return its
    path. A bin already newer than its page is kept unless `force`; concurrent calls for one
    issue dither once."""
    out = Path(f"{_issue_stem(issue_number)}_color.bin")
    with _color_bin_lock(out):
        source = color_bin_source(issue_number)
        if source is None:
            raise FileNotFoundError(f"Issue #{issue_number} has no page to dither")
        if not force and _is_newer(out, source):
            return out
        with Image.open(source) as page:
            _, packed = dither_spectra6(page)
        assert len(packed) == WIDTH * HEIGHT // 2, f"Color bin must be 192000, got {len(packed)}"
        _write_atomically(out, packed)
        return out


def discard_color_bin(issue_number: int) -> None:
    """Drop an issue's colour bin (its page changed); the next request rebuilds it."""
    out = Path(f"{_issue_stem(issue_number)}_color.bin")
    with _color_bin_lock(out):
        out.unlink(missing_ok=True)


def _tile_box(pts: List[Tuple[float, float]]) -> Tuple[int, int, int, int]:
    """The page rectangle a panel is drawn in: the quad's bounding box plus a little room,
    kept on the page. The margin of empty mask makes filtering the tile give exactly what
    filtering the whole page would (a filter repeats the edge pixel outward)."""
    xs, ys = [x for x, _ in pts], [y for _, y in pts]
    return (max(0, math.floor(min(xs)) - _TILE_MARGIN), max(0, math.floor(min(ys)) - _TILE_MARGIN),
            min(WIDTH, math.ceil(max(xs)) + 1 + _TILE_MARGIN), min(HEIGHT, math.ceil(max(ys)) + 1 + _TILE_MARGIN))


class ComicCompositor:
    def __init__(self, image_generator: Optional[ImageGenerator] = None):
        """`image_generator` draws the panels; None means the configured image stage
        (server.generation.runtime), looked up for each comic."""
        self._image_generator = image_generator
        self.banner_height = 28
        self.margin = 8
        self.gutter = 8

    def compose_comic(self, script: Dict[str, Any],
                      panel_arts: Optional[List[Optional[Image.Image]]] = None) -> Tuple[Path, Path]:
        """
        Compose an 800x480 comic strip based on script JSON.
        Returns: (png_path, bin_path)

        When `panel_arts` is provided (same length as panels), those images are
        pasted with aspect preserved instead of calling the image generator — used to rebuild
        a page after a compositor fix without re-billing the image model.
        """
        issue_number = script.get("issue_number", 1)
        panels = script.get("panels", [])
        layout_type = resolve_layout(script.get("layout_type", ""), len(panels))

        # Base canvas in RGB
        canvas = Image.new("RGB", (WIDTH, HEIGHT), (255, 255, 255))

        # 1. Render Top Header Banner
        self._draw_header(canvas, script)

        # 2. Panel area, grown by half a gutter since each panel shrinks by that much
        h = self.gutter // 2
        left, top = self.margin - h, self.banner_height + self.margin - h
        area_w, area_h = WIDTH - self.margin + h - left, HEIGHT - self.margin + h - top

        # 3. Each panel is a polygon mask: white under it (an inset's gutter), art inside it shrunk
        #    by half a gutter, then a black ring for the frame
        # A page whose panels are all reused needs no image stage, so a broken one is no obstacle
        arts = panel_arts or []
        all_reused = all(i < len(arts) and arts[i] is not None for i in range(len(LAYOUTS[layout_type][1])))
        generator = None if all_reused else self._generator()
        art_style = script.get("art_style") or ""
        try:
            originals = self._draw_panels(
                canvas, layout_type, panels, left, top, area_w, area_h, h,
                art_style=art_style, panel_arts=panel_arts, generator=generator)
        finally:  # also when a panel gives up (PanelArtFailed): a local pipeline holds ~17 GB of RAM
            if generator is not None:
                generator.release()

        # 4. Keep the originals: each panel's art as the model made it, and the full-color page
        #    before halftoning (so a better halftoner or display can redo the page later)
        stem = COMICS_DIR / f"issue_{issue_number:04d}"
        for i, art in enumerate(originals, 1):
            if art is not None:
                art.save(f"{stem}_panel{i}.png")
        canvas.save(f"{stem}_color.png")

        # 5. Dither and Export
        dithered_img, bin_bytes = dither_to_1bit_monochrome(canvas)

        # Ensure 48,000 bytes exactly
        assert len(bin_bytes) == (WIDTH * HEIGHT // 8), f"Bin size must be 48000, got {len(bin_bytes)}"

        # Only the numbered issue: /api/comics/current.* serves whichever issue is displayed
        png_path = COMICS_DIR / f"issue_{issue_number:04d}.png"
        bin_path = COMICS_DIR / f"issue_{issue_number:04d}.bin"
        dithered_img.save(png_path)
        bin_path.write_bytes(bin_bytes)
        self._refresh_color_bin(issue_number)
        return png_path, bin_path

    def check_ready(self) -> None:
        """Blocking. Raises when the image stage cannot draw at all: it cannot be built, or its
        own optional `check_ready()` says so. Asked before a script is written for the page."""
        check = getattr(self._generator(), "check_ready", None)
        if callable(check):
            check()

    def _generator(self) -> ImageGenerator:
        if self._image_generator is not None:
            return self._image_generator
        return runtime.stages().image

    def _refresh_color_bin(self, issue_number: int) -> None:
        """The issue's page was just (re)written. COLOR_BIN='eager' dithers its colour bin now;
        'lazy' leaves that to the first request and only drops the bin of the old page."""
        if getattr(settings, "COLOR_BIN", "eager") == "lazy":
            discard_color_bin(issue_number)
        else:
            self.write_color_bin(issue_number, force=True)

    def write_color_bin(self, issue_number: int, force: bool = False) -> Path:
        """The 192,000-byte Spectra 6 image (4 bits per pixel) for the E1002, dithered from the saved
        full-color page, else from the 1-bit page for issues that predate it. Does nothing when
        the bin is already newer than that page, unless `force`."""
        return build_color_bin(issue_number, force=force)

    def _draw_header(self, img: Image.Image, script: Dict[str, Any]):
        """The black banner: series title, issue number within the series, issue title."""
        issue_number = script.get("issue_number", 1)
        series_issue = script.get("series_issue", issue_number)  # printed; issue_number names the files
        title = script.get("title", f"Issue #{series_issue}")
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, WIDTH, self.banner_height], fill="black")
        arc_title = script.get("arc_title") or "COMACK"
        header_text = f"{arc_title.upper()}  •  ISSUE #{series_issue:03d}  •  {title.upper()}"
        size = 14
        header_font = get_font(size, bold=True)
        while size > 8 and draw.textlength(header_text, font=header_font) > WIDTH - 2 * self.margin:
            size -= 1  # shrink long titles to fit the banner
            header_font = get_font(size, bold=True)
        draw.text((self.margin, 6), header_text, fill="white", font=header_font)

    def redraw_header(self, script: Dict[str, Any]):
        """Repaint an issue's banner on its saved pages (no new art). The banner is pure black and
        white, so painting it straight onto the 1-bit page is exact."""
        stem = COMICS_DIR / f"issue_{script['issue_number']:04d}"
        for path in (Path(f"{stem}.png"), Path(f"{stem}_color.png")):
            if path.exists():
                with Image.open(path) as page:
                    page.load()
                self._draw_header(page, script)
                page.save(path)
                if page.mode == "1":
                    Path(f"{stem}.bin").write_bytes(page.tobytes())
        if Path(f"{stem}_color.png").exists():
            self._refresh_color_bin(script["issue_number"])

    @staticmethod
    def load_saved_panel_arts(issue_number: int, panel_count: int) -> Optional[List[Image.Image]]:
        """All `issue_XXXX_panelN.png` originals, or None if any panel is missing."""
        arts: List[Image.Image] = []
        for i in range(1, panel_count + 1):
            path = COMICS_DIR / f"issue_{issue_number:04d}_panel{i}.png"
            if not path.exists():
                return None
            with Image.open(path) as im:
                arts.append(im.convert("RGB").copy())
        return arts

    def _draw_panels(self, canvas, layout_type, panels, left, top, area_w, area_h, h,
                     *, art_style: str, panel_arts: Optional[List[Optional[Image.Image]]],
                     generator: Optional[ImageGenerator]) -> List[Optional[Image.Image]]:
        """Draws every panel; returns each panel's original model art (None for procedural art)."""
        originals = []
        for i, quad in enumerate(LAYOUTS[layout_type][1]):
            panel_data = panels[i] if i < len(panels) else {}
            pts = [(left + fx * area_w, top + fy * area_h) for fx, fy in quad]
            reuse = panel_arts[i] if panel_arts and i < len(panel_arts) else None
            originals.append(self._draw_panel(
                canvas, pts, h, panel_data, i, art_style=art_style, reuse_art=reuse, generator=generator))
        return originals

    def _draw_panel(self, canvas: Image.Image, pts: List[Tuple[float, float]], h: int,
                    panel_data: Dict[str, Any], index: int, art_style: str,
                    reuse_art: Optional[Image.Image],
                    generator: Optional[ImageGenerator]) -> Optional[Image.Image]:
        """One panel, worked on a tile the size of its bounding box rather than the whole page:
        white under the quad, the art and lettering clipped to the quad shrunk by half a gutter,
        then the black frame. Returns the model's original art."""
        tile = _tile_box(pts)
        ox, oy = tile[:2]
        size = (tile[2] - ox, tile[3] - oy)
        outer = Image.new("L", size, 0)
        ImageDraw.Draw(outer).polygon([(x - ox, y - oy) for x, y in pts], fill=255)
        canvas.paste((255, 255, 255), tile, mask=outer)
        inner = outer.filter(ImageFilter.MinFilter(self.gutter + 1))
        # Text goes in the largest upright box inside the quad, so slanted edges don't clip it
        (tlx, tly), (trx, try_), (brx, bry), (blx, bly) = pts
        text_box = (round(max(tlx, blx) + h) - ox, round(max(tly, try_) + h) - oy,
                    round(min(trx, brx) - h) - ox, round(min(bly, bry) - h) - oy)
        layer = Image.new("RGB", size, (255, 255, 255))
        original = self._render_panel(
            layer, ImageDraw.Draw(layer), inner.getbbox(), text_box, panel_data, index,
            art_style=art_style, reuse_art=reuse_art, generator=generator)
        canvas.paste(layer, tile, mask=inner)
        frame = ImageChops.subtract(inner, inner.filter(ImageFilter.MinFilter(7)))
        canvas.paste((0, 0, 0), tile, mask=frame)
        return original

    def _render_panel(self, canvas: Image.Image, draw: ImageDraw.ImageDraw,
                      box: Tuple[int, int, int, int], text_box: Tuple[int, int, int, int],
                      panel_data: Dict[str, Any], index: int, *, art_style: str,
                      reuse_art: Optional[Image.Image],
                      generator: Optional[ImageGenerator]) -> Optional[Image.Image]:
        """Render illustration (filling box), then narrator box, speech balloons, and SFX (inside text_box).
        The caller clips to the panel shape and draws the frame. Returns the model's original art."""
        x0, y0, x1, y1 = box
        p_width = x1 - x0
        p_height = y1 - y0
        anchor = normalize_text_anchor(panel_data.get("text_anchor"))

        # 1. Panel illustration: reuse a saved original, else the image generator (None from
        #    it means it cannot draw at all: procedural art)
        art = reuse_art
        if art is None:
            art = generator.generate(PanelRequest(
                panel_data.get("scene_description", ""), (p_width, p_height),
                art_style=art_style, text_anchor=anchor))

        if art:
            canvas.paste(fit_cover(art, (p_width, p_height)), (x0, y0))
        else:
            self._render_comic_art(draw, box, panel_data, index)

        # Lettering stays in the upright box that fits inside the panel shape
        x0, y0, x1, y1 = text_box
        tag_font = get_font(10, bold=True)
        draw.text((x1 - 18, y1 - 16), f"P{index + 1}", fill=(0, 0, 0), font=tag_font)

        draw_lettering(draw, text_box, panel_data, anchor)
        return art

    def _render_comic_art(self, draw: ImageDraw.ImageDraw, box: Tuple[int, int, int, int],
                          panel_data: Dict[str, Any], index: int):
        """
        Procedural comic line-art artist:
        Draws dynamic comic silhouettes, horizon, halftone textures, speed lines,
        and expressive character profiles suited for monochrome e-ink.
        """
        x0, y0, x1, y1 = box
        pw = x1 - x0
        ph = y1 - y0
        
        # Draw comic background speed lines or horizon
        horizon_y = y0 + int(ph * 0.65)
        draw.line([(x0, horizon_y), (x1, horizon_y)], fill=(0, 0, 0), width=2)
        
        # Halftone ground pattern
        for gy in range(horizon_y + 8, y1 - 4, 8):
            draw.line([(x0, gy), (x1, gy)], fill=(180, 180, 180), width=1)
            
        # Draw expressive comic character silhouette based on panel index
        if index % 2 == 0:
            # Silhouette 1: Dramatic trenchcoat / suited figure looking right
            cx = x0 + int(pw * 0.3)
            cy = horizon_y
            # Body / Torso
            draw.polygon([(cx - 20, cy), (cx + 25, cy), (cx + 15, cy - 70), (cx - 15, cy - 70)], fill=(0, 0, 0))
            # Head with fedora / hairstyle
            draw.ellipse([cx - 14, cy - 95, cx + 14, cy - 67], fill=(0, 0, 0))
            draw.line([(cx - 25, cy - 88), (cx + 25, cy - 88)], fill=(0, 0, 0), width=4) # Hat brim
            # Comic dramatic motion line
            draw.line([(cx + 20, cy - 50), (cx + 45, cy - 40)], fill=(0, 0, 0), width=2)
        else:
            # Silhouette 2: Inquisitive scientist / alien / robot holding an object
            cx = x0 + int(pw * 0.65)
            cy = horizon_y
            # Angular robot/cyborg body
            draw.rectangle([cx - 22, cy - 75, cx + 22, cy], fill=(0, 0, 0))
            # Screen / eye visor
            draw.ellipse([cx - 16, cy - 100, cx + 16, cy - 68], fill=(0, 0, 0))
            draw.rectangle([cx - 8, cy - 88, cx + 8, cy - 82], fill=(255, 255, 255)) # Visor
            # Held strange object (the 'trombone / spatula')
            draw.polygon([(cx - 35, cy - 40), (cx - 20, cy - 55), (cx - 15, cy - 45)], fill=(0, 0, 0))
            # Radiating energy lines around object
            draw.line([(cx - 42, cy - 42), (cx - 48, cy - 45)], fill=(0, 0, 0), width=2)
            draw.line([(cx - 30, cy - 62), (cx - 33, cy - 68)], fill=(0, 0, 0), width=2)


comic_compositor = ComicCompositor()
