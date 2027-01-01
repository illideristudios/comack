"""The suite's isolation guarantees (tests/conftest.py): no test touches the
repo's data directory, the developer's environment, or the real network."""
import asyncio
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def in_repo(path: Path) -> bool:
    return Path(path).resolve().is_relative_to(REPO_ROOT)


def test_data_paths_live_in_session_tmp():
    import server.config as config
    import server.render.comic_compositor as compositor
    import server.storage as storage

    for path in (storage.DB_PATH, config.DATA_DIR, config.COMICS_DIR, config.AUDIO_DIR,
                 compositor.COMICS_DIR):
        assert not in_repo(path), path
    assert config.COMICS_DIR.is_dir()


def test_main_serves_comics_from_the_session_tmp():
    import server.main as main

    assert not in_repo(main.COMICS_DIR)


def test_real_outbound_http_is_blocked(blocked_http):
    with pytest.raises(RuntimeError, match="outbound HTTP"):
        httpx.Client().get("http://example.invalid/v1/models")

    async def fetch():
        async with httpx.AsyncClient() as client:
            await client.get("http://example.invalid/v1/models")

    with pytest.raises(RuntimeError, match="outbound HTTP"):
        asyncio.run(fetch())
    assert len(blocked_http) == 2
    blocked_http.clear()  # deliberate attempts: nothing for the teardown check to report


def test_mock_transport_and_test_client_still_work(client):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    assert httpx.Client(transport=transport).get("http://example.invalid/").json() == {"ok": True}
    assert client.get("/api/status").status_code == 200


def test_settings_are_defaults_not_developer_env():
    from server.config import Settings, settings

    for name, field in Settings.model_fields.items():
        assert getattr(settings, name) == field.get_default(call_default_factory=True), name


def test_a_settings_change_in_one_test_is_made(monkeypatch):
    from server.config import settings

    settings.LLM_URL = "http://leaked.example:8080"
    settings.SECRET_PHRASES.append("leaked phrase")


def test_and_is_gone_in_the_next():
    from server.config import settings

    assert settings.LLM_URL == ""
    assert settings.SECRET_PHRASES == ["alpha protocol"]


def test_env_file_is_not_the_developers():
    import server.config as config

    assert not in_repo(config.ENV_FILE)
    assert not in_repo(Path(config.Settings.model_config["env_file"]))
