"""NarrativeEngine writes through a StoryWriter: injected, or the selected story stage.
The engine keeps the bookkeeping (arcs, numbering, layout, fallback); the writer only writes."""
import asyncio
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import server.storage as st
from fakes import FakeStoryWriter

from server import llm as llm_client
from server.config import settings
from server.generation import runtime
from server.generation.builtin.story import CANNED_BIBLES, CannedStoryWriter
from server.generation.composition import Stages
from server.generation.ports import ScriptBrief
from server.story import narrative_engine
from server.story.narrative_engine import NarrativeEngine, engine_for

BIBLE = {"title": "Moss Patrol", "genre": "pastoral superhero", "premise": "Snails guard a pond.",
         "tone": "earnest kids' adventure", "art_style": "rubber-hose cartoon", "cast": ["Shelly: the leader"]}
SCRIPT = {"title": "The Rains", "layout_type": "two-columns", "lines_wanted_next": 5,
          "panels": [{"panel_number": 1, "scene_description": "a pond"},
                     {"panel_number": 2, "scene_description": "a snail"}]}
NOTES = [{"id": 1, "scrambled_text": "[calm • low] the pond hums"}, {"id": 2, "scrambled_text": ""}]


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(st, "DB_PATH", Path(tempfile.mkdtemp()) / "writer.db")
    st.init_db()
    narrative_engine._engines.clear()
    yield
    narrative_engine._engines.clear()


@pytest.fixture
def no_llm():
    """Any LLM call fails the test."""
    with patch.object(llm_client, "complete_json", AsyncMock(side_effect=AssertionError("LLM called"))) as llm:
        yield llm


def use_story(writer) -> None:
    runtime.configure(Stages(stt=None, miner=None, story=writer, image=None, names={"story": "fake"}))


def test_injected_writer_invents_the_arc_then_writes_the_script_without_the_llm(no_llm):
    writer = FakeStoryWriter(arc=BIBLE, script=SCRIPT)
    script = asyncio.run(NarrativeEngine("d", writer=writer).generate_comic_script(NOTES))

    assert len(writer.past_arcs) == 1 and len(writer.briefs) == 1
    no_llm.assert_not_awaited()
    brief = writer.briefs[0]
    assert isinstance(brief, ScriptBrief)
    assert (brief.arc["title"], brief.series_issue, list(brief.arc_comics)) == ("Moss Patrol", 1, [])
    assert list(brief.mined_elements) == ["[calm • low] the pond hums"]
    assert script == {
        "issue_number": 1, "series_issue": 1, "arc_id": brief.arc["id"], "arc_title": "Moss Patrol",
        "genre": "pastoral superhero", "art_style": "rubber-hose cartoon", "tone": "earnest kids' adventure",
        "title": "The Rains", "layout_type": "two-columns", "panel_count": 2, "panels": SCRIPT["panels"],
        "lines_wanted_next": 5, "dialogue_used": ["[calm • low] the pond hums"],
    }


def test_writer_is_told_this_devices_recent_arcs_only_oldest_first(no_llm):
    for index in range(14):
        st.db.conclude_arc(st.db.create_arc(f"Show {index}", "genre", "premise", 10, "d"))
    st.db.conclude_arc(st.db.create_arc("Other Room", "genre", "premise", 10, "elsewhere"))
    writer = FakeStoryWriter(arc=BIBLE, script=SCRIPT)
    asyncio.run(NarrativeEngine("d", writer=writer).get_or_create_active_arc())
    assert [a["title"] for a in writer.past_arcs[0]] == [f"Show {i}" for i in range(2, 14)]


def test_engine_for_resolves_the_selected_story_stage_at_call_time(no_llm):
    engine = engine_for("d")  # cached before the stage is chosen: selection is not frozen in
    writer = FakeStoryWriter(arc=BIBLE, script=SCRIPT)
    use_story(writer)
    assert asyncio.run(engine.generate_comic_script([]))["title"] == "The Rains"
    assert len(writer.briefs) == 1

    replacement = FakeStoryWriter(arc=BIBLE, script={**SCRIPT, "title": "Second Writer"})
    use_story(replacement)
    assert asyncio.run(engine_for("d").generate_comic_script([]))["title"] == "Second Writer"
    assert len(writer.briefs) == 1


def test_default_story_stage_is_still_the_llm():
    with patch.object(llm_client, "complete_json", AsyncMock(side_effect=[BIBLE, SCRIPT])) as llm:
        script = asyncio.run(engine_for("d").generate_comic_script([]))
    assert script["title"] == "The Rains" and llm.await_count == 2


def test_canned_writer_produces_a_first_issue_with_no_llm_configured(no_llm):
    settings.LLM_URL = ""
    script = asyncio.run(NarrativeEngine("d", writer=CannedStoryWriter()).generate_comic_script(NOTES))
    assert (script["issue_number"], script["series_issue"]) == (1, 1)
    assert script["arc_title"] == CANNED_BIBLES[0]["title"]
    assert script["panel_count"] == len(script["panels"]) >= 2
    no_llm.assert_not_awaited()


def test_writer_without_a_bible_still_raises_and_creates_no_arc(no_llm):
    engine = NarrativeEngine("d", writer=FakeStoryWriter(arc=None, script=SCRIPT))
    with pytest.raises(RuntimeError, match="did not invent a new arc; the next cycle retries"):
        asyncio.run(engine.get_or_create_active_arc())
    assert st.db.get_active_arc("d") is None


def test_writer_without_a_script_still_yields_the_fallback_script(no_llm):
    engine = NarrativeEngine("d", writer=FakeStoryWriter(arc=BIBLE, script=None))
    script = asyncio.run(engine.generate_comic_script(NOTES))
    assert script["title"] == "Incident at Sector #1"
    assert (script["layout_type"], script["panel_count"]) == ("two-columns", 2)
    assert script["lines_wanted_next"] == settings.DEFAULT_LINES_WANTED
    assert script["panels"][0]["speech_balloons"][0]["character"] == "Agent Banjo"
