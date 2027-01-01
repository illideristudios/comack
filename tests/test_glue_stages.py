"""One broken generation stage must not take the others, the status API or the boot down;
the fabrication flag follows a hot stage change; and listing plugins is a cached scan."""
import asyncio
import logging
import tempfile
import threading
import time
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest
import server.storage as st
from fakes import FakeSTT
from fastapi.testclient import TestClient

from server import config_api
from server import main as main_module
from server.audio.transcriber import Transcriber
from server.config import settings
from server.generation import registry, runtime
from server.generation.builtin.image import StubImageGenerator
from server.generation.builtin.stt import DemoSTT
from server.generation.errors import PluginNotFound
from server.pipelines import PipelineRegistry

SECOND = b"\x01\x00" * 16000


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(st, "DB_PATH", Path(tempfile.mkdtemp()) / "glue.db")
    st.init_db()
    monkeypatch.setattr(main_module, "pipelines", PipelineRegistry())
    monkeypatch.setattr(main_module, "_stt_probe", None)
    env_file = tmp_path / ".env"
    monkeypatch.setattr(config_api, "ENV_FILE", env_file)
    runtime.reset()
    return env_file


@pytest.fixture
def quiet_boot(monkeypatch):
    """A lifespan that draws no first comic and reads no corpus."""
    async def no_first_comic(device_id=st.DEFAULT_DEVICE_ID):
        return None

    monkeypatch.setattr(main_module, "_trigger_cycle_and_dispatch", no_first_comic)
    monkeypatch.setattr(main_module, "pools", lambda: None)


def wait_until(condition, what: str, deadline_s: float = 10.0) -> None:
    deadline = time.monotonic() + deadline_s
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(f"{what} did not happen within {deadline_s:.0f}s")
        time.sleep(0.01)


def failing_image_factory(monkeypatch, error: Exception) -> None:
    """As if the selected image plugin's own factory raised."""
    real = registry.create

    def create(stage, name, settings, **options):
        if stage == "image":
            raise error
        return real(stage, name, settings, **options)

    monkeypatch.setattr(registry, "create", create)


# --- (1) a stage that cannot be built breaks only itself ---

def test_a_mistyped_selector_breaks_only_its_own_stage():
    settings.IMAGE_BACKEND = "fluxx"
    settings.STT_BACKEND = "demo"

    stages = runtime.stages()

    assert isinstance(stages.stt, DemoSTT)
    assert stages.miner is not None and stages.story is not None
    assert stages.names["image"] == "fluxx"
    with pytest.raises(PluginNotFound) as raised:
        stages.image
    assert "'fluxx'" in str(raised.value)


def test_speech_intake_survives_a_mistyped_image_selector():
    settings.IMAGE_BACKEND = "fluxx"
    settings.STT_BACKEND = "demo"
    assert Transcriber().transcribe(SECOND) != ""


def test_a_stage_that_failed_to_build_is_tried_again_when_it_is_used(monkeypatch):
    attempts = []
    real = registry.create

    def flaky(stage, name, settings, **options):
        if stage == "image":
            attempts.append(name)
            if len(attempts) == 1:
                raise RuntimeError("model server is still starting")
        return real(stage, name, settings, **options)

    monkeypatch.setattr(registry, "create", flaky)
    settings.IMAGE_BACKEND = "stub"

    stages = runtime.stages()

    assert runtime.problems() == {"image": "IMAGE_BACKEND=stub: RuntimeError: model server is still starting"}
    assert isinstance(stages.image, StubImageGenerator)
    assert stages.image is stages.image and len(attempts) == 2
    assert runtime.problems() == {}


def test_status_and_plugins_name_a_mistyped_selector_instead_of_failing(client):
    settings.IMAGE_BACKEND = "stubb"

    status, plugins = client.get("/api/status"), client.get("/api/plugins")

    assert (status.status_code, plugins.status_code) == (200, 200)
    for body in (status.json(), plugins.json()):
        (stage, problem), = body["stage_errors"].items()
        assert stage == "image"
        assert "IMAGE_BACKEND=stubb" in problem and "Did you mean 'stub'?" in problem
    assert status.json()["stages"]["image"] == "stubb"
    assert plugins.json()["stages"]["image"]["resolved"] == "stubb"


def test_status_and_plugins_report_a_plugin_whose_factory_raises(client, monkeypatch):
    failing_image_factory(monkeypatch, RuntimeError("no licence file"))

    status, plugins = client.get("/api/status"), client.get("/api/plugins")

    assert (status.status_code, plugins.status_code) == (200, 200)
    assert status.json()["stage_errors"] == {"image": "IMAGE_BACKEND=auto: RuntimeError: no licence file"}
    assert plugins.json()["stage_errors"] == status.json()["stage_errors"]


def test_status_with_a_broken_stt_stage_is_not_fabricating(client):
    settings.STT_BACKEND = "wisper"
    body = client.get("/api/status").json()
    assert body["stages"]["stt_fabricating"] is False
    assert "STT_BACKEND=wisper" in body["stage_errors"]["stt"]


def test_healthy_stages_report_no_errors(client):
    assert client.get("/api/status").json()["stage_errors"] == {}
    assert client.get("/api/plugins").json()["stage_errors"] == {}


def test_boot_with_a_mistyped_selector_logs_it_keeps_serving_and_config_repairs_it(quiet_boot, caplog):
    settings.IMAGE_BACKEND = "stubb"
    settings.STT_BACKEND = "none"
    with caplog.at_level(logging.INFO, logger="comack.main"):
        with TestClient(main_module.app) as client:
            assert "image" in client.get("/api/status").json()["stage_errors"]
            repaired = client.patch("/api/config", json={"IMAGE_BACKEND": "stub"})
            after = client.get("/api/status").json()

    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "IMAGE_BACKEND=stubb" in errors[0] and "Did you mean 'stub'?" in errors[0]
    assert repaired.status_code == 200
    assert after["stage_errors"] == {} and after["stages"]["image"] == "stub"


# --- (2) the fabrication flag: probed off the loop, and again after a hot change ---

class WouldFabricate(FakeSTT):
    fabricating = False  # nothing transcribed yet: only the probe knows

    def will_fabricate(self):
        return True


def test_fabrication_flag_is_probed_again_after_a_hot_stage_change(quiet_boot, monkeypatch):
    built = []

    def create(stage, name, settings, **options):
        if stage != "stt":
            return object()
        built.append(WouldFabricate())
        return built[-1]

    monkeypatch.setattr(registry, "create", create)

    def fabricating(client) -> bool:
        return client.get("/api/status").json()["stages"]["stt_fabricating"]

    with TestClient(main_module.app) as client:
        wait_until(lambda: fabricating(client), "the startup probe")
        assert client.patch("/api/config", json={"STORY_BACKEND": "canned"}).status_code == 200
        wait_until(lambda: len(built) == 2 and fabricating(client), "the probe of the rebuilt stage")


def test_a_slow_startup_probe_blocks_neither_startup_nor_the_event_loop(quiet_boot, monkeypatch):
    probing, release = threading.Event(), threading.Event()
    probe_threads = []

    class LoadsAModel(FakeSTT):
        def will_fabricate(self):
            probe_threads.append(threading.current_thread())
            probing.set()
            release.wait(10)
            return False

    monkeypatch.setattr(registry, "create", lambda stage, name, settings, **options:
                        LoadsAModel() if stage == "stt" else object())
    started = time.monotonic()
    with TestClient(main_module.app) as client:
        try:
            assert probing.wait(5)
            loop_threads = []
            main_module.app.add_api_route("/__loop_thread", _record_thread(loop_threads))
            assert client.get("/__loop_thread").status_code == 200
            assert client.get("/api/status").status_code == 200  # served while the probe is still out
            assert time.monotonic() - started < 5
        finally:
            release.set()
            main_module.app.router.routes.pop()
    assert probe_threads and probe_threads[0] not in loop_threads


def test_a_slow_probe_of_a_replaced_stage_does_not_overwrite_the_newer_answer():
    release_old = threading.Event()

    class Replaced(FakeSTT):
        def will_fabricate(self):
            release_old.wait(5)
            return False

    old, new = Replaced(), WouldFabricate()

    async def change_stages_while_the_old_probe_is_out():
        slow = asyncio.create_task(main_module._check_stt(old))
        await asyncio.sleep(0)  # the old probe is now in its worker thread
        await main_module._check_stt(new)
        release_old.set()
        await slow

    asyncio.run(change_stages_while_the_old_probe_is_out())

    assert main_module.stt_fabricating(new) is True
    assert main_module.stt_fabricating(old) is False


# --- (2b) a slow factory: the loop stays free and status keeps answering ---

@pytest.fixture
def slow_image_factory(monkeypatch):
    """An image plugin whose factory is stuck until the returned event is set."""
    real, building, release = registry.create, threading.Event(), threading.Event()

    def create(stage, name, settings, **options):
        if stage == "image":
            building.set()
            release.wait(20)
        return real(stage, name, settings, **options)

    monkeypatch.setattr(registry, "create", create)
    settings.STT_BACKEND = "demo"
    yield building, release
    release.set()


async def _longest_gap(coro) -> float:
    """The longest time the event loop was held while `coro` ran."""
    gaps, task = [0.0], asyncio.ensure_future(coro)
    while not task.done():
        before = time.monotonic()
        await asyncio.sleep(0.005)
        gaps.append(time.monotonic() - before)
    await task
    return max(gaps)


@pytest.mark.parametrize("already_building", [True, False])
def test_status_answers_while_a_stage_is_being_built(slow_image_factory, already_building):
    building, release = slow_image_factory
    answers = []

    async def ask():
        if already_building:
            threading.Thread(target=runtime.stages, daemon=True).start()
            assert await asyncio.to_thread(building.wait, 10)
        answers.append(await main_module.get_system_status())
        answers.append(await main_module.get_plugins())
        assert not release.is_set()

    started = time.monotonic()
    assert asyncio.run(_longest_gap(ask())) < 2
    assert time.monotonic() - started < 15
    status, plugins = answers
    assert status["stages"]["image"] == "auto" and status["stages"]["stt_fabricating"] is False
    assert status["stage_errors"] == plugins["stage_errors"] == {}
    release.set()
    assert runtime.stages().image is not None


@pytest.mark.parametrize("stage", ["miner", "story"])
def test_using_a_stage_that_is_slow_to_build_leaves_the_loop_free(stage, monkeypatch):
    class Slow:
        async def mine(self, scrambled):
            return [scrambled]

        async def invent_arc(self, past):
            return None

    def create(which, name, settings, **options):
        if which == stage:
            time.sleep(1.5)
        return Slow()

    monkeypatch.setattr(registry, "create", create)

    async def use():
        if stage == "miner":
            assert await main_module.mine_sentences("x") == ["x"]
        else:
            with pytest.raises(RuntimeError, match="did not invent"):
                await main_module.engine_for("slow-story").get_or_create_active_arc()

    assert asyncio.run(_longest_gap(use())) < 1


# --- (2c) the page hears that the check is done ---

@pytest.fixture
def events(monkeypatch):
    seen = []
    monkeypatch.setattr(main_module, "broadcast_event", seen.append)
    return seen


def test_the_end_of_the_speech_check_is_broadcast_after_its_answer_is_known(monkeypatch):
    stt, seen = WouldFabricate(), []
    monkeypatch.setattr(main_module, "broadcast_event",
                        lambda event: seen.append((event, main_module.stt_fabricating(stt))))
    asyncio.run(main_module._check_stt(stt))
    assert seen == [({"event": "STAGES_CHECKED"}, True)]


def test_a_stage_check_without_a_usable_speech_stage_is_broadcast_too(events):
    settings.STT_BACKEND = "wisper"
    asyncio.run(main_module._check_stages())
    assert events == [{"event": "STAGES_CHECKED"}]


def _record_thread(seen: list):
    async def handler():
        seen.append(threading.current_thread())
        return {}
    return handler


# --- (3) listing plugins scans the entry points once ---

def counting_entry_points(monkeypatch, installed: list):
    scans = []

    def lookup(group):
        scans.append(group)
        return [ep for ep in installed if ep.group == group]

    monkeypatch.setattr(registry, "entry_points", lookup)
    return scans


def test_listing_scans_entry_points_once_until_the_runtime_is_reset(monkeypatch):
    plugin = EntryPoint(name="checker", value="somewhere:create", group="comack.image_generators")
    scans = counting_entry_points(monkeypatch, [plugin])

    listings = [registry.names("image") for _ in range(3)] + [
        [info["name"] for info in registry.available("image")]]

    assert all("checker" in names for names in listings)
    assert scans == ["comack.image_generators"]
    runtime.reset()
    registry.names("image")
    assert scans == ["comack.image_generators"] * 2


def test_config_and_plugins_requests_do_not_rescan(client, monkeypatch):
    scans = counting_entry_points(monkeypatch, [])
    for _ in range(3):
        assert client.get("/api/config").status_code == 200
        assert client.get("/api/plugins").status_code == 200
    assert sorted(scans) == sorted(registry.STAGES.values())


def test_a_plugin_installed_while_running_is_found_when_it_is_selected(client, monkeypatch):
    installed: list = []
    counting_entry_points(monkeypatch, installed)
    assert "late" not in registry.names("image")  # scanned and cached without it

    installed.append(EntryPoint(name="late", value="server.generation.builtin.image:create_stub",
                                group="comack.image_generators"))

    assert client.patch("/api/config", json={"IMAGE_BACKEND": "late"}).status_code == 200
    assert isinstance(runtime.stages().image, StubImageGenerator)


def test_loading_an_unlisted_plugin_rescans_before_giving_up(monkeypatch):
    installed: list = []
    counting_entry_points(monkeypatch, installed)
    registry.names("image")
    installed.append(EntryPoint(name="late", value="server.generation.builtin.image:create_stub",
                                group="comack.image_generators"))
    assert registry.load("image", "late").__name__ == "create_stub"
    with pytest.raises(PluginNotFound):
        registry.load("image", "never")
