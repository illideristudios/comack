"""DEMO_MODE end to end: boot the real app with its lifespan and get a revealed comic
with no LLM, GPU or network. Plus what startup says about the selected stages."""
import asyncio
import logging
import sys
import tempfile
import time
from pathlib import Path

import pytest
import server.render.comic_compositor as compositor
import server.storage as st
from fakes import FakeSTT
from fastapi.testclient import TestClient

from server import main as main_module
from server.application.demo import DEMO_TRANSCRIPT
from server.config import settings
from server.generation import runtime
from server.generation.composition import Stages
from server.pipelines import PipelineRegistry
from server.storage import DEFAULT_DEVICE_ID
from server.story import narrative_engine

BOOT_DEADLINE_S = 60.0
BIN_BYTES = 48_000


@pytest.fixture(autouse=True)
def fresh_install(monkeypatch):
    """An empty database and comics directory, and none of the process-wide state
    (pipelines, engines, lock) an earlier test's event loop may have left behind."""
    root = Path(tempfile.mkdtemp())
    comics_dir = root / "comics"
    comics_dir.mkdir()
    monkeypatch.setattr(st, "DB_PATH", root / "demo.db")
    st.init_db()
    monkeypatch.setattr(compositor, "COMICS_DIR", comics_dir)
    monkeypatch.setattr(main_module, "COMICS_DIR", comics_dir)
    # The Spectra 6 dither is seconds of pure Python per page and has its own tests.
    monkeypatch.setattr(compositor, "dither_spectra6", lambda page: (page, bytes(800 * 480 // 2)))
    monkeypatch.setattr(main_module, "pipelines", PipelineRegistry())
    monkeypatch.setattr(main_module, "generation_lock", asyncio.Lock())
    monkeypatch.setattr(main_module, "_trigger_running", {})
    narrative_engine._engines.clear()
    yield comics_dir
    narrative_engine._engines.clear()


def wait_for_current_comic(client) -> dict:
    deadline = time.monotonic() + BOOT_DEADLINE_S
    while time.monotonic() < deadline:
        response = client.get("/api/comics/current")
        if response.status_code == 200:
            return response.json()
        time.sleep(0.1)
    pytest.fail(f"no comic was revealed within {BOOT_DEADLINE_S:.0f}s of a DEMO_MODE boot")


def note_count() -> int:
    with st.get_connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM transcripts").fetchone()[0]


def test_demo_mode_boot_reveals_a_first_comic_without_llm_gpu_or_network(fresh_install, blocked_http):
    settings.DEMO_MODE = True
    settings.LLM_URL = ""
    with TestClient(main_module.app) as client:
        comic = wait_for_current_comic(client)
        png = client.get("/api/comics/current.png")
        plugins = client.get("/api/plugins").json()

    assert (comic["issue_number"], comic["status"], comic["device_id"]) == (1, "DISPLAYED", DEFAULT_DEVICE_ID)
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")
    assert (fresh_install / "issue_0001.png").is_file()
    assert (fresh_install / "issue_0001.bin").stat().st_size == BIN_BYTES
    assert plugins["demo_mode"] is True
    assert {s: i["resolved"] for s, i in plugins["stages"].items()} == {
        "stt": "demo", "miner": "demo", "story": "canned", "image": "stub"}
    # the seed went through the privacy gate: stored rows are mined rows, never the transcript itself
    with st.get_connection() as conn:
        stored = [row[0] for row in conn.execute("SELECT scrambled_text FROM transcripts")]
    assert len(stored) >= len(DEMO_TRANSCRIPT)
    assert all(text.startswith("[") for text in stored)
    assert not set(stored) & set(DEMO_TRANSCRIPT)
    assert blocked_http == []
    assert "torch" not in sys.modules


def test_demo_mode_restart_neither_reseeds_nor_redraws(fresh_install):
    settings.DEMO_MODE = True
    with TestClient(main_module.app) as client:
        wait_for_current_comic(client)
    seeded = note_count()
    main_module.pipelines = PipelineRegistry()  # a new process (the fixture restores the original)
    with TestClient(main_module.app) as client:
        assert client.get("/api/comics/current").json()["issue_number"] == 1
        time.sleep(0.3)
    assert note_count() == seeded
    assert [c["issue_number"] for c in st.db.get_recent_comics()] == [1]


def test_without_demo_mode_nothing_is_seeded(monkeypatch):
    started = []

    async def first_comic(device_id=DEFAULT_DEVICE_ID):
        started.append(device_id)

    monkeypatch.setattr(main_module, "_trigger_cycle_and_dispatch", first_comic)
    with TestClient(main_module.app):
        time.sleep(0.2)
    assert started == [DEFAULT_DEVICE_ID]  # the existing first-comic path still runs
    assert note_count() == 0


def boot_with_stt(monkeypatch, caplog, stt) -> str:
    async def no_first_comic(device_id=DEFAULT_DEVICE_ID):
        return None

    monkeypatch.setattr(main_module, "_trigger_cycle_and_dispatch", no_first_comic)
    runtime.configure(Stages(stt=stt, miner=None, story=None, image=None,
                             names={"stt": "auto", "miner": "llm", "story": "llm", "image": "auto"}))
    with caplog.at_level(logging.INFO, logger="comack.main"):
        with TestClient(main_module.app) as client:
            deadline = time.monotonic() + 5
            while "speech" not in caplog.text and time.monotonic() < deadline:
                time.sleep(0.05)
            status = client.get("/api/status").json()
    return caplog.text, status


def test_startup_logs_the_resolved_stages_and_warns_when_speech_will_be_fabricated(monkeypatch, caplog):
    class WouldFabricate(FakeSTT):
        fabricating = False  # nothing transcribed yet: only the probe knows

        def will_fabricate(self):
            return True

    log, status = boot_with_stt(monkeypatch, caplog, WouldFabricate())
    assert "stt=auto, miner=llm, story=llm, image=auto" in log
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and "canned" in r.getMessage()]
    assert len(warnings) == 1
    assert "STT_BACKEND=whisper" in warnings[0] and "DEMO_MODE" in warnings[0]
    assert status["stages"]["stt_fabricating"] is True


def test_startup_does_not_warn_when_the_stt_stage_really_transcribes(monkeypatch, caplog):
    boot_with_stt(monkeypatch, caplog, FakeSTT())
    assert not [r for r in caplog.records if r.levelno == logging.WARNING and "canned" in r.getMessage()]
