"""Secrets that ride in URLs stay out of the logs, the prompt log and the connection tests:
?token= / ?device_token= values, and the password of a user:pass@host endpoint."""
import asyncio
import io
import logging
import sys

import httpx
import pytest
from uvicorn.logging import AccessFormatter, DefaultFormatter

from server import config_api, config_test, llm
from server import main as main_module  # noqa: F401 - importing the app is what installs the filters
from server.config import settings
from server.generation.builtin import image as image_plugins
from server.generation.ports import PanelRequest
from server.render import flux_generator as fg

LLM_BASE = "http://u:URLPASS9@llm.test:9/"
IMAGE_BASE = "http://u:URLPASS9@image.test:9"


def emitted(name: str, formatter: logging.Formatter, msg: str, *args, **kwargs) -> str:
    """What the logger `name` writes for this call, through uvicorn's own formatter."""
    log, out = logging.getLogger(name), io.StringIO()
    handler = logging.StreamHandler(out)
    handler.setFormatter(formatter)
    log.addHandler(handler)
    level, log.level = log.level, logging.INFO
    try:
        log.info(msg, *args, **kwargs)
    finally:
        log.removeHandler(handler)
        log.setLevel(level)
    return out.getvalue()


def access_line(path: str) -> str:
    formatter = AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False)
    return emitted("uvicorn.access", formatter, '%s - "%s %s HTTP/%s" %d', "1.2.3.4:5", "GET", path, "1.1", 200)


# --- uvicorn's logs ---

def test_access_log_hides_token_values_and_keeps_its_format():
    line = access_line("/api/comics/current?device_id=studio&device_token=DEV'SECRET&x=1")
    assert line == '1.2.3.4:5 - "GET /api/comics/current?device_id=studio&device_token=***&x=1 HTTP/1.1" 200 OK\n'
    assert access_line("/api/status") == '1.2.3.4:5 - "GET /api/status HTTP/1.1" 200 OK\n'


def test_websocket_log_hides_token_values():
    line = emitted("uvicorn.error", DefaultFormatter("%(message)s"), '%s - "WebSocket %s" [accepted]',
                   "1.2.3.4:5", "/ws/events?token=WEBSECRET&name=tv")
    assert line == '1.2.3.4:5 - "WebSocket /ws/events?token=***&name=tv" [accepted]\n'


def test_a_logged_traceback_hides_url_secrets():
    try:
        raise RuntimeError(f"no answer from {LLM_BASE}?token=WEBSECRET")
    except RuntimeError:
        line = emitted("uvicorn.error", DefaultFormatter("%(message)s"), "failed", exc_info=sys.exc_info())
    assert "RuntimeError" in line
    assert "WEBSECRET" not in line and "URLPASS9" not in line


class Unprintable:
    def __str__(self):
        raise ValueError("no text for you")


@pytest.mark.parametrize("msg, args, expected", [
    ("%d of %.1f", (3, 2.5), "3 of 2.5\n"),
    ("%(path)s %(n)d", ({"path": "/x?token=SECRET", "n": 4},), "/x?token=*** 4\n"),
    ("plain ?token=SECRET", (), "plain ?token=***\n"),
    ("100% done", (), "100% done\n"),
    ("%s", (b"/x?token=SECRET&y",), "b'/x?token=***&y'\n"),
])
def test_the_filter_never_breaks_formatting(msg, args, expected):
    assert emitted("uvicorn.error", logging.Formatter("%(message)s"), msg, *args) == expected


def test_the_filter_lets_a_record_it_cannot_read_through():
    record = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, "%r", (Unprintable(),), None)
    assert logging.getLogger("uvicorn.error").filter(record)


# --- user:pass@host ---

def test_one_helper_masks_urls_alone_and_inside_text():
    from server import redaction
    assert config_api.mask_url_credentials is redaction.mask_url_credentials
    for url, masked in {
        "http://u:p@h:1/v1?a=b": "http://u:********@h:1/v1?a=b",
        "http://u:p@ss w@h/": "http://u:********@h/",
        "http://:p@h/": "http://:********@h/",
        "http://h:8080/a@b": "http://h:8080/a@b",
        "http://u@h/": "http://u@h/",
    }.items():
        assert redaction.mask_url_credentials(url) == masked
        assert redaction.mask_url_credentials(f"error for '{url}' (1)") == f"error for '{masked}' (1)"


@pytest.fixture
def unauthorized(monkeypatch):
    """Every endpoint answers 401, whose httpx error quotes the whole URL."""
    def transport(**kwargs):
        return {**kwargs, "transport": httpx.MockTransport(lambda request: httpx.Response(401, text="no"))}

    client, async_client = httpx.Client, httpx.AsyncClient
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(**transport(**kw)))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: async_client(**transport(**kw)))
    llm.prompt_log.clear()


def test_llm_url_password_reaches_neither_log_nor_prompt_log(unauthorized, caplog, monkeypatch):
    settings.LLM_URL = LLM_BASE
    with caplog.at_level(logging.DEBUG):
        assert asyncio.run(llm.complete_json("s", "p")) is None

        def refuse(**kwargs):
            raise httpx.ConnectError(f"cannot reach {LLM_BASE}")
        monkeypatch.setattr(httpx, "AsyncClient", refuse)
        assert asyncio.run(llm.complete_json("s", "p")) is None
    assert llm.prompt_log[0]["model"] == "http://u:********@llm.test:9/v1/chat/completions"
    assert "llm.test:9/v1/chat/completions" in caplog.text
    assert "URLPASS9" not in caplog.text + repr(list(llm.prompt_log))


@pytest.mark.parametrize("backend", ["create_auto", "create_openai"])
def test_image_url_password_reaches_neither_log_nor_error(backend, unauthorized, caplog, monkeypatch):
    settings.FLUX_API_URL = IMAGE_BASE
    monkeypatch.setattr(fg, "RETRY_DELAYS_S", (0,))
    with caplog.at_level(logging.DEBUG), pytest.raises(fg.PanelArtFailed) as failed:
        getattr(image_plugins, backend)(settings).generate(PanelRequest("a cat", (64, 64)))
    assert "image.test:9" in caplog.text and "retrying" in caplog.text
    assert "URLPASS9" not in caplog.text + str(failed.value)


@pytest.mark.parametrize("probe", ["llm", "image"])
def test_probe_answers_mask_the_url_password(probe, client, monkeypatch):
    asked = []

    async def refuse(url, headers=None):
        asked.append(url)
        raise httpx.ConnectError(f"cannot reach {url}")

    monkeypatch.setattr(config_test, "_http_get", refuse)
    settings.LLM_URL, settings.FLUX_API_URL = LLM_BASE, IMAGE_BASE
    response = client.post(f"/api/config/test/{probe}", json={})
    assert "URLPASS9" in asked[0]  # the real URL is what gets probed
    assert response.json()["detail"]["url"].startswith("http://u:********@")
    assert "URLPASS9" not in response.text
