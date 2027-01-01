"""ComicPipeline: one comic for one device, exercised with in-memory fakes only."""
import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from server.application.comic_pipeline import ComicPipeline

from fakes import (
    FakeComics,
    FakeNotes,
    FakePublisher,
    FakeRenderer,
    FakeScriptSource,
    FakeState,
    RecordingEvents,
)

NOW = 1_700_000_000.0
SCRIPT = {
    "issue_number": 7,
    "series_issue": 3,
    "arc_id": 2,
    "title": "The Kettle Rebellion",
    "layout_type": "three_strip",
    "panel_count": 3,
    "lines_wanted_next": 5,
    "panels": [{"scene_description": "a kettle"}],
}


class Rig:
    """A pipeline wired to fakes, with every collaborator exposed for assertions."""

    def __init__(self, script=None, renderer=None, default_lines_wanted=8):
        self.notes = FakeNotes()
        self.comics = FakeComics()
        self.state = FakeState()
        self.scripts = {}
        self.script = dict(SCRIPT if script is None else script)
        self.renderer = renderer or FakeRenderer()
        self.publishers = {}
        self.events = RecordingEvents()
        self.pipeline = ComicPipeline(
            notes=self.notes, comics=self.comics, state=self.state,
            script_for=self.script_for, renderer=self.renderer,
            publisher_for=self.publisher_for, events=self.events,
            default_lines_wanted=default_lines_wanted, clock=lambda: NOW,
        )

    def script_for(self, device_id):
        return self.scripts.setdefault(device_id, FakeScriptSource(self.script))

    def publisher_for(self, device_id):
        return self.publishers.setdefault(device_id, FakePublisher(device_id))

    def add_notes(self, count, device_id="studio"):
        return [self.notes.save_transcript(float(i), 1.0, f"note {i}", device_id) for i in range(count)]

    def generate(self, device_id="studio"):
        return asyncio.run(self.pipeline.generate(device_id))


def test_record_has_exact_keys_and_values_of_todays_cycle():
    rig = Rig()
    rig.add_notes(2)

    record = rig.generate("studio")

    assert record == {
        "id": rig.comics.comics[0]["id"],
        "issue_number": 7,
        "series_issue": 3,
        "device_id": "studio",
        "title": "The Kettle Rebellion",
        "layout_type": "three_strip",
        "panel_count": 3,
        "created_at": NOW,
        "status": "STEALTH_HOLD",
        "script": rig.script,
        "png_url": "/api/comics/7/png",
        "bin_url": "/api/comics/7/bin",
    }
    assert list(record) == [
        "id", "issue_number", "series_issue", "device_id", "title", "layout_type", "panel_count",
        "created_at", "status", "script", "png_url", "bin_url",
    ]


def test_comic_is_saved_with_script_fields_and_rendered_paths():
    rig = Rig(renderer=FakeRenderer(png_path=Path("/out/7.png"), bin_path=Path("/out/7.bin")))

    rig.generate("studio")

    assert rig.renderer.scripts == [rig.script]
    saved = rig.comics.comics[0]
    assert {k: saved[k] for k in ("issue_number", "arc_id", "title", "layout_type", "panel_count",
                                  "script_json", "image_path", "bin_path")} == {
        "issue_number": 7, "arc_id": 2, "title": "The Kettle Rebellion", "layout_type": "three_strip",
        "panel_count": 3, "script_json": rig.script, "image_path": "/out/7.png", "bin_path": "/out/7.bin",
    }


def test_only_consumed_notes_are_marked_used():
    rig = Rig(default_lines_wanted=3)
    ids = rig.add_notes(5)
    other = rig.add_notes(2, device_id="kitchen")

    record = rig.generate("studio")

    assert rig.notes.used == {note_id: record["id"] for note_id in ids[:3]}
    assert [n["id"] for n in rig.notes.get_unprocessed_transcripts("studio")] == ids[3:]
    assert [n["id"] for n in rig.notes.get_unprocessed_transcripts("kitchen")] == other
    assert [n["id"] for n in rig.scripts["studio"].batches[0]] == ids[:3]


def test_no_notes_still_makes_a_comic_and_marks_nothing():
    rig = Rig()

    rig.generate("studio")

    assert rig.scripts["studio"].batches == [[]]
    assert rig.notes.mark_calls == []
    assert len(rig.comics.comics) == 1


def test_lines_wanted_next_is_stored_under_device_key():
    rig = Rig()

    rig.generate("studio")

    assert rig.state.values == {"lines_wanted:studio": "5"}


@pytest.mark.parametrize("requested, stored", [(99, "30"), (0, "1"), ("nonsense", "6"), (None, "6")])
def test_lines_wanted_next_is_clamped_or_defaulted(requested, stored):
    rig = Rig(script={**SCRIPT, "lines_wanted_next": requested}, default_lines_wanted=6)

    rig.generate("studio")

    assert rig.state.values["lines_wanted:studio"] == stored


def test_batch_honours_stored_lines_wanted():
    rig = Rig(default_lines_wanted=8)
    rig.state.set_state("lines_wanted:studio", "2")
    rig.state.set_state("lines_wanted:kitchen", "4")
    ids = rig.add_notes(6)

    rig.generate("studio")

    assert [n["id"] for n in rig.scripts["studio"].batches[0]] == ids[:2]


def test_comic_is_queued_on_that_devices_publisher_and_NEW_COMIC_QUEUED_emitted_with_status():
    rig = Rig()

    record = rig.generate("studio")

    assert list(rig.publishers) == ["studio"]
    publisher = rig.publishers["studio"]
    assert publisher.queued == [record]
    assert rig.events.events == [{"event": "NEW_COMIC_QUEUED", "comic": record, "status": publisher.get_status()}]
    assert rig.events.events[0]["status"]["pending_issue_number"] == 7


def test_render_failure_saves_nothing_and_consumes_no_notes():
    rig = Rig(renderer=FakeRenderer(error=RuntimeError("no VRAM")))
    ids = rig.add_notes(3)

    with pytest.raises(RuntimeError, match="no VRAM"):
        rig.generate("studio")

    assert rig.comics.comics == []
    assert rig.notes.used == {}
    assert [n["id"] for n in rig.notes.get_unprocessed_transcripts("studio")] == ids
    assert rig.state.values == {}
    assert rig.publishers == {}
    assert rig.events.events == []


def test_rendering_runs_off_the_event_loop():
    import threading

    rig = Rig()
    rig.generate("studio")

    assert rig.renderer.threads and rig.renderer.threads[0] != threading.get_ident()


def test_application_layer_imports_no_fastapi_main_or_config():
    """The use cases and their fakes must load without the web app or real settings."""
    code = (
        "import sys; sys.path.insert(0, 'tests');"
        "import server.application.ports, server.application.pacing, server.application.comic_pipeline,"
        " server.application.intake, server.application.demo, fakes;"
        "bad = [m for m in ('fastapi', 'server.main', 'server.config', 'server.storage', 'server.generation')"
        " if m in sys.modules];"
        "assert not bad, bad"
    )
    root = Path(__file__).resolve().parent.parent
    result = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
