"""Speech waiting for a batch is bounded: a TV left on cannot grow RAM without limit."""
import logging

from server.audio.transcriber import Transcriber
from server.audio.vad import SpeechSegment
from server.config import settings

SECOND = b"\x01\x00" * 16000


def segment(timestamp: float, seconds: float = 1.0, fill: bytes = SECOND) -> SpeechSegment:
    return SpeechSegment(pcm_bytes=fill * int(seconds), timestamp=timestamp, duration_seconds=seconds)


def fill(transcriber: Transcriber, count: int) -> None:
    for i in range(count):
        transcriber.add_segment(segment(float(i)))


def test_oldest_segments_beyond_the_cap_are_dropped():
    transcriber = Transcriber(max_buffered_seconds=3)
    fill(transcriber, 5)
    assert transcriber.dropped_seconds == 2.0
    pcm, start = transcriber.take()
    assert len(pcm) == 3 * len(SECOND)
    assert start == 2.0  # the batch starts at the oldest segment still held


def test_a_single_segment_longer_than_the_cap_is_kept():
    transcriber = Transcriber(max_buffered_seconds=1)
    transcriber.add_segment(segment(7.0, seconds=4))
    assert transcriber.dropped_seconds == 0.0
    assert transcriber.take() == (SECOND * 4, 7.0)


def test_cap_zero_means_unlimited():
    transcriber = Transcriber(max_buffered_seconds=0)
    fill(transcriber, 50)
    assert transcriber.dropped_seconds == 0.0
    pcm, start = transcriber.take()
    assert (len(pcm), start) == (50 * len(SECOND), 0.0)


def test_default_cap_comes_from_settings_and_is_unlimited_by_default():
    transcriber = Transcriber()
    fill(transcriber, 20)
    assert transcriber.dropped_seconds == 0.0
    settings.MAX_BUFFERED_SPEECH_SECONDS = 5
    transcriber.add_segment(segment(20.0))
    assert transcriber.dropped_seconds == 16.0


def test_take_resets_the_dropped_counter():
    transcriber = Transcriber(max_buffered_seconds=2)
    fill(transcriber, 4)
    assert transcriber.dropped_seconds == 2.0
    transcriber.take()
    assert transcriber.dropped_seconds == 0.0
    assert transcriber.take() is None


def test_the_cap_counts_only_speech_held_since_the_last_take():
    transcriber = Transcriber(max_buffered_seconds=3)
    fill(transcriber, 3)
    transcriber.take()
    fill(transcriber, 3)  # the taken speech no longer counts against the cap
    assert transcriber.dropped_seconds == 0.0
    assert len(transcriber.take()[0]) == 3 * len(SECOND)


def test_dropping_is_logged_once_per_drain(caplog):
    transcriber = Transcriber(max_buffered_seconds=2)
    with caplog.at_level(logging.WARNING, logger="comack.transcriber"):
        fill(transcriber, 6)
        assert len(caplog.records) == 1
        assert "MAX_BUFFERED_SPEECH_SECONDS" in caplog.records[0].getMessage()
        transcriber.take()
        fill(transcriber, 6)
        assert len(caplog.records) == 2
