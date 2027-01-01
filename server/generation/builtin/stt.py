"""Built-in speech-to-text plugins.

The Whisper-backed ones take the model from `server.audio.transcriber._get_whisper_model`
at call time, so the loaded-model singleton and every existing patch of it are shared.
"""
import io
import logging
import random
from typing import Any

logger = logging.getLogger("comack.stt")

# The canned room chatter used when no speech model is available, by speech length.
SHORT_PHRASES = (
    "Wait, did you check the calendar?",
    "I thought the meeting was at three.",
    "Can you pass the mug?",
    "Look at what happened to the server.",
    "I'm pretty sure we left the lights on.",
    "What did they say about the deadline?",
)
MEDIUM_PHRASES = (
    "The coffee machine is making that weird sound again, maybe we should unplug it.",
    "I was looking at the metrics and the CPU usage spiked right around noon.",
    "We definitely need to order more groceries before tomorrow morning.",
    "If the package arrives, just leave it on the front porch table.",
)
LONG_PHRASES = (
    "I was talking to the team earlier and they mentioned the entire schedule is getting pushed back by two weeks because of that unexpected supply chain issue.",
    "Remember that strange noise outside last night? It turns out the neighbor's raccoon discovered the compost bin again.",
)


def _transcriber():
    from server.audio import transcriber
    return transcriber


def _reliable_text(model, pcm: bytes, sample_rate: int) -> str:
    """One Whisper decode, keeping only the segments that do not look hallucinated."""
    transcriber = _transcriber()
    wav_io = io.BytesIO(transcriber.pcm_to_wav_bytes(pcm, sample_rate))
    segments, _ = model.transcribe(wav_io, beam_size=2, language="en")
    kept, skipped = [], []
    for s in segments:
        why = transcriber.unreliable(s)
        if why:  # scores only: the text is never logged
            skipped.append(f"{why} (logprob {s.avg_logprob:.2f}, ratio {s.compression_ratio:.2f}, "
                           f"no-speech {s.no_speech_prob:.2f})")
        else:
            kept.append(s.text.strip())
    if skipped:
        transcriber.logger.info(f"Skipped {len(skipped)} of {len(skipped) + len(kept)} segments: {'; '.join(skipped)}")
    return " ".join(kept)


def _decode(model, pcm: bytes, sample_rate: int) -> str:
    """The text of this audio, tried again on the CPU when the GPU "auto" picked cannot run it.
    A failed decode is '' (skipped), never replaced by something else."""
    transcriber = _transcriber()
    try:
        try:
            return _reliable_text(model, pcm, sample_rate)
        except Exception as error:
            cpu_model = transcriber.fall_back_to_cpu(model, error)
            if cpu_model is None:
                raise
            return _reliable_text(cpu_model, pcm, sample_rate)
    except Exception as e:
        transcriber.logger.error(f"Error in faster-whisper transcription: {e}")
        return ""


class WhisperSTT:
    """faster-whisper or nothing: '' when the model cannot be loaded."""

    def transcribe(self, pcm: bytes, sample_rate: int = 16000) -> str:
        model = _transcriber()._get_whisper_model()
        return _decode(model, pcm, sample_rate) if model is not None else ""


class DemoSTT:
    """Hears nothing: returns a canned phrase whose length follows the speech duration."""

    def __init__(self, rng: random.Random | None = None):
        self._rng = rng or random

    def transcribe(self, pcm: bytes, sample_rate: int = 16000) -> str:
        seconds = len(pcm) / (2.0 * sample_rate)
        if seconds < 2.0:
            return self._rng.choice(SHORT_PHRASES)
        if seconds < 5.0:
            return self._rng.choice(MEDIUM_PHRASES)
        return self._rng.choice(LONG_PHRASES)


class AutoSTT:
    """Whisper when its model loads, else the canned phrases. `fabricating` is True once a
    transcription was made up that way, so callers can say so instead of hiding it;
    `will_fabricate()` answers the same question before anything is heard."""

    def __init__(self, fallback: DemoSTT | None = None):
        self._fallback = fallback or DemoSTT()
        self.fabricating = False

    def will_fabricate(self) -> bool:
        """Whether speech would be replaced by canned phrases. Blocking: loads the Whisper
        model if it is not loaded yet (the same load the first transcription would do)."""
        return _transcriber()._get_whisper_model() is None

    def transcribe(self, pcm: bytes, sample_rate: int = 16000) -> str:
        model = _transcriber()._get_whisper_model()
        if model is not None:
            self.fabricating = False
            return _decode(model, pcm, sample_rate)
        if not self.fabricating:
            self.fabricating = True
            logger.warning("No Whisper model could be loaded: speech is being replaced by canned "
                           "demo phrases, not transcribed. Set STT_BACKEND=whisper to hear nothing "
                           "instead, or install the local-inference extra.")
        return self._fallback.transcribe(pcm, sample_rate)


class NullSTT:
    """Speech to text switched off."""

    def transcribe(self, pcm: bytes, sample_rate: int = 16000) -> str:
        return ""


def _rng(seed: Any) -> random.Random | None:
    return None if seed in (None, "") else random.Random(str(seed))


def create_auto(settings: Any, seed: Any = None, **options: Any) -> AutoSTT:
    return AutoSTT(DemoSTT(_rng(seed)))


def create_whisper(settings: Any, **options: Any) -> WhisperSTT:
    return WhisperSTT()


def create_demo(settings: Any, seed: Any = None, **options: Any) -> DemoSTT:
    return DemoSTT(_rng(seed))


def create_none(settings: Any, **options: Any) -> NullSTT:
    return NullSTT()
