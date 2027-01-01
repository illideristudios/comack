"""WHISPER_DEVICE reaches CTranslate2 as configured: 'auto' means the GPU when CTranslate2
reports one and the previous (cpu, int8) otherwise, never a slower float32 CPU load."""
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

from server.audio import transcriber
from server.audio.transcriber import resolve_whisper_device
from server.config import settings
from server.generation.builtin.stt import AutoSTT


class TestResolveWhisperDevice(unittest.TestCase):
    def test_auto_picks_cuda_half_precision_when_ctranslate2_reports_a_gpu(self):
        with patch.object(transcriber, "_cuda_available", return_value=True):
            self.assertEqual(resolve_whisper_device("auto"), ("cuda", "float16"))

    def test_auto_keeps_int8_on_a_cpu_only_host(self):
        with patch.object(transcriber, "_cuda_available", return_value=False):
            self.assertEqual(resolve_whisper_device("auto"), ("cpu", "int8"))

    def test_explicit_devices_never_probe_for_a_gpu(self):
        with patch.object(transcriber, "_cuda_available", side_effect=AssertionError("probed")):
            self.assertEqual(resolve_whisper_device("cuda"), ("cuda", "float16"))
            self.assertEqual(resolve_whisper_device("cpu"), ("cpu", "int8"))
            self.assertEqual(resolve_whisper_device("mps"), ("cpu", "int8"))

    def test_cuda_uses_half_precision(self):
        self.assertEqual(resolve_whisper_device("cuda"), ("cuda", "float16"))

    def test_cpu_uses_int8(self):
        self.assertEqual(resolve_whisper_device("cpu"), ("cpu", "int8"))

    def test_spelling_is_forgiven_and_unknown_devices_fall_back_to_cpu(self):
        self.assertEqual(resolve_whisper_device(" CUDA "), ("cuda", "float16"))
        with patch.object(transcriber, "_cuda_available", return_value=True):
            self.assertEqual(resolve_whisper_device("Auto"), ("cuda", "float16"))
        self.assertEqual(resolve_whisper_device("mps"), ("cpu", "int8"))


class TestCudaProbe(unittest.TestCase):
    def probe_with(self, ctranslate2) -> bool:
        with patch.dict(sys.modules, {"ctranslate2": ctranslate2}):
            return transcriber._cuda_available()

    def test_a_reported_cuda_device_counts(self):
        self.assertTrue(self.probe_with(SimpleNamespace(get_cuda_device_count=lambda: 1)))

    def test_no_cuda_device_means_cpu(self):
        self.assertFalse(self.probe_with(SimpleNamespace(get_cuda_device_count=lambda: 0)))

    def test_missing_ctranslate2_means_cpu(self):
        self.assertFalse(self.probe_with(None))  # None in sys.modules makes the import fail

    def test_a_failing_probe_means_cpu(self):
        def broken():
            raise RuntimeError("no driver")
        self.assertFalse(self.probe_with(SimpleNamespace(get_cuda_device_count=broken)))

    def test_importing_the_transcriber_does_not_import_ctranslate2(self):
        code = "import sys, server.audio.transcriber; sys.exit('ctranslate2' in sys.modules)"
        self.assertEqual(subprocess.run([sys.executable, "-c", code]).returncode, 0)


class TestModelLoading(unittest.TestCase):
    def load_with(self, device: str, cuda: bool = False, cuda_loads: bool = True):
        """Load the model against a fake faster_whisper; returns the WhisperModel calls made."""
        calls = []

        def whisper_model(size, **kwargs):
            calls.append((size, kwargs))
            if kwargs["device"] == "cuda" and not cuda_loads:
                raise ValueError("Requested float16 compute type, but the target device does not support it")
            return SimpleNamespace(size=size)

        fake = SimpleNamespace(WhisperModel=whisper_model)
        with patch.dict(sys.modules, {"faster_whisper": fake}), \
                patch.object(transcriber, "_whisper_model", None), \
                patch.object(transcriber, "_model_failed", False), \
                patch.object(transcriber, "_cuda_available", return_value=cuda), \
                patch.object(settings, "WHISPER_DEVICE", device), \
                patch.object(settings, "WHISPER_MODEL_SIZE", "tiny.en"), \
                self.assertLogs("comack.transcriber", level="INFO") as logs:
            self.model = transcriber._get_whisper_model()
            self.assertIs(transcriber._get_whisper_model(), self.model)  # loaded once
        return calls, logs.output

    def test_auto_on_a_cpu_only_host_loads_int8_and_is_logged(self):
        calls, logs = self.load_with("auto", cuda=False)
        self.assertEqual(calls, [("tiny.en", {"device": "cpu", "compute_type": "int8", "num_workers": 2})])
        self.assertIn("WHISPER_DEVICE=auto", logs[0])
        self.assertIn("tiny.en", logs[0])

    def test_auto_with_a_gpu_loads_cuda_float16(self):
        calls, _ = self.load_with("auto", cuda=True)
        self.assertEqual(calls, [("tiny.en", {"device": "cuda", "compute_type": "float16", "num_workers": 2})])

    def test_auto_falls_back_to_the_cpu_when_the_gpu_load_fails(self):
        """A GPU without fast float16, or without the CUDA libraries, still transcribes as it
        did when 'auto' meant the CPU, rather than leaving the server with no model."""
        calls, logs = self.load_with("auto", cuda=True, cuda_loads=False)
        self.assertEqual([(kwargs["device"], kwargs["compute_type"]) for _, kwargs in calls],
                         [("cuda", "float16"), ("cpu", "int8")])
        self.assertIsNotNone(self.model)
        self.assertTrue(any("WARNING" in line and "CPU" in line for line in logs))

    def test_an_explicit_cuda_that_fails_is_not_swapped_for_the_cpu(self):
        calls, _ = self.load_with("cuda", cuda_loads=False)
        self.assertEqual([kwargs["device"] for _, kwargs in calls], ["cuda"])
        self.assertIsNone(self.model)

    def test_cuda_and_cpu_keep_their_compute_types(self):
        for device, compute_type in (("cuda", "float16"), ("cpu", "int8")):
            with self.subTest(device=device):
                calls, logs = self.load_with(device)
                self.assertEqual(calls[0][1]["device"], device)
                self.assertEqual(calls[0][1]["compute_type"], compute_type)
                self.assertIn(f"WHISPER_DEVICE={device}", logs[0])


class TestInferenceFallback(unittest.TestCase):
    """CTranslate2 opens cuBLAS/cuDNN at the first encode, so a GPU without them loads fine
    and then fails every transcription."""

    def run_with(self, device: str, batches: int = 2, cpu_loads: bool = True, threads: int = 1):
        loads, barrier = [], threading.Barrier(threads)

        class Model:
            def __init__(self, size, device, **kwargs):
                loads.append(device)
                if device == "cpu" and not cpu_loads:
                    raise RuntimeError("no memory")
                self.device = device

            def transcribe(self, audio, **kwargs):
                def segments():  # decoding happens while the segments are read
                    if self.device == "cuda":
                        barrier.wait(10)
                        raise RuntimeError("Library libcublas.so.12 is not found or cannot be loaded")
                    yield SimpleNamespace(text=" hello room", compression_ratio=1.0, no_speech_prob=0.0,
                                          avg_logprob=-0.1)
                return segments(), None

        stt = AutoSTT()
        with patch.dict(sys.modules, {"faster_whisper": SimpleNamespace(WhisperModel=Model)}), \
                patch.object(transcriber, "_whisper_model", None), \
                patch.object(transcriber, "_model_failed", False), \
                patch.object(transcriber, "_cuda_available", return_value=True), \
                patch.object(settings, "WHISPER_DEVICE", device), \
                self.assertLogs("comack.transcriber", level="INFO") as logs, \
                ThreadPoolExecutor(threads) as pool:
            heard = list(pool.map(lambda _: stt.transcribe(b"\0\0" * 1600), range(batches)))
            self.will_fabricate = stt.will_fabricate()
        return loads, heard, logs.output

    def test_auto_moves_to_the_cpu_and_keeps_the_batch_that_failed(self):
        loads, heard, logs = self.run_with("auto")
        self.assertEqual(heard, ["hello room", "hello room"])
        self.assertEqual(loads, ["cuda", "cpu"])
        self.assertTrue(any("WARNING" in line and "CPU" in line and "libcublas" in line for line in logs))

    def test_two_batches_failing_together_load_the_cpu_model_once(self):
        loads, heard, _ = self.run_with("auto", threads=2)
        self.assertEqual(heard, ["hello room", "hello room"])
        self.assertEqual(loads, ["cuda", "cpu"])

    def test_an_explicit_cuda_is_never_swapped_for_the_cpu(self):
        loads, heard, logs = self.run_with("cuda")
        self.assertEqual((loads, heard), (["cuda"], ["", ""]))
        self.assertTrue(any("ERROR" in line and "libcublas" in line for line in logs))

    def test_auto_without_a_cpu_model_either_says_so(self):
        loads, heard, _ = self.run_with("auto", batches=1, cpu_loads=False)
        self.assertEqual((loads, heard), (["cuda", "cpu"], [""]))
        self.assertTrue(self.will_fabricate)


if __name__ == "__main__":
    unittest.main()
