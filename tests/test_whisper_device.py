"""WHISPER_DEVICE reaches CTranslate2 as configured: 'auto' must not silently mean CPU."""
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from server.audio import transcriber
from server.audio.transcriber import resolve_whisper_device
from server.config import settings


class TestResolveWhisperDevice(unittest.TestCase):
    def test_auto_is_passed_through_for_ctranslate2_to_decide(self):
        self.assertEqual(resolve_whisper_device("auto"), ("auto", "default"))

    def test_cuda_uses_half_precision(self):
        self.assertEqual(resolve_whisper_device("cuda"), ("cuda", "float16"))

    def test_cpu_uses_int8(self):
        self.assertEqual(resolve_whisper_device("cpu"), ("cpu", "int8"))

    def test_spelling_is_forgiven_and_unknown_devices_fall_back_to_cpu(self):
        self.assertEqual(resolve_whisper_device(" CUDA "), ("cuda", "float16"))
        self.assertEqual(resolve_whisper_device("Auto"), ("auto", "default"))
        self.assertEqual(resolve_whisper_device("mps"), ("cpu", "int8"))


class TestModelLoading(unittest.TestCase):
    def load_with(self, device: str):
        """Load the model against a fake faster_whisper; returns the WhisperModel calls made."""
        calls = []

        def whisper_model(size, **kwargs):
            calls.append((size, kwargs))
            return SimpleNamespace(size=size)

        fake = SimpleNamespace(WhisperModel=whisper_model)
        with patch.dict(sys.modules, {"faster_whisper": fake}), \
                patch.object(transcriber, "_whisper_model", None), \
                patch.object(transcriber, "_model_failed", False), \
                patch.object(settings, "WHISPER_DEVICE", device), \
                patch.object(settings, "WHISPER_MODEL_SIZE", "tiny.en"), \
                self.assertLogs("comack.transcriber", level="INFO") as logs:
            model = transcriber._get_whisper_model()
            self.assertIs(transcriber._get_whisper_model(), model)  # loaded once
        return calls, logs.output

    def test_auto_device_is_passed_to_whisper_and_logged(self):
        calls, logs = self.load_with("auto")
        self.assertEqual(calls, [("tiny.en", {"device": "auto", "compute_type": "default", "num_workers": 2})])
        self.assertIn("WHISPER_DEVICE=auto", logs[0])
        self.assertIn("tiny.en", logs[0])

    def test_cuda_and_cpu_keep_their_compute_types(self):
        for device, compute_type in (("cuda", "float16"), ("cpu", "int8")):
            with self.subTest(device=device):
                calls, logs = self.load_with(device)
                self.assertEqual(calls[0][1]["device"], device)
                self.assertEqual(calls[0][1]["compute_type"], compute_type)
                self.assertIn(f"WHISPER_DEVICE={device}", logs[0])


if __name__ == "__main__":
    unittest.main()
