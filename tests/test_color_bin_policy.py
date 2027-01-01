"""COLOR_BIN: when the 192,000-byte Spectra 6 binary is dithered (it is the slowest step
of a comic and only the colour display needs it)."""
import os
import threading

import pytest
from PIL import Image

import server.render.comic_compositor as compositor_module
from server.config import settings
from server.render.comic_compositor import ComicCompositor

COLOR_BIN_BYTES = 192000


class NoArt:
    def generate(self, request):
        return None

    def release(self):
        pass


class CountingDither:
    def __init__(self, entered=None, proceed=None):
        self.calls = 0
        self.entered = entered
        self.proceed = proceed

    def __call__(self, page):
        self.calls += 1
        if self.entered:
            self.entered.set()
            self.proceed.wait(5)
        return page, bytes([self.calls]) * COLOR_BIN_BYTES


@pytest.fixture
def comics_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(compositor_module, "COMICS_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def dither(monkeypatch):
    counting = CountingDither()
    monkeypatch.setattr(compositor_module, "dither_spectra6", counting)
    return counting


@pytest.fixture
def compositor():
    return ComicCompositor(image_generator=NoArt())


SCRIPT = {"issue_number": 21, "title": "Bins", "layout_type": "splash",
          "panels": [{"scene_description": "a turnip"}]}


def stamp_bin(comics_dir, seconds_after_page):
    """Set the colour bin's age relative to its page. Explicit, because the two are written
    milliseconds apart and a filesystem with coarse timestamps can give them the same one."""
    out = comics_dir / "issue_0021_color.bin"
    page_ns = (comics_dir / "issue_0021_color.png").stat().st_mtime_ns
    os.utime(out, ns=(page_ns + seconds_after_page * 10**9,) * 2)
    return out


def test_eager_is_the_default_and_dithers_with_the_comic(comics_dir, dither, compositor):
    assert settings.COLOR_BIN == "eager"

    compositor.compose_comic(SCRIPT)

    assert dither.calls == 1
    assert (comics_dir / "issue_0021_color.bin").stat().st_size == COLOR_BIN_BYTES


def test_lazy_skips_the_dither_and_builds_the_bin_on_demand(comics_dir, dither, compositor):
    settings.COLOR_BIN = "lazy"

    compositor.compose_comic(SCRIPT)

    assert dither.calls == 0
    assert not (comics_dir / "issue_0021_color.bin").exists()
    path = compositor.write_color_bin(21)
    assert dither.calls == 1
    assert path == comics_dir / "issue_0021_color.bin"
    assert path.stat().st_size == COLOR_BIN_BYTES


def test_lazy_recompose_drops_the_bin_of_the_page_it_replaced(comics_dir, dither, compositor):
    """main serves an existing colour bin as it is, so a stale one must not survive."""
    settings.COLOR_BIN = "lazy"
    compositor.compose_comic(SCRIPT)
    compositor.write_color_bin(21)

    compositor.compose_comic({**SCRIPT, "title": "Changed"})

    assert not (comics_dir / "issue_0021_color.bin").exists()


def test_eager_recompose_dithers_again_whatever_the_old_bin_is_stamped(comics_dir, dither, compositor):
    """A clock that stepped back must not leave the old page's bin looking fresh."""
    compositor.compose_comic(SCRIPT)
    stamp_bin(comics_dir, 1000)

    compositor.compose_comic({**SCRIPT, "title": "Changed"})

    assert dither.calls == 2
    assert (comics_dir / "issue_0021_color.bin").read_bytes() == bytes([2]) * COLOR_BIN_BYTES


def test_a_bin_newer_than_its_page_is_not_dithered_again(comics_dir, dither, compositor):
    compositor.compose_comic(SCRIPT)
    stamp_bin(comics_dir, 10)

    compositor.write_color_bin(21)

    assert dither.calls == 1


@pytest.mark.parametrize("seconds_after_page", [-10, 0])  # the same timestamp proves nothing
def test_a_bin_not_newer_than_its_page_is_rebuilt(seconds_after_page, comics_dir, dither, compositor):
    compositor.compose_comic(SCRIPT)
    out = stamp_bin(comics_dir, seconds_after_page)

    compositor.write_color_bin(21)

    assert dither.calls == 2
    assert out.read_bytes() == bytes([2]) * COLOR_BIN_BYTES


def test_force_rebuilds_a_fresh_bin(comics_dir, dither, compositor):
    compositor.compose_comic(SCRIPT)
    stamp_bin(comics_dir, 10)

    compositor.write_color_bin(21, force=True)

    assert dither.calls == 2


def test_no_page_at_all_is_file_not_found(comics_dir, dither, compositor):
    with pytest.raises(FileNotFoundError):
        compositor.write_color_bin(404)


def test_two_concurrent_requests_for_one_issue_dither_once(comics_dir, monkeypatch, compositor):
    Image.new("RGB", (800, 480), (200, 30, 30)).save(comics_dir / "issue_0022_color.png")
    entered, proceed = threading.Event(), threading.Event()
    dither = CountingDither(entered, proceed)
    monkeypatch.setattr(compositor_module, "dither_spectra6", dither)
    results = []
    threads = [threading.Thread(target=lambda: results.append(compositor.write_color_bin(22)))
               for _ in range(2)]

    threads[0].start()
    assert entered.wait(5)      # the first is inside the dither...
    threads[1].start()          # ...when the second asks for the same issue
    threads[1].join(0.2)
    proceed.set()
    for thread in threads:
        thread.join(5)

    assert dither.calls == 1
    assert results == [comics_dir / "issue_0022_color.bin"] * 2
    assert not list(comics_dir.glob("*.tmp"))


def test_regen_script_rebuilds_every_issue_through_the_same_helper(comics_dir, dither, compositor, capsys):
    from server.render.regen_color_bins import regenerate_all_color_bins
    compositor.compose_comic(SCRIPT)                                          # fresh bin: still redone
    Image.new("1", (800, 480), 1).save(comics_dir / "issue_0005.png")         # predates colour pages

    regenerate_all_color_bins()

    assert dither.calls == 3
    assert (comics_dir / "issue_0005_color.bin").stat().st_size == COLOR_BIN_BYTES
    assert "regenerated 2" in capsys.readouterr().out
