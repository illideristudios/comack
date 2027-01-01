"""Demo seed: a canned, invented transcript fed through the same privacy gate as real speech."""
import asyncio

from server.application.demo import DEMO_TRANSCRIPT, seed_demo_notes
from server.application.intake import Intake

from fakes import FakeComics, FakeMiner, FakeNotes, RecordingEvents

NOW = 1_700_000_000.0


def make():
    notes, miner, scrambled = FakeNotes(), FakeMiner(), []

    def scramble(text):
        scrambled.append(text)
        return text.upper()

    return Intake(scramble=scramble, miner=miner, notes=notes, events=RecordingEvents()), notes, miner, scrambled


def test_demo_transcript_is_about_a_dozen_lines():
    assert 10 <= len(DEMO_TRANSCRIPT) <= 16
    assert all(isinstance(line, str) and line.strip() for line in DEMO_TRANSCRIPT)
    assert len(set(DEMO_TRANSCRIPT)) == len(DEMO_TRANSCRIPT)


def test_seed_demo_notes_stores_rows_through_intake():
    intake, notes, miner, scrambled = make()

    ids = asyncio.run(seed_demo_notes(intake, "studio", has_content=lambda: False, clock=lambda: NOW))

    assert scrambled == list(DEMO_TRANSCRIPT)  # every line went through the scrambler
    assert miner.seen == [line.upper() for line in DEMO_TRANSCRIPT]
    assert [r["scrambled_text"] for r in notes.rows] == [line.upper() for line in DEMO_TRANSCRIPT]
    assert ids == [r["id"] for r in notes.rows]
    assert {r["device_id"] for r in notes.rows} == {"studio"}
    timestamps = [r["timestamp"] for r in notes.rows]
    assert timestamps == sorted(timestamps) and len(set(timestamps)) == len(timestamps)  # oldest-first order holds
    assert max(timestamps) <= NOW


def test_seed_is_skipped_when_notes_or_comics_already_exist():
    for existing in ("notes", "comics"):
        intake, notes, miner, scrambled = make()
        comics = FakeComics()
        if existing == "notes":
            notes.save_transcript(1.0, 1.0, "already here", "studio")
        else:
            comics.save_comic(issue_number=1, arc_id=None, title="t", layout_type="l", panel_count=1,
                              script_json={}, image_path="p", bin_path="b")
        before = list(notes.rows)

        ids = asyncio.run(seed_demo_notes(
            intake, "studio", has_content=lambda: bool(notes.rows or comics.comics), clock=lambda: NOW))

        assert ids == []
        assert notes.rows == before
        assert scrambled == [] and miner.seen == []


def test_seed_defaults_to_seeding_when_no_content_check_is_given():
    intake, notes, _, _ = make()

    asyncio.run(seed_demo_notes(intake, "studio"))

    assert len(notes.rows) == len(DEMO_TRANSCRIPT)
