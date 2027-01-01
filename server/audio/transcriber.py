"""
Audio Transcriber with differential privacy word scrambling.
- TriggerListener: rolling few-second Whisper checks for trigger phrases, text dropped at once.
- Transcriber: speech buffered in memory, transcribed and scrambled in batches every few minutes.
Nothing is stored here: the scrambled text goes to the miner (see privacy/thematic_miner.py).
"""
import io
import re
import wave
import time
import asyncio
import logging
import threading
from collections import deque
from typing import TYPE_CHECKING, Callable, Deque, Optional, Tuple
from server.audio.vad import SpeechSegment
from server.privacy.pos_scrambler import scramble_text
from server.config import settings

if TYPE_CHECKING:
    from server.generation.ports import SpeechToText

logger = logging.getLogger("comack.transcriber")

_BYTES_PER_SECOND = 32000.0  # 16 kHz, 16-bit mono

# Global reference to faster_whisper model if loaded
_whisper_model = None
_model_failed = False
_auto_gpu = False  # the loaded model is on a GPU that WHISPER_DEVICE=auto picked
_model_lock = threading.Lock()  # trigger checks and batches load it from different threads


# WHISPER_DEVICE -> the (device, compute_type) CTranslate2 is asked for.
_CUDA, _CPU = ("cuda", "float16"), ("cpu", "int8")
_WHISPER_DEVICES = {"cuda": _CUDA, "cpu": _CPU}


def _cuda_available() -> bool:
    """Whether CTranslate2 reports a CUDA device. Probed only when asked (importing this module
    never imports ctranslate2); no ctranslate2, or a probe that fails, means no."""
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def resolve_whisper_device(setting: str) -> Tuple[str, str]:
    """(device, compute_type) for a WHISPER_DEVICE setting. "auto" is the GPU in half precision
    when CTranslate2 reports one, else int8 on the CPU; anything unrecognised means CPU."""
    name = str(setting).strip().lower()
    if name == "auto":
        return _CUDA if _cuda_available() else _CPU
    return _WHISPER_DEVICES.get(name, _CPU)


def _load_model(device: str, compute_type: str):
    from faster_whisper import WhisperModel
    # 2 workers: a trigger check never waits behind a multi-minute batch.
    return WhisperModel(settings.WHISPER_MODEL_SIZE, device=device,
                        compute_type=compute_type, num_workers=2)


def _get_whisper_model():
    global _whisper_model, _model_failed, _auto_gpu
    with _model_lock:
        if _whisper_model is not None or _model_failed:
            return _whisper_model
        try:
            import faster_whisper  # noqa: F401 - absent: say so before looking for a GPU
            device, compute_type = resolve_whisper_device(settings.WHISPER_DEVICE)
            logger.info(f"Loading faster-whisper model: {settings.WHISPER_MODEL_SIZE} with "
                        f"WHISPER_DEVICE={settings.WHISPER_DEVICE} (device={device}, compute_type={compute_type})")
            auto_gpu = device != "cpu" and str(settings.WHISPER_DEVICE).strip().lower() == "auto"
            try:
                _whisper_model = _load_model(device, compute_type)
                _auto_gpu = auto_gpu
            except Exception as e:
                # A GPU that "auto" picked but cannot load (no fast float16) gives way to the
                # CPU; an explicit cuda fails as asked. Missing CUDA libraries often show only
                # at the first transcription: see fall_back_to_cpu.
                if not auto_gpu:
                    raise
                logger.warning(f"faster-whisper did not load on the GPU ({e}); "
                               f"WHISPER_DEVICE=auto is using the CPU instead.")
                _whisper_model = _load_model(*_CPU)
                _auto_gpu = False
            logger.info("faster-whisper model loaded successfully.")
        except Exception as e:
            # What happens to speech now is the selected stage's to say (server/generation/builtin/stt.py).
            logger.warning(f"Could not load faster-whisper: {e}. No Whisper model is available to this server.")
            _model_failed = True
            _whisper_model = None
        return _whisper_model


def fall_back_to_cpu(failed_model, error: Exception):
    """`failed_model` loaded but could not transcribe. The model to try the same audio on
    instead: a CPU one when WHISPER_DEVICE=auto had picked the GPU (loaded once, and used from
    now on), else None."""
    global _whisper_model, _model_failed, _auto_gpu
    with _model_lock:
        if _whisper_model is not failed_model:  # another thread's audio met the same failure first
            return _whisper_model
        if not _auto_gpu:
            return None
        logger.warning(f"faster-whisper cannot transcribe on the GPU ({error}); "
                       f"WHISPER_DEVICE=auto is using the CPU instead.")
        _auto_gpu = False
        try:
            _whisper_model = _load_model(*_CPU)
        except Exception as e:
            logger.warning(f"Could not load faster-whisper on the CPU: {e}. "
                           f"No Whisper model is available to this server.")
            _model_failed = True
            _whisper_model = None
        return _whisper_model


def pcm_to_wav_bytes(pcm_data: bytes, sample_rate: int = 16000) -> bytes:
    """Wrap raw 16-bit mono PCM into standard WAV bytes."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_data)
    return buf.getvalue()


def unreliable(segment) -> Optional[str]:
    """Why a Whisper segment looks hallucinated, or None if it's fine. Whisper's own two checks:
    repetitive text, or probably-not-speech that it's also unsure of. Low confidence alone is
    kept: faster-whisper already re-decodes those at higher temperatures."""
    if segment.compression_ratio > settings.WHISPER_MAX_COMPRESSION:
        return "repetitive"
    if segment.no_speech_prob > settings.WHISPER_MAX_NO_SPEECH and segment.avg_logprob < settings.WHISPER_MIN_AVG_LOGPROB:
        return "not speech"
    return None


def find_trigger(text: str) -> Optional[str]:
    """Whisper punctuates freely ("Alpha-Protocol."), so compare on lowercase words only."""
    words = " " + " ".join(re.findall(r"[a-z0-9']+", text.lower())) + " "
    return next((p for p in settings.SECRET_PHRASES if f" {p} " in words), None)


class TriggerListener:
    """Transcribes the last 12 seconds of live audio every 10 seconds (the overlap catches a phrase
    straddling two checks), only to spot trigger phrases. The window's text is checked and dropped
    at once; nothing is kept."""

    def __init__(self, transcribe: Callable[[bytes], str], on_trigger: Callable[[str], None],
                 sample_rate: int = 16000, window_s: float = 12.0, every_s: float = 10.0,
                 cooldown_s: float = 15.0):
        self._transcribe = transcribe
        self._on_trigger = on_trigger
        self._window = bytearray()
        self._max_bytes = int(window_s * sample_rate) * 2
        self._every_bytes = int(every_s * sample_rate) * 2
        self._cooldown_s = cooldown_s  # overlapping windows hear the phrase twice
        self._fresh = 0
        self._heard_speech = False
        self._busy = False
        self._quiet_until = 0.0

    def feed(self, pcm: bytes, is_speech: bool):
        """Per audio chunk, on the event loop. The check itself runs in a worker thread."""
        self._window += pcm
        del self._window[:-self._max_bytes]
        self._fresh += len(pcm)
        self._heard_speech |= is_speech
        if self._fresh < self._every_bytes or self._busy:
            return
        heard, self._fresh, self._heard_speech = self._heard_speech, 0, False
        # No phrases to listen for: the window keeps rolling, but nothing is decoded.
        if heard and settings.SECRET_PHRASES and time.time() >= self._quiet_until:
            self._busy = True
            loop = asyncio.get_running_loop()
            loop.run_in_executor(None, self._check, bytes(self._window), loop)

    def _check(self, pcm: bytes, loop: asyncio.AbstractEventLoop):
        try:
            phrase = find_trigger(self._transcribe(pcm))
            if phrase:
                self._quiet_until = time.time() + self._cooldown_s
                logger.warning("🚨 Secret trigger phrase detected in speech!")
                loop.call_soon_threadsafe(self._on_trigger, phrase)
        except Exception as e:
            logger.error(f"Trigger check failed: {e}")
        finally:
            self._busy = False


class Transcriber:
    """Speech is buffered in memory and transcribed in one batch every few minutes.

    `stt` is the SpeechToText to use; None means the configured default, looked up per call.
    `max_buffered_seconds` caps the speech held between takes (0 = unlimited); None means
    settings.MAX_BUFFERED_SPEECH_SECONDS, read per segment.
    """

    def __init__(self, stt: Optional["SpeechToText"] = None, max_buffered_seconds: Optional[float] = None):
        self._stt = stt
        self._max_buffered_seconds = max_buffered_seconds
        self._segments: Deque[Tuple[bytes, float]] = deque()  # (pcm, timestamp), oldest first
        self._buffered_bytes = 0
        self.dropped_seconds = 0.0  # speech discarded by the cap since the last take
        self.dropped_seconds_total = 0.0  # ...and since this lane was created

    def add_segment(self, segment: SpeechSegment):
        self._segments.append((segment.pcm_bytes, segment.timestamp))
        self._buffered_bytes += len(segment.pcm_bytes)
        self._drop_beyond_cap()

    def take(self) -> Optional[Tuple[bytes, float]]:
        """Hand over (and forget) all speech heard since the last take. Call on the event loop."""
        segments, self._segments = self._segments, deque()
        self._buffered_bytes, self.dropped_seconds = 0, 0.0
        pcm = b"".join(chunk for chunk, _ in segments)
        return (pcm, segments[0][1]) if pcm else None

    def transcribe_batch(self, pcm: bytes, start: float) -> Optional[Tuple[str, float, float]]:
        """Blocking. Returns (scrambled text, start timestamp, seconds of speech)."""
        duration = len(pcm) / _BYTES_PER_SECOND
        raw_text = self._transcribe(pcm)
        del pcm
        if not raw_text or not raw_text.strip():
            return None
        # First scramble pass. This scrambled transcript lives in memory only and is NEVER
        # stored; the miner turns it into the rows that are.
        scrambled = scramble_text(raw_text.strip(), settings.POS_SCRAMBLE_RATE)
        del raw_text
        return scrambled, start, duration

    def transcribe(self, pcm: bytes) -> str:
        """Blocking. The raw text of this audio, '' when nothing was heard."""
        return self._speech_to_text().transcribe(pcm)

    def _transcribe(self, pcm_bytes: bytes) -> str:
        """The former name of transcribe(); batches go through it, so it can be replaced."""
        return self.transcribe(pcm_bytes)

    def _speech_to_text(self) -> "SpeechToText":
        if self._stt is not None:
            return self._stt
        from server.generation import runtime
        return runtime.stages().stt

    def _cap_bytes(self) -> float:
        cap = self._max_buffered_seconds
        if cap is None:
            cap = getattr(settings, "MAX_BUFFERED_SPEECH_SECONDS", 0)
        return (cap or 0) * _BYTES_PER_SECOND

    def _drop_beyond_cap(self):
        """Forget the oldest segments over the cap; the newest one is always kept."""
        cap = self._cap_bytes()
        if cap <= 0:
            return
        first_drop = self.dropped_seconds == 0
        while self._buffered_bytes > cap and len(self._segments) > 1:
            pcm, _ = self._segments.popleft()
            self._buffered_bytes -= len(pcm)
            self.dropped_seconds += len(pcm) / _BYTES_PER_SECOND
            self.dropped_seconds_total += len(pcm) / _BYTES_PER_SECOND
        if first_drop and self.dropped_seconds:
            logger.warning(f"Buffered speech passed MAX_BUFFERED_SPEECH_SECONDS "
                           f"({cap / _BYTES_PER_SECOND:g}s): dropping the oldest audio until the next batch.")
