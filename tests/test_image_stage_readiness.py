"""An image stage that cannot draw costs no script, a failing device backs off in the
scheduler, and a page whose art is all saved needs no image stage."""
import asyncio
import json
import tempfile
import time
from pathlib import Path

import pytest
from fakes import FakeImageGenerator
from PIL import Image

import server.render.comic_compositor as compositor_module
import server.storage as st
from server import llm
from server import main as main_module
from server.config import settings
from server.generation import runtime
from server.generation.builtin.image import create_openai
from server.generation.composition import Stages
from server.generation.ports import PanelRequest
from server.pipelines import PipelineRegistry
from server.render import flux_generator as flux_module
from server.render.comic_compositor import ComicCompositor

LONG_AGO = time.time() - 30 * 24 * 3600
SCRIPT = {"issue_number": 1, "title": "Saved", "layout_type": "two-columns",
          "panels": [{"scene_description": "a"}, {"scene_description": "b"}]}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(st, "DB_PATH", Path(tempfile.mkdtemp()) / "ready.db")
    st.init_db()
    monkeypatch.setattr(compositor_module, "COMICS_DIR", tmp_path)
    monkeypatch.setattr(compositor_module, "dither_spectra6", lambda page: (page, bytes(192000)))
    monkeypatch.setattr(main_module, "pipelines", PipelineRegistry())
    return tmp_path


@pytest.fixture
def scripts_bought(monkeypatch):
    calls = []

    async def complete_json(*args, **kwargs):
        calls.append(args)
        return None

    monkeypatch.setattr(llm, "complete_json", complete_json)
    return calls


@pytest.fixture
def clock(monkeypatch):
    """Moves the scheduler's clock without waiting."""
    now = [1000.0]
    monkeypatch.setattr(main_module, "_backoff_clock", lambda: now[0], raising=False)
    return now


def connect(*device_ids):
    for device_id in device_ids:
        main_module.pipelines.for_device(device_id).connected = True


def tick() -> bool:
    """One scheduler pass; whether it succeeded."""
    try:
        asyncio.run(main_module.scheduler_tick(LONG_AGO))
    except Exception:
        return False
    return True


@pytest.fixture
def cycles(monkeypatch):
    """Generation cycles by device; they fail while `cycles.broken`."""
    class Cycles(list):
        broken = True

    ran = Cycles()

    async def cycle(device_id):
        ran.append(device_id)
        if ran.broken:
            raise RuntimeError("no comic")
        return {}

    monkeypatch.setattr(main_module, "_generation_cycle", cycle)
    return ran


# --- before the script ---

@pytest.mark.parametrize("backend, reason", [("openai", "FLUX_API_URL"), ("gone-plugin", "gone-plugin")])
def test_no_script_is_written_for_an_image_stage_that_cannot_draw(backend, reason, scripts_bought):
    settings.IMAGE_BACKEND = backend
    with pytest.raises(Exception, match=reason):
        asyncio.run(main_module.run_comic_generation_cycle())
    assert scripts_bought == []


def test_openai_without_a_url_refuses_a_panel_without_retrying(monkeypatch):
    """A saved issue is redrawn without the check before a script, so drawing asks as well."""
    monkeypatch.setattr(flux_module, "RETRY_DELAYS_S", ())
    with pytest.raises(flux_module.PanelArtFailed, match="needs FLUX_API_URL"):
        create_openai(settings).generate(PanelRequest("a cat", (64, 64)))


def test_a_usable_image_stage_does_not_stop_the_script(scripts_bought):
    settings.IMAGE_BACKEND, settings.FLUX_API_URL = "openai", "http://image.test"
    with pytest.raises(RuntimeError, match="did not invent"):
        asyncio.run(main_module.run_comic_generation_cycle())
    assert len(scripts_bought) == 1


# --- the back-off ---

def test_a_failed_device_waits_longer_after_each_failure(cycles, clock):
    connect("studio")
    assert not tick()
    assert tick() and len(cycles) == 1  # skipped
    clock[0] += 60
    assert not tick() and len(cycles) == 2
    clock[0] += 60
    assert tick() and len(cycles) == 2  # the second wait is longer
    clock[0] += 60
    assert not tick() and len(cycles) == 3
    for _ in range(20):  # capped
        clock[0] += 3600
        tick()
    assert len(cycles) == 23


def test_a_backing_off_device_does_not_hold_up_another(cycles, clock):
    connect("studio", "kitchen")
    tick()
    tick()
    assert cycles == ["studio", "kitchen"]


def test_a_settings_or_stage_change_ends_the_back_off(cycles, clock):
    connect("studio")
    tick()
    settings.FLUX_API_URL = "http://image.test"
    tick()
    assert len(cycles) == 2
    runtime.reset()
    tick()
    assert len(cycles) == 3
    tick()
    assert len(cycles) == 3


@pytest.mark.parametrize("repair", [lambda: setattr(settings, "FLUX_API_URL", "http://image.test"), runtime.reset])
def test_a_repair_made_while_the_failing_cycle_ran_is_tried_at_once(repair, clock, monkeypatch):
    connect("studio")
    ran = []

    async def cycle(device_id):
        ran.append(device_id)
        if len(ran) == 1:
            repair()
        raise RuntimeError("no comic")

    monkeypatch.setattr(main_module, "_generation_cycle", cycle)
    tick()
    tick()
    assert len(ran) == 2
    tick()
    assert len(ran) == 2


def test_manual_generation_ignores_the_back_off_and_its_success_ends_it(cycles, clock):
    connect("studio")
    tick()
    with pytest.raises(RuntimeError):
        asyncio.run(main_module.run_comic_generation_cycle("studio"))
    assert len(cycles) == 2
    cycles.broken = False
    asyncio.run(main_module.run_comic_generation_cycle("studio"))
    assert tick() and len(cycles) == 4


# --- saved panel art ---

def test_saved_panels_are_recomposed_without_an_image_stage(isolated, monkeypatch):
    settings.IMAGE_BACKEND = "gone-plugin"
    arc_id = st.db.create_arc("A", "g", "p", 10, st.DEFAULT_DEVICE_ID)
    st.db.save_comic(1, arc_id, "Saved", "two-columns", 2, SCRIPT, "a", "b")
    for n in (1, 2):
        Image.new("RGB", (8, 8), (9, 9, 9)).save(isolated / f"issue_0001_panel{n}.png")

    async def regenerate():
        reply = await main_module.regenerate_issue(1, True)
        async with asyncio.timeout(20):
            while any(t.get_name() == "regenerate:1" for t in asyncio.all_tasks()):
                await asyncio.sleep(0.01)
        return reply

    assert asyncio.run(regenerate())["reuse_panels"] is True
    assert (isolated / "issue_0001.bin").stat().st_size == 48000


def test_one_missing_panel_still_uses_and_releases_the_image_stage():
    generator = FakeImageGenerator()
    runtime.configure(Stages(stt=None, miner=None, story=None, image=generator, names={}))
    ComicCompositor().compose_comic(SCRIPT, panel_arts=[Image.new("RGB", (8, 8)), None])
    assert (len(generator.requests), generator.released) == (1, 1)


# --- /api/arcs ---

def test_arcs_list_the_panel_art_each_comic_has(client, tmp_path, monkeypatch):
    monkeypatch.setattr(main_module, "COMICS_DIR", tmp_path)
    arc_id = st.db.create_arc("A", "g", "p", 10, st.DEFAULT_DEVICE_ID)
    st.db.save_comic(1, arc_id, "Saved", "two-columns", 2, SCRIPT, "a", "b")
    (tmp_path / "issue_0001_panel2.png").write_bytes(b"png")
    (arc,) = client.get("/api/arcs").json()
    (comic,) = arc["comics"]
    assert comic["panel_art"] == [2] and comic["series_issue"] == 1, json.dumps(comic)
