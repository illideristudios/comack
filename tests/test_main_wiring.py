"""server.main as a composition root: its old names keep their observable behaviour
(record, events, stored rows) while their bodies run the application use cases on the
selected generation stages."""
import asyncio
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import server.storage as st
from fakes import FakeMiner, FakePublisher
from fastapi.testclient import TestClient

from server import llm as llm_client
from server import main as main_module
from server.application import pacing
from server.application.comic_pipeline import ComicPipeline
from server.application.intake import Intake
from server.generation import runtime
from server.generation.composition import Stages
from server.privacy import pos_scrambler
from server.story import narrative_engine

DEVICE = "studio"
BIBLE = {"title": "Moss Patrol", "genre": "pastoral superhero", "premise": "Snails guard a pond.",
         "tone": "earnest kids' adventure", "art_style": "rubber-hose cartoon", "cast": ["Shelly: the leader"]}
PANELS = [
    {"panel_number": 1, "scene_description": "wide shot of the pond", "narration": "Meanwhile...",
     "speech_balloons": [{"character": "Shelly", "text": "The pond rises."}], "sound_effect": None},
    {"panel_number": 2, "scene_description": "close up on a snail", "narration": None,
     "speech_balloons": [{"character": "Gill", "text": "Hold the line."}], "sound_effect": "SPLASH"},
]
SCRIPT_REPLY = {"title": "The Rains", "layout_type": "two-columns", "panels": PANELS, "lines_wanted_next": 5}
NOTES = ["[calm • low] first line", "[calm • low] second line", "[calm • low] third line"]


class StubCompositor:
    def compose_comic(self, script):
        return Path("page.png"), Path("page.bin")


class OnePipeline:
    """Stands in for the pipeline registry: one device, a recording release slot."""

    def __init__(self):
        self.device_id = DEVICE
        self.dispatcher = FakePublisher(DEVICE)

    def for_device(self, device_id):
        assert device_id == DEVICE
        return self


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(st, "DB_PATH", Path(tempfile.mkdtemp()) / "wiring.db")
    st.init_db()
    monkeypatch.setattr(main_module, "generation_lock", asyncio.Lock())
    narrative_engine._engines.clear()
    yield
    narrative_engine._engines.clear()


@pytest.fixture
def events(monkeypatch):
    seen = []
    monkeypatch.setattr(main_module, "broadcast_event", seen.append)
    return seen


def use_miner(miner) -> None:
    runtime.configure(Stages(stt=None, miner=miner, story=None, image=None, names={"miner": "fake"}))


# --- characterization: what the old bodies produced ---

def test_generation_cycle_record_event_and_bookkeeping_are_unchanged(monkeypatch, events):
    fake_pipelines = OnePipeline()
    monkeypatch.setattr(main_module, "pipelines", fake_pipelines)
    monkeypatch.setattr(main_module, "comic_compositor", StubCompositor())
    for index, text in enumerate(NOTES):
        st.db.save_transcript(100.0 + index, 1.0, text, DEVICE)
    st.db.save_transcript(50.0, 1.0, "[calm • low] another room", "elsewhere")
    st.db.set_state(f"lines_wanted:{DEVICE}", "2")

    with patch.object(llm_client, "complete_json", AsyncMock(side_effect=[BIBLE, SCRIPT_REPLY])):
        record = asyncio.run(main_module.run_comic_generation_cycle(DEVICE))

    created_at = record.pop("created_at")
    assert isinstance(created_at, float)
    script = {
        "issue_number": 1, "series_issue": 1, "arc_id": 1, "arc_title": "Moss Patrol",
        "genre": "pastoral superhero", "art_style": "rubber-hose cartoon", "tone": "earnest kids' adventure",
        "title": "The Rains", "layout_type": "two-columns", "panel_count": 2, "panels": PANELS,
        "lines_wanted_next": 5, "dialogue_used": NOTES[:2],
    }
    assert record == {
        "id": 1, "issue_number": 1, "series_issue": 1, "device_id": DEVICE, "title": "The Rains",
        "layout_type": "two-columns", "panel_count": 2, "status": "STEALTH_HOLD", "script": script,
        "png_url": "/api/comics/1/png", "bin_url": "/api/comics/1/bin",
    }
    assert fake_pipelines.dispatcher.queued == [record]
    assert events == [{"event": "NEW_COMIC_QUEUED", "comic": record,
                       "status": fake_pipelines.dispatcher.get_status()}]
    # bookkeeping: the two oldest notes are consumed, the third stays queued for this device
    assert st.db.get_state(f"lines_wanted:{DEVICE}") == "5"
    assert [n["scrambled_text"] for n in st.db.get_unprocessed_transcripts(DEVICE)] == NOTES[2:]
    assert len(st.db.get_unprocessed_transcripts("elsewhere")) == 1
    saved = st.db.get_comic(1)
    assert (saved["image_path"], saved["bin_path"], saved["device_id"]) == ("page.png", "page.bin", DEVICE)


def test_mine_and_store_event_and_row_are_unchanged_and_patched_mine_sentences_is_honoured(events):
    miner = AsyncMock(return_value=["[wry • low] the kettle sang", "[wry • low] nobody listened"])
    with patch.object(main_module, "mine_sentences", miner):
        asyncio.run(main_module.mine_and_store("scrambled words", 10.0, 2.0, device_id=DEVICE))

    miner.assert_awaited_once_with("scrambled words")
    rows = st.db.get_unprocessed_transcripts(DEVICE)
    assert [r["scrambled_text"] for r in rows] == ["[wry • low] the kettle sang", "[wry • low] nobody listened"]
    assert events == [
        {"event": "NEW_TRANSCRIPT", "transcript": {
            "id": row["id"], "timestamp": 10.0, "duration_seconds": 2.0,
            "scrambled_text": row["scrambled_text"], "device_id": DEVICE}}
        for row in rows
    ]


# --- rewiring ---

def test_mine_and_store_uses_the_selected_miner_stage(events):
    miner = FakeMiner(rows=["[calm • low] mined row"])
    use_miner(miner)
    asyncio.run(main_module.mine_and_store("scrambled words", 10.0, 2.0, device_id=DEVICE))
    assert miner.seen == ["scrambled words"]
    assert [r["scrambled_text"] for r in st.db.get_unprocessed_transcripts(DEVICE)] == ["[calm • low] mined row"]


def test_mine_sentences_is_the_selected_miner_stage():
    miner = FakeMiner(rows=["a row"])
    use_miner(miner)
    assert asyncio.run(main_module.mine_sentences("scrambled")) == ["a row"]


def test_generation_cycle_runs_the_application_comic_pipeline():
    record = {"id": 7}
    with patch.object(ComicPipeline, "generate", AsyncMock(return_value=record)) as generate:
        assert asyncio.run(main_module.run_comic_generation_cycle(DEVICE)) is record
    generate.assert_awaited_once_with(DEVICE)


def test_simulate_speech_goes_through_intake_so_raw_text_never_reaches_the_store(monkeypatch, events):
    raw = "my actual secret sentence"
    miner = FakeMiner()  # stores whatever it is handed: proves what reached it
    use_miner(miner)
    monkeypatch.setattr(main_module, "pipelines", main_module.pipelines.__class__())
    monkeypatch.setattr(pos_scrambler, "scramble_text", lambda text, rate: f"<{len(text)} chars at {rate}>")
    ingested = []
    real_ingest_text = Intake.ingest_text

    async def spy(self, raw_text, timestamp, duration, device_id):
        ingested.append((raw_text, duration, device_id))
        return await real_ingest_text(self, raw_text, timestamp, duration, device_id)

    monkeypatch.setattr(Intake, "ingest_text", spy)
    response = TestClient(main_module.app).post("/api/test/simulate_speech", json={"text": raw, "duration": 1.5})

    assert response.json() == {"status": "simulated"}
    assert ingested == [(raw, 1.5, st.DEFAULT_DEVICE_ID)]
    scrambled = f"<{len(raw)} chars at {main_module.settings.POS_SCRAMBLE_RATE}>"
    assert miner.seen == [scrambled]
    assert [r["scrambled_text"] for r in st.db.get_unprocessed_transcripts()] == [scrambled]
    assert raw not in str(events)


def test_comic_due_delegates_to_application_pacing(monkeypatch):
    calls = []

    def fake_comic_due(since, have, wanted, *, min_minutes, max_minutes):
        calls.append((since, have, wanted, min_minutes, max_minutes))
        return "verdict"

    monkeypatch.setattr(pacing, "comic_due", fake_comic_due)
    main_module.settings.COMIC_MIN_MINUTES = 7
    main_module.settings.COMIC_MAX_MINUTES = 70
    assert main_module.comic_due(120.0, 3, 5) == "verdict"
    assert calls == [(120.0, 3, 5, 7, 70)]


def test_scheduler_counts_notes_without_loading_them(monkeypatch):
    class Connected:
        device_id = DEVICE

    class Active:
        def active(self):
            return [Connected()]

    monkeypatch.setattr(main_module, "pipelines", Active())
    st.db.save_transcript(1.0, 1.0, "[calm • low] a line", DEVICE)
    monkeypatch.setattr(st.Database, "get_unprocessed_transcripts",
                        lambda *a, **k: pytest.fail("the scheduler loaded every note to count them"))
    seen = []
    monkeypatch.setattr(main_module, "comic_due", lambda since, have, wanted: seen.append((have, wanted)) or False)
    st.db.set_state(pacing.lines_wanted_key(DEVICE), "4")
    asyncio.run(main_module.scheduler_tick(started=0.0))
    assert seen == [(1, 4)]
