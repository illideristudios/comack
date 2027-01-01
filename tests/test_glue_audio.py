"""Audio-side glue: the speech-cap counter in /api/status, the scrambler pools built once
under concurrency, and the Whisper load failure that no longer promises a mock."""
import logging
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest
import server.storage as st

from server import config
from server import main as main_module
from server.audio import transcriber as transcriber_module
from server.audio.transcriber import Transcriber
from server.audio.vad import SpeechSegment
from server.pipelines import PipelineRegistry
from server.privacy import pos_scrambler as ps

SECOND = b"\x01\x00" * 16000
FAKE_POOLS = {"NN": ["kettle", "ladder"], "VB": ["carry"]}


def hear(transcriber: Transcriber, seconds: int) -> None:
    for i in range(seconds):
        transcriber.add_segment(SpeechSegment(pcm_bytes=SECOND, timestamp=float(i), duration_seconds=1.0))


# --- (4) speech dropped by the cap: a running total, and in /api/status ---

def test_dropped_speech_keeps_a_running_total_across_takes():
    transcriber = Transcriber(max_buffered_seconds=3)
    hear(transcriber, 5)
    assert (transcriber.dropped_seconds, transcriber.dropped_seconds_total) == (2.0, 2.0)
    transcriber.take()
    assert (transcriber.dropped_seconds, transcriber.dropped_seconds_total) == (0.0, 2.0)
    hear(transcriber, 4)
    assert (transcriber.dropped_seconds, transcriber.dropped_seconds_total) == (1.0, 3.0)


@pytest.fixture
def lanes(monkeypatch):
    monkeypatch.setattr(st, "DB_PATH", Path(tempfile.mkdtemp()) / "audio.db")
    st.init_db()
    registry = PipelineRegistry()
    monkeypatch.setattr(main_module, "pipelines", registry)
    return registry


def test_status_reports_dropped_speech_over_every_lane(client, lanes):
    assert client.get("/api/status").json()["audio"] == {"dropped_seconds": 0.0, "dropped_seconds_total": 0.0}
    for device_id, heard in ((st.DEFAULT_DEVICE_ID, 5), ("kitchen", 4)):
        lane = lanes.for_device(device_id).transcriber
        lane._max_buffered_seconds = 3
        hear(lane, heard)
    lanes.for_device("kitchen").transcriber.take()

    assert client.get("/api/status").json()["audio"] == {"dropped_seconds": 2.0, "dropped_seconds_total": 3.0}


# --- (5) two cold threads build the pools once ---

@pytest.fixture
def cold_pools(monkeypatch, tmp_path):
    builds = []

    def slow_build():
        builds.append(threading.current_thread().name)
        time.sleep(0.2)
        return {tag: list(words) for tag, words in FAKE_POOLS.items()}

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(ps, "_build_pools", slow_build)
    ps.pools.cache_clear()
    yield builds
    ps.pools.cache_clear()


def test_two_cold_threads_build_the_pools_once(cold_pools, caplog):
    start = threading.Barrier(2)
    results = []

    def ask():
        start.wait(5)
        results.append(ps.pools())

    threads = [threading.Thread(target=ask) for _ in range(2)]
    with caplog.at_level(logging.WARNING, logger="comack.scrambler"):
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)

    assert len(cold_pools) == 1
    assert len(results) == 2 and results[0] is results[1] and results[0] == FAKE_POOLS
    assert not caplog.records  # no "Could not cache": nobody tripped over a temp file
    assert list(ps._cache_path().parent.glob("*.tmp")) == []


def test_pools_cache_file_format_is_unchanged(cold_pools):
    import json
    ps.pools()
    assert json.loads(ps._cache_path().read_text(encoding="utf-8")) == FAKE_POOLS


# --- (9) the legacy canned-speech delegate is gone; the load warning promises nothing ---

def test_the_legacy_fallback_speech_delegate_is_gone():
    assert not hasattr(Transcriber, "_generate_fallback_speech")


def test_a_failed_whisper_load_does_not_claim_a_mock_takes_over(monkeypatch, caplog):
    monkeypatch.setattr(transcriber_module, "_whisper_model", None)
    monkeypatch.setattr(transcriber_module, "_model_failed", False)
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # import fails
    with caplog.at_level(logging.WARNING, logger="comack.transcriber"):
        assert transcriber_module._get_whisper_model() is None
    (warning,) = [r.getMessage() for r in caplog.records]
    assert "Could not load faster-whisper" in warning
    assert "mock" not in warning.lower() and "falling back" not in warning.lower()
