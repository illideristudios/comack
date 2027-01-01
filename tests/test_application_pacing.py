"""Pacing policy: when a comic is due and how many room notes the next issue consumes."""
import pytest

from server.application import pacing
from server.application.pacing import LinesWanted, comic_due, lines_wanted_key

from fakes import FakeState

MIN, MAX = 15, 120


@pytest.mark.parametrize("since_s, have, wanted, due", [
    (MAX * 60, 0, 8, True),            # the max gap forces an issue with no notes at all
    (MAX * 60 + 1, 0, 8, True),
    (MIN * 60 - 1, 99, 8, False),      # the min gap blocks however many notes are waiting
    (0, 99, 8, False),
    (MIN * 60, 8, 8, True),            # enough notes once the min gap has passed
    (MIN * 60, 9, 8, True),
    (MIN * 60, 7, 8, False),           # not enough notes yet
    (MAX * 60 - 1, 0, 8, False),
])
def test_comic_due_table(since_s, have, wanted, due):
    assert comic_due(since_s, have, wanted, min_minutes=MIN, max_minutes=MAX) is due


def test_comic_due_matches_main_comic_due(monkeypatch):
    from server import main

    monkeypatch.setattr(main.settings, "COMIC_MIN_MINUTES", MIN)
    monkeypatch.setattr(main.settings, "COMIC_MAX_MINUTES", MAX)
    for since_s in (0, MIN * 60 - 1, MIN * 60, MAX * 60 - 1, MAX * 60):
        for have in (0, 7, 8, 30):
            assert comic_due(since_s, have, 8, min_minutes=MIN, max_minutes=MAX) == main.comic_due(since_s, have, 8)


def test_lines_wanted_key():
    assert lines_wanted_key("studio") == "lines_wanted:studio"


@pytest.mark.parametrize("raw", [None, "", "abc", "0", "1", "8", "30", "31", "-4", "12.5", " 7 "])
@pytest.mark.parametrize("default", [8, 0, 99])
def test_parse_lines_wanted_matches_transcript_batch(raw, default):
    from server.story import transcript_batch

    assert pacing.parse_lines_wanted(raw, default) == transcript_batch.parse_lines_wanted(raw, default)


@pytest.mark.parametrize("wanted", [-1, 0, 1, 3, 30, 99])
def test_select_batch_matches_transcript_batch(wanted):
    from server.story import transcript_batch

    rows = [{"id": i} for i in range(40)]
    assert pacing.select_batch(rows, wanted) == transcript_batch.select_transcript_batch(rows, wanted)


@pytest.mark.parametrize("script", [
    {"lines_wanted_next": 12}, {"lines_wanted_next": "5"}, {"lines_wanted_next": 0},
    {"lines_wanted_next": 99}, {"lines_wanted_next": None}, {"lines_wanted_next": "lots"}, {},
])
def test_next_lines_wanted_matches_narrative_engine(script, monkeypatch):
    from server.story import narrative_engine

    monkeypatch.setattr(narrative_engine.settings, "DEFAULT_LINES_WANTED", 8)
    assert pacing.next_lines_wanted(script, 8) == narrative_engine.lines_wanted(script)


def test_lines_wanted_defaults_then_round_trips_per_device():
    state = FakeState()
    wanted = LinesWanted(state, default=8)

    assert wanted.get("studio") == 8
    wanted.set("studio", 12)

    assert state.values == {"lines_wanted:studio": "12"}
    assert wanted.get("studio") == 12
    assert wanted.get("kitchen") == 8


def test_lines_wanted_clamps_garbage_in_state():
    state = FakeState({"lines_wanted:studio": "999", "lines_wanted:kitchen": "soon"})
    wanted = LinesWanted(state, default=8)

    assert wanted.get("studio") == 30
    assert wanted.get("kitchen") == 8
