"""Audio intake depends on the SpeechToText port: injected, or the runtime default."""
import inspect
from unittest.mock import patch

import pytest

import server.storage as st
from server import pipelines as pipelines_module
from server.audio import transcriber as transcriber_module
from server.audio.transcriber import Transcriber
from server.config import settings
from server.generation import runtime
from server.generation.builtin import stt as stt_plugins
from server.pipelines import DevicePipeline, PipelineRegistry

SECOND = b"\x00\x00" * 16000


class FakeSTT:
    def __init__(self, text: str = "Pass the mug."):
        self.text = text
        self.heard: list[bytes] = []

    def transcribe(self, pcm: bytes, sample_rate: int = 16000) -> str:
        self.heard.append(pcm)
        return self.text


def shout(text: str, rate: float) -> str:
    return text.upper()


@pytest.fixture
def isolated_db(monkeypatch, tmp_path):
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "stt.db")
    st.init_db()


@pytest.fixture
def no_whisper(monkeypatch):
    monkeypatch.setattr(transcriber_module, "_get_whisper_model", lambda: None)
    runtime.reset()


# ── Transcriber ──────────────────────────────────────────────────────────

def test_batch_returns_the_scrambled_form_of_the_injected_stt_text():
    fake = FakeSTT("Pass the mug.")
    with patch.object(transcriber_module, "scramble_text", shout):
        result = Transcriber(stt=fake).transcribe_batch(SECOND * 2, 5.0)
    assert result == ("PASS THE MUG.", 5.0, 2.0)
    assert fake.heard == [SECOND * 2]


def test_public_transcribe_and_its_private_alias_reach_the_injected_stt():
    transcriber = Transcriber(stt=FakeSTT("hello"))
    assert transcriber.transcribe(SECOND) == "hello"
    assert transcriber._transcribe(SECOND) == "hello"


def test_without_an_stt_the_runtime_default_is_resolved_at_call_time():
    transcriber = Transcriber()
    fake = FakeSTT("from the runtime")
    with patch.object(runtime, "stages", return_value=type("S", (), {"stt": fake})()):
        assert transcriber.transcribe(SECOND) == "from the runtime"


def test_stt_backend_none_yields_no_batch(no_whisper):
    settings.STT_BACKEND = "none"
    assert Transcriber().transcribe_batch(SECOND * 6, 1.0) is None


def test_stt_backend_whisper_without_a_model_yields_no_batch(no_whisper):
    settings.STT_BACKEND = "whisper"
    assert Transcriber().transcribe_batch(SECOND * 6, 1.0) is None  # no fabricated speech


def test_auto_default_still_yields_canned_phrases_without_a_model(no_whisper):
    assert Transcriber().transcribe(SECOND) in stt_plugins.SHORT_PHRASES
    with patch.object(transcriber_module, "scramble_text", shout):
        text, start, seconds = Transcriber().transcribe_batch(SECOND * 6, 3.0)
    assert text in [p.upper() for p in stt_plugins.LONG_PHRASES]
    assert (start, seconds) == (3.0, 6.0)


def test_canned_phrases_live_only_in_the_stt_plugin():
    source = inspect.getsource(transcriber_module) + inspect.getsource(pipelines_module)
    for phrase in stt_plugins.SHORT_PHRASES + stt_plugins.MEDIUM_PHRASES + stt_plugins.LONG_PHRASES:
        assert phrase not in source


# ── AutoSTT eager check ──────────────────────────────────────────────────

def test_auto_stt_says_up_front_whether_it_will_fabricate():
    auto = stt_plugins.create_auto(settings)
    with patch.object(transcriber_module, "_get_whisper_model", return_value=None):
        assert auto.will_fabricate() is True
    with patch.object(transcriber_module, "_get_whisper_model", return_value=object()):
        assert auto.will_fabricate() is False
    assert auto.fabricating is False  # nothing was transcribed, so nothing was made up yet


# ── pipelines ────────────────────────────────────────────────────────────

def test_device_pipeline_hands_the_public_transcribe_to_the_trigger_listener(isolated_db):
    fake = FakeSTT("alpha protocol")
    pipe = DevicePipeline("studio", None, lambda phrase: None, stt=fake)
    assert pipe.trigger_listener._transcribe == pipe.transcriber.transcribe
    assert pipe.trigger_listener._transcribe(SECOND) == "alpha protocol"
    assert fake.heard == [SECOND]


def test_device_pipeline_keeps_its_positional_signature(isolated_db):
    fired = []
    pipe = DevicePipeline("studio", None, fired.append)
    pipe.trigger_listener._on_trigger("alpha protocol")
    assert fired == ["alpha protocol"]


def test_registry_passes_its_stt_to_every_lane(isolated_db):
    fake = FakeSTT("shared")
    registry = PipelineRegistry(stt=fake)
    lanes = [registry.for_device("living-room"), registry.for_device("studio")]
    assert [lane.transcriber.transcribe(SECOND) for lane in lanes] == ["shared", "shared"]


def test_registry_stt_can_be_set_after_construction(isolated_db):
    registry = PipelineRegistry()
    assert registry.stt is None
    registry.stt = FakeSTT("late")
    assert registry.for_device("studio").transcriber.transcribe(SECOND) == "late"
