"""The compositor draws its panels through an injected ImageGenerator (the port in
server.generation.ports); without one it uses the runtime's configured image stage."""
import os
import subprocess
import sys

import pytest
from PIL import Image

import server.render.comic_compositor as compositor_module
from server.generation import runtime
from server.generation.composition import Stages
from server.generation.ports import PanelRequest
from server.render.comic_compositor import ComicCompositor
from server.render.flux_generator import PanelArtFailed

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class FakeImageGenerator:
    def __init__(self, art=None, fail_on=None):
        self.art = art
        self.fail_on = fail_on
        self.requests = []
        self.releases = 0

    def generate(self, request):
        self.requests.append(request)
        if len(self.requests) == self.fail_on:
            raise PanelArtFailed("gave up")
        return self.art

    def release(self):
        self.releases += 1


def script(anchors=("top", "bottom-left")):
    return {"issue_number": 12, "title": "Injected", "layout_type": "two-columns", "art_style": "woodcut",
            "panels": [{"scene_description": f"scene {n}", "text_anchor": anchor}
                       for n, anchor in enumerate(anchors, 1)]}


@pytest.fixture(autouse=True)
def comics_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(compositor_module, "COMICS_DIR", tmp_path)
    monkeypatch.setattr(compositor_module, "dither_spectra6", lambda page: (page, bytes(192000)))
    return tmp_path


def test_each_panel_is_one_request_and_the_generator_is_released_once(comics_dir):
    generator = FakeImageGenerator(art=Image.new("RGB", (64, 48), (200, 30, 30)))

    ComicCompositor(image_generator=generator).compose_comic(script())

    assert [type(r) for r in generator.requests] == [PanelRequest, PanelRequest]
    assert [(r.scene_description, r.art_style, r.text_anchor) for r in generator.requests] == [
        ("scene 1", "woodcut", "top"), ("scene 2", "woodcut", "bottom-left")]
    for request in generator.requests:  # the panel's own box, in pixels
        width, height = request.size
        assert 300 < width < 400 and 400 < height < 480
    assert generator.releases == 1
    assert (comics_dir / "issue_0012_panel1.png").exists()
    assert (comics_dir / "issue_0012_panel2.png").exists()


def test_the_generator_is_released_when_a_panel_gives_up(comics_dir):
    generator = FakeImageGenerator(art=Image.new("RGB", (64, 48)), fail_on=2)

    with pytest.raises(PanelArtFailed):
        ComicCompositor(image_generator=generator).compose_comic(script())

    assert generator.releases == 1
    assert not (comics_dir / "issue_0012.bin").exists()  # nothing half-made is published


def test_a_generator_that_cannot_draw_gets_procedural_art(comics_dir):
    generator = FakeImageGenerator(art=None)

    png_path, bin_path = ComicCompositor(image_generator=generator).compose_comic(script())

    assert len(generator.requests) == 2
    assert not (comics_dir / "issue_0012_panel1.png").exists()  # no original to keep
    with Image.open(comics_dir / "issue_0012_color.png") as page:
        colours = {colour for _, colour in page.getcolors(1 << 16)}
    assert (0, 0, 0) in colours and (180, 180, 180) in colours  # silhouettes and ground lines


def test_supplied_panel_arts_are_pasted_without_generating(comics_dir):
    generator = FakeImageGenerator(art=Image.new("RGB", (64, 48)))
    arts = [Image.new("RGB", (64, 48), (10, 200, 10))] * 2

    ComicCompositor(image_generator=generator).compose_comic(script(), panel_arts=arts)

    assert generator.requests == []
    assert generator.releases == 0  # never used, so nothing to free
    with Image.open(comics_dir / "issue_0012_color.png") as page:
        assert (10, 200, 10) in {colour for _, colour in page.getcolors(1 << 16)}


def test_the_default_compositor_uses_the_runtime_image_stage():
    generator = FakeImageGenerator(art=Image.new("RGB", (64, 48)))
    runtime.configure(Stages(stt=None, miner=None, story=None, image=generator, names={}))

    ComicCompositor().compose_comic(script())

    assert len(generator.requests) == 2
    assert generator.releases == 1


def run_python(code, tmp_path, **env):
    """A fresh interpreter on a throwaway data directory: what got imported is only
    observable in a process that has not already imported everything."""
    base = {k: v for k, v in os.environ.items() if k not in ("IMAGE_BACKEND", "COLOR_BIN")}
    base.update(COMACK_DATA_DIR=str(tmp_path), COMACK_ENV_FILE=str(tmp_path / ".env"), **env)
    return subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, env=base,
                          capture_output=True, text=True, timeout=120)


def test_importing_the_compositor_does_not_import_the_flux_generator(tmp_path):
    done = run_python(
        "import sys; import server.render.comic_compositor\n"
        "assert 'server.render.flux_generator' not in sys.modules", tmp_path)
    assert done.returncode == 0, done.stderr


def test_a_stub_page_composes_without_torch_or_the_flux_module(tmp_path):
    code = (
        "import sys\n"
        "from server.render.comic_compositor import comic_compositor\n"
        "script = {'issue_number': 3, 'title': 'Stub', 'layout_type': 'two-columns',\n"
        "          'panels': [{'scene_description': 'a'}, {'scene_description': 'b'}]}\n"
        "comic_compositor.compose_comic(script)\n"
        "loaded = [m for m in ('torch', 'diffusers', 'server.render.flux_generator') if m in sys.modules]\n"
        "assert not loaded, loaded\n")
    done = run_python(code, tmp_path, IMAGE_BACKEND="stub", COLOR_BIN="lazy")
    assert done.returncode == 0, done.stderr
    comics = tmp_path / "comics"
    assert (comics / "issue_0003.bin").stat().st_size == 48000
    for name in ("issue_0003_panel1.png", "issue_0003_panel2.png", "issue_0003_color.png"):
        assert (comics / name).exists(), name
