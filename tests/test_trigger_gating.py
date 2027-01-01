"""No trigger phrases configured -> the trigger listener never spends a Whisper decode."""
import asyncio
import unittest
from unittest.mock import patch

from server.audio.transcriber import TriggerListener
from server.config import settings

CHUNK = b"\x00" * 3200  # 100ms of 16kHz 16-bit audio


def listen(seconds: float, phrases, text: str = "initiate alpha protocol"):
    """Feed `seconds` of speech to a listener; returns (windows transcribed, phrases fired)."""
    windows, fired = [], []

    def transcribe(pcm):
        windows.append(len(pcm))
        return text

    async def run():
        listener = TriggerListener(transcribe, fired.append, every_s=1.0, window_s=2.0)
        for _ in range(int(seconds * 10)):
            listener.feed(CHUNK, True)
            await asyncio.sleep(0.01)  # let worker checks finish
        await asyncio.sleep(0.1)
        return listener

    with patch.object(settings, "SECRET_PHRASES", phrases):
        listener = asyncio.run(run())
    return windows, fired, listener


class TestTriggerGating(unittest.TestCase):
    def test_no_phrases_means_no_transcription_even_after_speech(self):
        windows, fired, listener = listen(4.0, [])
        self.assertEqual(windows, [])
        self.assertEqual(fired, [])
        self.assertFalse(listener._busy)

    def test_a_configured_phrase_is_still_checked_and_fires(self):
        windows, fired, _ = listen(4.0, ["alpha protocol"])
        self.assertEqual(windows[0], 32000)   # first check at 1s saw a 1s window
        self.assertEqual(fired, ["alpha protocol"])

    def test_the_window_keeps_rolling_so_a_phrase_added_later_is_heard(self):
        windows, fired = [], []

        def transcribe(pcm):
            windows.append(len(pcm))
            return "open sesame"

        async def run():
            listener = TriggerListener(transcribe, fired.append, every_s=1.0, window_s=2.0)
            with patch.object(settings, "SECRET_PHRASES", []):
                for _ in range(30):
                    listener.feed(CHUNK, True)
            with patch.object(settings, "SECRET_PHRASES", ["open sesame"]):
                for _ in range(10):
                    listener.feed(CHUNK, True)
                    await asyncio.sleep(0.01)
                await asyncio.sleep(0.1)

        asyncio.run(run())
        self.assertEqual(windows, [64000])   # the full 2s window, buffered while no phrase was set
        self.assertEqual(fired, ["open sesame"])


if __name__ == "__main__":
    unittest.main()
