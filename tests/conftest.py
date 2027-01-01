"""Suite-wide isolation: every test runs against a throwaway data directory,
default settings and no real network.

The top of this file runs before pytest imports any test module, and
therefore before any `server.*` module is loaded. That ordering is what makes
the redirection work: `server.storage`, the compositor and `server.main` copy
the data paths by value when they are first imported.
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SESSION_DATA_DIR = Path(tempfile.mkdtemp(prefix="comack-tests-"))
SESSION_ENV_FILE = SESSION_DATA_DIR / ".env"  # never created: "no .env at all"
atexit.register(shutil.rmtree, SESSION_DATA_DIR, ignore_errors=True)

# The documented overrides. server.config honours them itself once it learns
# to; until then _redirect_config_paths() below does the same job by hand.
os.environ["COMACK_DATA_DIR"] = str(SESSION_DATA_DIR)
os.environ["COMACK_ENV_FILE"] = str(SESSION_ENV_FILE)


def _import_config_without_littering():
    """server.config creates data/audio at import when it still derives its
    paths from the source tree. Leave the repo as it was found."""
    audio_dir = REPO_ROOT / "data" / "audio"
    existed = audio_dir.exists()
    import server.config as config
    if not existed and audio_dir.is_dir() and not any(audio_dir.iterdir()):
        audio_dir.rmdir()
    return config


def _redirect_config_paths(config) -> None:
    """Point every path constant at the session directory, so modules imported
    after this (storage, compositor, main, config_api) bind to it."""
    config.DATA_DIR = SESSION_DATA_DIR
    config.COMICS_DIR = SESSION_DATA_DIR / "comics"
    config.AUDIO_DIR = SESSION_DATA_DIR / "audio"
    config.ENV_FILE = SESSION_ENV_FILE
    config.Settings.model_config["env_file"] = str(SESSION_ENV_FILE)
    config.COMICS_DIR.mkdir(parents=True, exist_ok=True)
    config.AUDIO_DIR.mkdir(parents=True, exist_ok=True)


def _setting_defaults(config) -> dict:
    return {name: field.get_default(call_default_factory=True)
            for name, field in config.Settings.model_fields.items()}


def _reset_settings(config) -> None:
    for name, value in _setting_defaults(config).items():
        setattr(config.settings, name, value)


_config = _import_config_without_littering()
_redirect_config_paths(_config)
# The singleton was built from the developer's environment and .env before the
# redirection above could apply; nothing of that may survive into a test.
for _name in _config.Settings.model_fields:
    os.environ.pop(_name, None)
_reset_settings(_config)


@pytest.fixture(autouse=True)
def default_settings():
    """Each test starts from the field defaults and cannot leak a change:
    `settings.X = ...` inside a test needs no cleanup of its own."""
    _reset_settings(_config)
    yield _config.settings
    _reset_settings(_config)


class OutboundHTTPBlocked(RuntimeError):
    """A test tried to open a real connection."""


@pytest.fixture(autouse=True)
def blocked_http(monkeypatch):
    """Real outbound HTTP is an error. Only httpx's network transports are
    replaced, so Starlette's TestClient and httpx.MockTransport work as usual.
    Code under test often swallows exceptions (`except Exception`), so every
    attempt is also recorded and fails the test at teardown."""
    attempts: list[str] = []

    def refuse(request: httpx.Request):
        attempts.append(f"{request.method} {request.url}")
        raise OutboundHTTPBlocked(
            f"outbound HTTP is blocked in tests: {request.method} {request.url} "
            "(use httpx.MockTransport or patch the caller's network seam)")

    def handle_request(self, request):
        refuse(request)

    async def handle_async_request(self, request):
        refuse(request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_request)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async_request)
    yield attempts
    if attempts:
        pytest.fail("real outbound HTTP attempted: " + "; ".join(attempts), pytrace=False)


@pytest.fixture(autouse=True)
def reset_generation_runtime():
    """Forget the stage plugins a test configured. Only when the runtime module
    is already loaded: importing it here would load plugins in every test."""
    yield
    runtime = sys.modules.get("server.generation.runtime")
    if runtime is not None:
        runtime.reset()


@pytest.fixture
def client():
    """The real FastAPI app, without its lifespan (no background loops)."""
    from fastapi.testclient import TestClient

    from server.main import app
    return TestClient(app)
