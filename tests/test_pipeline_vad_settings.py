"""A device lane's VAD is tuned from settings, not hard-coded."""
import pytest

import server.storage as st
from server.config import settings
from server.pipelines import DevicePipeline


@pytest.fixture(autouse=True)
def isolated_db(monkeypatch, tmp_path):
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "vad.db")
    st.init_db()


def lane() -> DevicePipeline:
    return DevicePipeline("studio", None, lambda phrase: None)


def test_defaults_reproduce_the_former_hard_coded_values():
    vad = lane().vad
    assert (vad.sample_rate, vad.energy_threshold, vad.speech_pad_seconds) == (16000, 650.0, 0.8)
    assert vad.device_id == "studio"


def test_vad_parameters_follow_settings():
    settings.VAD_ENERGY_THRESHOLD = 900.0
    settings.VAD_SPEECH_PAD_SECONDS = 1.5
    vad = lane().vad
    assert (vad.energy_threshold, vad.speech_pad_seconds) == (900.0, 1.5)


def test_segments_still_reach_the_lanes_own_batch():
    pipe = lane()
    assert pipe.vad.on_speech_segment == pipe.transcriber.add_segment
