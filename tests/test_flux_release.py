"""release_pipeline must cost nothing when nothing was loaded (remote-only renders and
panel reuse never touch torch), and the local device choice honours FLUX_DEVICE."""
import builtins
import sys
from types import SimpleNamespace

import pytest

from server.render import flux_generator as fg


@pytest.fixture
def torch_imports(monkeypatch):
    """Every attempt to import torch, recorded (it is not installed in the light core,
    so 'was not imported' has to be observed at the import statement)."""
    attempts = []
    real_import = builtins.__import__

    def recording_import(name, *args, **kwargs):
        if name == "torch" or name.startswith("torch."):
            attempts.append(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", recording_import)
    return attempts


def fake_torch(cuda=True):
    emptied = []
    torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: cuda,
                                                 empty_cache=lambda: emptied.append(1)))
    return torch, emptied


def test_release_with_nothing_loaded_does_not_import_torch(monkeypatch, torch_imports):
    monkeypatch.setattr(fg, "_pipeline", None)
    monkeypatch.delitem(sys.modules, "torch", raising=False)

    fg.release_pipeline()

    assert torch_imports == []
    assert "torch" not in sys.modules


def test_release_clears_a_loaded_pipeline_and_empties_the_cuda_cache(monkeypatch):
    torch, emptied = fake_torch()
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr(fg, "_pipeline", object())

    fg.release_pipeline()

    assert fg._pipeline is None
    assert emptied == [1]


def test_release_after_a_failed_load_still_empties_the_cache(monkeypatch):
    """An OOM while loading leaves no pipeline but half-built tensors: torch is already
    imported then, and the cache is still dropped."""
    torch, emptied = fake_torch()
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr(fg, "_pipeline", None)

    fg.release_pipeline()

    assert emptied == [1]


def test_release_without_cuda_leaves_the_cache_alone(monkeypatch):
    torch, emptied = fake_torch(cuda=False)
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr(fg, "_pipeline", object())

    fg.release_pipeline()

    assert fg._pipeline is None
    assert emptied == []


@pytest.mark.parametrize("setting,cuda_ok,mps_ok,device", [
    ("cuda", True, False, "cuda"),
    ("cuda", True, True, "cuda"),
    ("cuda", False, True, "mps"),    # the default on a Mac: as before
    ("cuda", False, False, "cpu"),
    ("mps", True, True, "mps"),
    ("mps", True, False, "cpu"),
    ("cpu", True, True, "cpu"),      # an explicit cpu is honoured even with a GPU present
    ("cpu", False, True, "cpu"),
])
def test_resolve_image_device(setting, cuda_ok, mps_ok, device):
    assert fg.resolve_image_device(setting, cuda_ok, mps_ok) == device
