"""The story provider's key goes to the miner's server only when it is the same server."""
import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

from server import llm
from server.config import settings
from server.config_api import MASKED


@pytest.fixture
def post(monkeypatch):
    mock = AsyncMock(return_value=httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]}))
    monkeypatch.setattr(httpx.AsyncClient, "post", mock)
    settings.LLM_API_KEY = "sk-story"
    return mock


def authorization(post) -> str | None:
    assert asyncio.run(llm.miner_complete_json("s", "p")) == {}
    return post.await_args.kwargs["headers"].get("Authorization")


@pytest.mark.parametrize("story, miner", [
    ("https://openrouter.ai/api/v1", ""),
    ("https://openrouter.ai/api/v1", "https://OpenRouter.ai:443/other"),
    ("http://box:8080/", "http://box:8080/v1"),
])
def test_the_same_server_gets_the_story_key(post, story, miner):
    settings.LLM_URL, settings.MINER_LLM_URL = story, miner
    assert authorization(post) == "Bearer sk-story"


@pytest.mark.parametrize("miner", [
    "http://openrouter.ai/api/v1", "https://openrouter.ai:8443/api/v1", "http://lan-box:8080",
    "https://openrouter.ai.evil.test/v1", "https://openrouter.ai@evil.test/v1",
])
def test_another_server_gets_the_miner_key_or_none(post, miner):
    settings.LLM_URL, settings.MINER_LLM_URL = "https://openrouter.ai/api/v1", miner
    assert authorization(post) is None
    settings.MINER_LLM_API_KEY = " sk-miner "
    assert authorization(post) == "Bearer sk-miner"


def test_a_failing_miner_call_never_logs_the_miner_key(post, caplog):
    settings.LLM_URL, settings.MINER_LLM_URL = "http://story", "http://miner"
    settings.MINER_LLM_API_KEY = "sk-miner"
    post.side_effect = httpx.LocalProtocolError("Illegal header value b'Bearer sk-miner'")
    llm.prompt_log.clear()
    assert asyncio.run(llm.miner_complete_json("s", "p")) is None
    assert "sk-miner" not in caplog.text + repr(list(llm.prompt_log))


def test_the_miner_key_is_masked_like_the_story_key(client):
    settings.MINER_LLM_API_KEY = "sk-miner"
    body = client.get("/api/config").json()
    assert body["values"]["MINER_LLM_API_KEY"] == MASKED
    assert body["fields"]["MINER_LLM_API_KEY"]["secret"] is True
    assert client.patch("/api/config", json={"MINER_LLM_API_KEY": MASKED}).json()["results"] == {}
    assert settings.MINER_LLM_API_KEY == "sk-miner"
