"""What is installed and what is selected: GET /api/plugins, the `stages` block of
/api/status, and the backend selectors as validated enums in /api/config."""
import logging
import tempfile
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest
import server.storage as st
from fakes import FakeSTT
from fastapi.testclient import TestClient

from server import config_api
from server import main as main_module
from server.config import settings
from server.generation import registry, runtime
from server.generation.builtin.image import AutoImageGenerator, StubImageGenerator
from server.generation.builtin.story import CannedStoryWriter
from server.generation.composition import Stages
from server.pipelines import PipelineRegistry

STAGE_SETTINGS = {"stt": "STT_BACKEND", "miner": "MINER_BACKEND", "story": "STORY_BACKEND",
                  "image": "IMAGE_BACKEND"}
TOKEN = "s3cret-token"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(st, "DB_PATH", Path(tempfile.mkdtemp()) / "plugins.db")
    st.init_db()
    monkeypatch.setattr(main_module, "pipelines", PipelineRegistry())
    env_file = tmp_path / ".env"
    monkeypatch.setattr(config_api, "ENV_FILE", env_file)
    return env_file


# --- GET /api/plugins ---

def test_plugins_lists_every_stage_with_its_selection_and_installed_plugins(client):
    body = client.get("/api/plugins").json()
    assert body["demo_mode"] is False
    assert set(body["stages"]) == set(STAGE_SETTINGS)
    for stage, setting in STAGE_SETTINGS.items():
        info = body["stages"][stage]
        assert set(info) == {"setting", "selected", "resolved", "available"}
        assert (info["setting"], info["selected"]) == (setting, "auto")
        assert info["available"] == registry.available(stage)
        assert all(set(plugin) == {"name", "source", "dist", "version"} for plugin in info["available"])
    assert {s: i["resolved"] for s, i in body["stages"].items()} == {
        "stt": "auto", "miner": "llm", "story": "llm", "image": "auto"}


def test_plugins_reports_explicit_selection_and_demo_defaults(client):
    settings.DEMO_MODE = True
    settings.IMAGE_BACKEND = "OpenAI"
    body = client.get("/api/plugins").json()
    assert body["demo_mode"] is True
    assert {s: (i["selected"], i["resolved"]) for s, i in body["stages"].items()} == {
        "stt": ("auto", "demo"), "miner": ("auto", "demo"), "story": ("auto", "canned"),
        "image": ("openai", "openai")}


def test_plugins_is_web_token_gated(client):
    settings.WEB_TOKEN = TOKEN
    assert client.get("/api/plugins").status_code == 401
    assert client.get("/api/plugins", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200


def test_polling_plugins_logs_a_shadowing_plugin_once(client, monkeypatch, caplog):
    shadow = EntryPoint(name="stub", value="somewhere_else:create", group="comack.image_generators")
    monkeypatch.setattr(registry, "entry_points",
                        lambda group: [shadow] if group == shadow.group else [])
    with caplog.at_level(logging.WARNING, logger="comack.plugins"):
        for _ in range(3):
            assert client.get("/api/plugins").status_code == 200
    assert len([r for r in caplog.records if "somewhere_else:create" in r.getMessage()]) == 1


# --- /api/status ---

LEGACY_STATUS_KEYS = {"status", "timestamp", "identity", "active_arc", "current_comic", "sneaky", "settings"}


def test_status_gains_stages_without_losing_a_key(client):
    body = client.get("/api/status").json()
    assert LEGACY_STATUS_KEYS <= set(body)
    assert set(body["identity"]) == {"hostname", "port", "display"}
    assert set(body["settings"]) == {"silence_threshold_seconds", "lines_wanted", "lines_collected",
                                     "pos_scramble_rate"}
    assert body["stages"] == {"stt": "auto", "miner": "llm", "story": "llm", "image": "auto",
                              "stt_fabricating": False}


def test_status_counts_collected_lines_for_the_default_device(client):
    st.db.save_transcript(1.0, 1.0, "[calm • low] here", st.DEFAULT_DEVICE_ID)
    st.db.save_transcript(2.0, 1.0, "[calm • low] there", "elsewhere")
    assert client.get("/api/status").json()["settings"]["lines_collected"] == 1


def test_status_reports_an_stt_stage_that_is_fabricating(client):
    stt = FakeSTT()
    stt.fabricating = True
    runtime.configure(Stages(stt=stt, miner=None, story=None, image=None,
                             names={"stt": "auto", "miner": "llm", "story": "llm", "image": "auto"}))
    assert client.get("/api/status").json()["stages"]["stt_fabricating"] is True


def test_fabrication_probe_prefers_will_fabricate_and_falls_back_to_the_attribute():
    class Probing:
        fabricating = False

        def will_fabricate(self):
            return True

    class Flagged:
        fabricating = True

    assert main_module.stt_will_fabricate(Probing()) is True
    assert main_module.stt_will_fabricate(Flagged()) is True
    assert main_module.stt_will_fabricate(FakeSTT()) is False


def test_hostname_is_looked_up_once(client, monkeypatch):
    calls = []
    main_module.hostname.cache_clear()
    monkeypatch.setattr(main_module.socket, "gethostname", lambda: calls.append(1) or "comic-box")
    try:
        assert [client.get("/api/status").json()["identity"]["hostname"] for _ in range(3)] == ["comic-box"] * 3
        assert len(calls) == 1
    finally:
        main_module.hostname.cache_clear()


# --- /api/config: selectors as validated enums ---

def test_config_lists_each_selector_as_an_enum_of_installed_plugins(client):
    fields = client.get("/api/config").json()["fields"]
    for stage, setting in STAGE_SETTINGS.items():
        names = registry.names(stage)
        assert fields[setting]["value_type"] == "enum"
        assert fields[setting]["choices"] == ["auto", *[n for n in names if n != "auto"]]
        assert fields[setting]["runtime_adjustable"] is True
    # A superset: a developer may have a third-party plugin (the docs' example) installed.
    assert {"auto", "diffusers", "openai", "stub"} <= set(fields["IMAGE_BACKEND"]["choices"])
    assert fields["WHISPER_DEVICE"]["choices"] == ["cuda", "cpu", "auto"]  # Literal fields unchanged


def test_patching_a_selector_applies_to_the_next_stages_call(client, isolated):
    assert isinstance(runtime.stages().image, AutoImageGenerator)  # built and cached
    resp = client.patch("/api/config", json={"IMAGE_BACKEND": "stub"})
    assert resp.status_code == 200
    assert resp.json()["results"] == {"IMAGE_BACKEND": "applied"}
    stages = runtime.stages()
    assert stages.names["image"] == "stub" and isinstance(stages.image, StubImageGenerator)
    assert "IMAGE_BACKEND=stub" in isolated.read_text()


def test_patching_demo_mode_applies_to_the_next_stages_call(client):
    runtime.stages()
    assert client.patch("/api/config", json={"DEMO_MODE": True}).json()["results"] == {"DEMO_MODE": "applied"}
    stages = runtime.stages()
    assert stages.names == {"stt": "demo", "miner": "demo", "story": "canned", "image": "stub"}
    assert isinstance(stages.story, CannedStoryWriter)


def test_unrelated_patch_keeps_the_running_stages(client):
    before = runtime.stages()
    assert client.patch("/api/config", json={"COMIC_MIN_MINUTES": 7}).status_code == 200
    assert runtime.stages() is before


def test_patching_an_unknown_plugin_is_a_400_with_a_suggestion(client, isolated):
    stages, values = runtime.stages(), settings.model_dump()
    resp = client.patch("/api/config", json={"IMAGE_BACKEND": "stubb", "COMIC_MIN_MINUTES": 7})
    assert resp.status_code == 400
    (error,) = resp.json()["detail"]["errors"]
    assert "IMAGE_BACKEND" in error and "'stubb'" in error and "Did you mean 'stub'?" in error
    assert settings.model_dump() == values  # nothing applied, not even the valid half
    assert not isolated.exists() and runtime.stages() is stages


def test_selector_names_are_matched_the_way_they_are_resolved(client):
    assert client.patch("/api/config", json={"STORY_BACKEND": " Canned "}).status_code == 200
    assert runtime.stages().names["story"] == "canned"
    assert client.patch("/api/config", json={"STORY_BACKEND": "auto"}).status_code == 200
    assert runtime.stages().names["story"] == "llm"


def test_a_patched_selector_is_stored_as_the_choice_it_matched(client, isolated):
    """The value GET /api/config reports back must be one of that field's own choices."""
    body = client.patch("/api/config", json={"STORY_BACKEND": " Canned ", "MINER_BACKEND": ""}).json()
    assert (body["config"]["STORY_BACKEND"], body["config"]["MINER_BACKEND"]) == ("canned", "auto")
    assert (settings.STORY_BACKEND, settings.MINER_BACKEND) == ("canned", "auto")
    assert "STORY_BACKEND=canned\n" in isolated.read_text()
    fields = client.get("/api/config").json()["fields"]
    assert body["config"]["STORY_BACKEND"] in fields["STORY_BACKEND"]["choices"]


def test_a_selector_that_is_not_text_is_rejected_not_read_as_a_plugin_name(client):
    """null must not become the speech-to-text plugin called 'none'."""
    assert client.patch("/api/config", json={"STT_BACKEND": None}).status_code == 400
    assert settings.STT_BACKEND == "auto"


def test_settings_bound_at_pipeline_build_report_restart_required(client):
    body = client.patch("/api/config", json={"VAD_ENERGY_THRESHOLD": 700, "VAD_SPEECH_PAD_SECONDS": 1.0}).json()
    assert set(body["results"].values()) == {"restart_required"}
    fields = client.get("/api/config").json()["fields"]
    assert fields["VAD_ENERGY_THRESHOLD"]["runtime_adjustable"] is False


def test_settings_read_at_each_use_report_applied(client):
    """The speech buffer cap is read per segment and the colour-bin policy per page."""
    body = client.patch("/api/config", json={"MAX_BUFFERED_SPEECH_SECONDS": 600, "COLOR_BIN": "lazy"}).json()
    assert body["results"] == {"MAX_BUFFERED_SPEECH_SECONDS": "applied", "COLOR_BIN": "applied"}
