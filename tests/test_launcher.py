"""`python -m server`: the one launcher systemd, Docker and scripts point at."""
import pytest
import uvicorn

from server import __main__ as launcher
from server.config import settings


@pytest.fixture
def run_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: calls.append((app, kwargs)))
    return calls


def test_python_m_server_binds_settings_host_and_port(run_calls, monkeypatch):
    monkeypatch.setattr(settings, "HOST", "127.0.0.9")
    monkeypatch.setattr(settings, "PORT", 8123)

    launcher.main([])

    assert run_calls == [("server.main:app", {"host": "127.0.0.9", "port": 8123, "reload": False})]


def test_reload_flag_is_passed_through(run_calls):
    launcher.main(["--reload"])

    assert run_calls[0][1]["reload"] is True


def test_cli_host_port_override_settings(run_calls, monkeypatch):
    monkeypatch.setattr(settings, "HOST", "0.0.0.0")
    monkeypatch.setattr(settings, "PORT", 8000)

    launcher.main(["--host", "127.0.0.1", "--port", "9001"])

    assert run_calls[0][1] == {"host": "127.0.0.1", "port": 9001, "reload": False}
