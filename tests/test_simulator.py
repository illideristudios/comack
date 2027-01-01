"""The desktop simulator's network helpers, exercised through the real module
(the display-poll URL and the JSON fetch the button handlers rely on)."""
import json
import urllib.error
from unittest.mock import MagicMock, patch

import simulator.reterminal_sim as sim

BASE = "http://localhost:8000"


def response(body: bytes) -> MagicMock:
    """What urllib.request.urlopen returns: a context manager with .read()."""
    reply = MagicMock()
    reply.__enter__.return_value.read.return_value = body
    return reply


def test_current_png_url_without_identity_is_the_tokenless_form():
    assert sim.current_png_url(BASE, None, None, 123.5) == f"{BASE}/api/comics/current.png?t=123.5"


def test_current_png_url_appends_identity_after_the_cache_buster():
    url = sim.current_png_url(BASE, "living-room", "s3cret", 7)
    assert url == f"{BASE}/api/comics/current.png?t=7&device_id=living-room&device_token=s3cret"


def test_current_png_url_presents_a_partial_identity_as_is():
    assert sim.current_png_url(BASE, "living-room", None, 7).endswith("?t=7&device_id=living-room")


def test_fetch_json_parses_the_reply_and_passes_the_timeout():
    with patch("urllib.request.urlopen", return_value=response(b'{"issue_number": 4}')) as urlopen:
        assert sim.fetch_json(f"{BASE}/api/comics/current", timeout=2.5) == {"issue_number": 4}
    urlopen.assert_called_once_with(f"{BASE}/api/comics/current", timeout=2.5)


def test_fetch_json_returns_none_when_the_server_is_down(capsys):
    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("connection refused")):
        assert sim.fetch_json(f"{BASE}/api/comics/current") is None
    assert "failed" in capsys.readouterr().out  # logged, never raised


def test_fetch_json_returns_none_on_a_non_json_body():
    with patch("urllib.request.urlopen", return_value=response(b"<html>502</html>")):
        assert sim.fetch_json(f"{BASE}/api/comics/history") is None


def test_fetch_json_round_trips_a_history_list():
    history = [{"issue_number": n} for n in (3, 2, 1)]
    with patch("urllib.request.urlopen", return_value=response(json.dumps(history).encode())):
        assert sim.fetch_json(f"{BASE}/api/comics/history?limit=200") == history
