"""Intake: the privacy gate between heard speech and everything that stores or emits it."""
import asyncio
import threading

from server.application.intake import Intake

from fakes import FakeMiner, FakeNotes, RecordingEvents

RAW = "Call Margaret Holloway on 555-867-5309 about the boiler."
SECRETS = ("Margaret", "Holloway", "555-867-5309", "5309")


def scramble(text):
    """Stand-in scrambler: hides every secret the test plants."""
    for secret in SECRETS:
        text = text.replace(secret, "XXXX")
    return text


def make(miner=None, scramble_fn=scramble):
    notes, events = FakeNotes(), RecordingEvents()
    miner = miner or FakeMiner()
    return Intake(scramble=scramble_fn, miner=miner, notes=notes, events=events), miner, notes, events


def test_raw_text_never_reaches_miner_store_or_events():
    intake, miner, notes, events = make()

    asyncio.run(intake.ingest_text(RAW, 100.0, 4.5, "studio"))

    assert miner.seen == [scramble(RAW)]
    seen_downstream = repr(miner.seen) + repr(notes.rows) + repr(events.events)
    for secret in SECRETS:
        assert secret not in seen_downstream
    assert notes.rows  # something was stored: the assertion above is not vacuous


def test_rows_saved_with_device_and_NEW_TRANSCRIPT_event_shape():
    intake, miner, notes, events = make(miner=FakeMiner(rows=["a teapot sulks", "the cat files taxes"]))

    ids = asyncio.run(intake.ingest_scrambled("scrambled words", 100.0, 4.5, "studio"))

    assert miner.seen == ["scrambled words"]
    assert [(r["id"], r["timestamp"], r["duration_seconds"], r["scrambled_text"], r["device_id"]) for r in notes.rows] == [
        (ids[0], 100.0, 4.5, "a teapot sulks", "studio"),
        (ids[1], 100.0, 4.5, "the cat files taxes", "studio"),
    ]
    assert events.events == [
        {"event": "NEW_TRANSCRIPT", "transcript": {
            "id": ids[0], "timestamp": 100.0, "duration_seconds": 4.5, "scrambled_text": "a teapot sulks",
            "device_id": "studio"}},
        {"event": "NEW_TRANSCRIPT", "transcript": {
            "id": ids[1], "timestamp": 100.0, "duration_seconds": 4.5, "scrambled_text": "the cat files taxes",
            "device_id": "studio"}},
    ]


def test_ingest_text_returns_the_stored_ids():
    intake, _, notes, _ = make(miner=FakeMiner(rows=["one", "two"]))

    ids = asyncio.run(intake.ingest_text(RAW, 100.0, 4.5, "studio"))

    assert ids == [r["id"] for r in notes.rows] and len(ids) == 2


def test_empty_mining_result_stores_nothing():
    intake, _, notes, events = make(miner=FakeMiner(rows=[]))

    assert asyncio.run(intake.ingest_scrambled("scrambled words", 100.0, 4.5, "studio")) == []
    assert notes.rows == []
    assert events.events == []


def test_scrambling_runs_off_the_event_loop():
    threads = []

    def recording_scramble(text):
        threads.append(threading.get_ident())
        return scramble(text)

    intake, _, _, _ = make(scramble_fn=recording_scramble)
    asyncio.run(intake.ingest_text(RAW, 100.0, 4.5, "studio"))

    assert threads and threads[0] != threading.get_ident()
