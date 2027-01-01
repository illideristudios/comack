"""No trigger phrases configured -> the trigger listener never spends a Whisper decode."""
import asyncio
import unittest
from unittest.mock import patch

from server.audio.transcriber import TriggerListener
from server.config import settings

CHUNK = b"\x00" * 3200  # 100ms of 16kHz 16-bit audio


class Heard:
    """A listener on 1s checks over a 2s window, recording what it transcribes and fires."""

    def __init__(self, text: str):
        self.windows, self.fired = [], []
        self._text = text
        self.listener = TriggerListener(self._transcribe, self.fired.append, every_s=1.0, window_s=2.0)

    def _transcribe(self, pcm: bytes) -> str:
        self.windows.append(len(pcm))
        return self._text

    async def feed(self, seconds: float) -> None:
        """Feed speech, waiting out every check it starts (no timed sleeps)."""
        for _ in range(int(seconds * 10)):
            self.listener.feed(CHUNK, True)
            while self.listener._busy:   # the worker thread clears it when the check is done
                await asyncio.sleep(0)
        await asyncio.sleep(0)           # run the on_trigger call the worker scheduled


class TestTriggerGating(unittest.TestCase):
    def test_no_phrases_means_no_transcription_even_after_speech(self):
        async def run():
            heard = Heard("initiate alpha protocol")
            with patch.object(settings, "SECRET_PHRASES", []):
                await heard.feed(4.0)
            return heard

        heard = asyncio.run(run())
        self.assertEqual(heard.windows, [])
        self.assertEqual(heard.fired, [])

    def test_a_configured_phrase_is_still_checked_and_fires(self):
        async def run():
            heard = Heard("initiate alpha protocol")
            with patch.object(settings, "SECRET_PHRASES", ["alpha protocol"]):
                await heard.feed(4.0)
            return heard

        heard = asyncio.run(run())
        self.assertEqual(heard.windows, [32000])   # the check at 1s saw a 1s window, then cooldown
        self.assertEqual(heard.fired, ["alpha protocol"])

    def test_the_window_keeps_rolling_so_a_phrase_added_later_is_heard(self):
        async def run():
            heard = Heard("open sesame")
            with patch.object(settings, "SECRET_PHRASES", []):
                await heard.feed(3.0)
            with patch.object(settings, "SECRET_PHRASES", ["open sesame"]):
                await heard.feed(1.0)
            return heard

        heard = asyncio.run(run())
        self.assertEqual(heard.windows, [64000])   # the full 2s window, buffered while no phrase was set
        self.assertEqual(heard.fired, ["open sesame"])


if __name__ == "__main__":
    unittest.main()
