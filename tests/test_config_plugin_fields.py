"""The settings the plugin/demo work reads: present, inert by default, documented."""
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from server.config import Settings, find_unknown_env_vars, suggest_alternative

REPO = Path(__file__).resolve().parent.parent
SELECTORS = ("STT_BACKEND", "MINER_BACKEND", "STORY_BACKEND", "IMAGE_BACKEND")


def make(**overrides) -> Settings:
    return Settings(_env_file="definitely-not-here.env", **overrides)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in (*SELECTORS, "DEMO_MODE", "VAD_ENERGY_THRESHOLD", "VAD_SPEECH_PAD_SECONDS",
                 "MAX_BUFFERED_SPEECH_SECONDS", "COLOR_BIN"):
        monkeypatch.delenv(name, raising=False)


def test_selector_fields_default_to_auto_and_demo_mode_false():
    s = make()
    assert [getattr(s, name) for name in SELECTORS] == ["auto"] * 4
    assert s.DEMO_MODE is False
    assert make(STT_BACKEND="whisper", DEMO_MODE="true").STT_BACKEND == "whisper"


def test_new_fields_have_backward_compatible_defaults():
    s = make()
    assert s.VAD_ENERGY_THRESHOLD == 650.0
    assert s.VAD_SPEECH_PAD_SECONDS == 0.8
    assert s.MAX_BUFFERED_SPEECH_SECONDS == 0
    assert s.COLOR_BIN == "eager"
    assert make(COLOR_BIN="lazy").COLOR_BIN == "lazy"
    for bad in ({"COLOR_BIN": "sometimes"}, {"VAD_ENERGY_THRESHOLD": -1},
                {"VAD_SPEECH_PAD_SECONDS": -0.1}, {"MAX_BUFFERED_SPEECH_SECONDS": -5}):
        with pytest.raises(ValidationError):
            make(**bad)


def test_typo_of_new_field_is_flagged_with_suggestion():
    assert find_unknown_env_vars({"STT_BACKED": "x"}) == ["STT_BACKED"]
    assert suggest_alternative("STT_BACKED") == "STT_BACKEND"
    typos = {"IMAGE_BACKND": "x", "STORY_BACKENDS": "x", "DEMO_MOD": "1", "VAD_ENERGY": "1",
             "MAX_BUFFERED_SPEECH": "1", "COLOR_BINS": "lazy"}
    assert find_unknown_env_vars(typos) == sorted(typos)


def test_COMACK_PLUGIN_vars_and_COMACK_DATA_DIR_are_not_flagged():
    env = {"COMACK_PLUGIN_OPENAI_SIZE": "1024x1024", "COMACK_PLUGIN_MYSTT_URL": "http://x",
           "COMACK_DATA_DIR": "/var/lib/comack", "COMACK_ENV_FILE": "/etc/comack.env",
           "STT_BACKEND": "whisper", "COLOR_BIN": "lazy"}
    assert find_unknown_env_vars(env) == []
    assert find_unknown_env_vars({"COMACK_DATA_DIRECTORY": "/x"}) == ["COMACK_DATA_DIRECTORY"]


def test_every_settings_field_is_documented_in_env_example_and_configuration_reference():
    example = (REPO / ".env.example").read_text(encoding="utf-8")
    reference = (REPO / "docs" / "configuration-reference.md").read_text(encoding="utf-8")
    documented = [*Settings.model_fields, "COMACK_DATA_DIR", "COMACK_ENV_FILE"]

    assert [n for n in documented if not re.search(rf"^#?\s*{n}=", example, re.M)] == []
    assert [n for n in documented if f"`{n}`" not in reference] == []
    assert "COMACK_PLUGIN_<NAME>_<KEY>" in example
    assert "COMACK_PLUGIN_<NAME>_<KEY>" in reference
