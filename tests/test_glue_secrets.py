"""API keys are trimmed wherever a header is built, and never reach a log or the prompt log."""
import asyncio
import base64
import io
import logging

import httpx
import pytest
from PIL import Image

from server import config_test, llm
from server.config import settings
from server.render import flux_generator as fg

BAD_KEY = "sk-live-caf\u00e9\u2026topsecret"  # pasted with an accent and an ellipsis
SPLIT_KEY = "sk-live\ntopsecret"  # pasted with a line break in the middle: ASCII, but no header carries it


def image_response() -> httpx.Response:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (1, 2, 3)).save(buf, format="PNG")
    return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(buf.getvalue()).decode()}]})


@pytest.fixture
def image_api(monkeypatch):
    """httpx.Client over a mock transport; returns the requests that were sent."""
    sent = []
    real_client = httpx.Client

    def route(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return image_response()

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(route), **kwargs))
    settings.FLUX_API_URL = "http://gpu-box:8000"
    return sent


def refuse_like_h11(request: httpx.Request) -> httpx.Response:
    """What the real transport does with a header value it cannot carry: it quotes it."""
    value = request.headers.get("authorization", "")
    if any(not " " <= char <= "~" for char in value):
        raise httpx.LocalProtocolError(f"Illegal header value {value.encode()!r}")
    return image_response()


# --- the shared helpers ---

def test_redacted_blanks_the_secret_as_written_and_as_repr_writes_it():
    secret = "sk\\key'\"x"
    assert llm.redacted(f"refused header Bearer {secret}", secret) == "refused header Bearer ***"
    assert secret not in llm.redacted(repr(ValueError(f"Bearer {secret}")), secret)
    assert "sk" not in llm.redacted(repr(ValueError(f"Bearer {secret}")), secret)
    assert llm.redacted("nothing to hide", "") == "nothing to hide"


def test_bearer_headers_trim_the_key_and_omit_an_empty_one():
    assert llm.bearer_headers(" sk-abc \n") == {"Authorization": "Bearer sk-abc"}
    assert llm.bearer_headers("   ") == {}


def test_the_connection_probes_use_the_shared_redaction():
    result = config_test._unreachable({"detail": {}}, RuntimeError("bad header: Bearer sk-probe"), "sk-probe")
    assert result["detail"]["error"] == "RuntimeError('bad header: Bearer ***')"
    assert not hasattr(config_test, "_redacted")


@pytest.mark.parametrize("key", [SPLIT_KEY, "sk-live\x00topsecret", BAD_KEY])
def test_no_header_is_built_from_a_key_that_cannot_be_sent(key):
    with pytest.raises(llm.UnsendableKey) as refused:
        llm.bearer_headers(f" {key} ")
    assert "topsecret" not in str(refused.value) and "sk-live" not in repr(refused.value)
    assert refused.value.position == config_test._unsendable_position(key)


def test_a_key_with_spaces_inside_is_still_sent_as_typed():
    assert llm.bearer_headers("two words") == {"Authorization": "Bearer two words"}


# --- the chat path ---

def test_a_key_that_cannot_be_sent_reaches_neither_the_log_nor_the_prompt_log(caplog):
    settings.LLM_URL = "http://llm.test:8080"
    settings.LLM_API_KEY = BAD_KEY
    llm.prompt_log.clear()
    with caplog.at_level(logging.DEBUG, logger="comack.llm"):
        assert asyncio.run(llm.complete_json("system", "user")) is None

    (entry,) = llm.prompt_log
    assert entry["output"].startswith("error: ")
    for text in (caplog.text, entry["output"]):
        assert BAD_KEY not in text and "topsecret" not in text


def test_a_key_with_a_line_break_inside_reaches_neither_the_log_nor_the_prompt_log(monkeypatch, caplog):
    sent = []
    real_client = httpx.AsyncClient

    def route(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return refuse_like_h11(request)

    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(route), **kwargs))
    settings.LLM_URL = "http://llm.test:8080"
    settings.LLM_API_KEY = SPLIT_KEY
    llm.prompt_log.clear()
    with caplog.at_level(logging.DEBUG, logger="comack.llm"):
        assert asyncio.run(llm.complete_json("system", "user")) is None

    (entry,) = llm.prompt_log
    assert sent == []  # refused before anything was sent
    assert entry["output"].startswith("error: ")
    for text in (caplog.text, entry["output"]):
        assert "topsecret" not in text and "sk-live" not in text


# --- the remote image path ---

def test_remote_image_call_trims_the_key(image_api):
    settings.FLUX_API_KEY = " sk-image \n"
    fg.flux_generator._generate_via_api("comic panel: a cat", (380, 420))
    assert image_api[0].headers["authorization"] == "Bearer sk-image"


def test_remote_image_call_with_a_blank_key_sends_no_authorization(image_api):
    settings.FLUX_API_KEY = "   "
    fg.flux_generator._generate_via_api("comic panel: a cat", (380, 420))
    assert "authorization" not in image_api[0].headers


def test_remote_image_failure_never_logs_the_key(image_api, caplog):
    settings.FLUX_API_KEY = BAD_KEY
    llm.prompt_log.clear()
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(Exception):
            fg.flux_generator._generate_via_api("comic panel: a cat", (380, 420))
    assert image_api == []  # refused before anything was sent
    assert BAD_KEY not in caplog.text and "topsecret" not in caplog.text


def test_remote_image_retries_never_log_a_key_with_a_line_break_inside(monkeypatch, caplog):
    sent = []
    real_client = httpx.Client

    def route(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return refuse_like_h11(request)

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(route), **kwargs))
    monkeypatch.setattr(fg, "RETRY_DELAYS_S", (0,))
    settings.FLUX_API_URL = "http://gpu-box:8000"
    settings.FLUX_API_KEY = SPLIT_KEY
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(fg.PanelArtFailed) as failed:
            fg.flux_generator.generate_panel_art("a cat", (380, 420))

    assert sent == []  # refused before anything was sent
    assert "retrying" in caplog.text  # the retry warning that used to quote the header
    for text in (caplog.text, str(failed.value)):
        assert "topsecret" not in text and "sk-live" not in text


def test_image_probe_with_the_saved_key_trims_it(client, monkeypatch):
    sent = {}

    async def fake_get(url, headers=None):
        sent["headers"] = headers
        return httpx.Response(200, json={"data": []})

    monkeypatch.setattr(config_test, "_http_get", fake_get)
    settings.FLUX_API_KEY = "sk-saved \n"
    body = client.post("/api/config/test/image",
                       json={"url": "http://render.local:8000", "api_key": config_test.MASKED}).json()
    assert body["ok"] is True
    assert sent["headers"] == {"Authorization": "Bearer sk-saved"}
