"""Config glue: selector values normalised at load, honest restart flags and descriptions,
env-file warnings that say where the name was found, and the Whisper cache probe's path."""
import logging

import pytest

from server import config, config_api, config_test
from server.config import Settings
from server.generation.composition import SELECTORS


# --- (6) selectors read back the way they resolve ---

@pytest.mark.parametrize("setting", sorted(SELECTORS.values()))
def test_selector_values_are_trimmed_and_lowercased(setting):
    assert getattr(Settings(**{setting: " Stub "}), setting) == "stub"
    assert getattr(Settings(**{setting: "  "}), setting) == "auto"


def test_a_hand_edited_env_file_selector_reads_back_as_a_choice(tmp_path, monkeypatch):
    env_file = tmp_path / "hand.env"
    env_file.write_text("IMAGE_BACKEND=Stub\nSTORY_BACKEND= CANNED \n", encoding="utf-8")
    loaded = Settings(_env_file=str(env_file))
    assert (loaded.IMAGE_BACKEND, loaded.STORY_BACKEND) == ("stub", "canned")
    assert loaded.IMAGE_BACKEND in config_api.selector_choices("image")


def test_selector_fields_in_config_match_the_composition_selectors():
    assert set(config.SELECTOR_FIELDS) == set(SELECTORS.values())


# --- (6) what needs a restart, and what says so ---

def test_demo_mode_is_described_as_hot_apart_from_the_boot_time_seeding():
    description = Settings.model_fields["DEMO_MODE"].description
    assert "Requires restart" not in description
    assert "restart" in description.lower() and "seed" in description.lower()
    assert "DEMO_MODE" not in config_api.RESTART_REQUIRED_FIELDS


def test_restart_flags_are_truthful_for_the_plugin_and_audio_fields():
    fields = config_api._field_metadata()
    read_once = {"VAD_ENERGY_THRESHOLD", "VAD_SPEECH_PAD_SECONDS", "WHISPER_MODEL_SIZE", "WHISPER_DEVICE"}
    read_live = {"DEMO_MODE", "MAX_BUFFERED_SPEECH_SECONDS", "COLOR_BIN", *SELECTORS.values()}
    assert {name for name in read_once if fields[name]["runtime_adjustable"]} == set()
    assert {name for name in read_live if not fields[name]["runtime_adjustable"]} == set()


# --- (6) the unknown-setting warning says where the name was found ---

@pytest.fixture
def env_file(monkeypatch, tmp_path):
    path = tmp_path / "scanned.env"
    monkeypatch.setattr(config, "ENV_FILE", path)
    return path


def unknown_warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "Unknown setting" in r.getMessage()]


def test_a_name_found_in_the_env_file_is_reported_as_in_the_env_file(env_file, caplog):
    env_file.write_text("IMAGE_BACKND=stub\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="comack.config"):
        assert config.warn_on_unknown_env() == ["IMAGE_BACKND"]
    (warning,) = unknown_warnings(caplog)
    assert f"Unknown setting IMAGE_BACKND in the env file ({env_file})" in warning
    assert "in the environment" not in warning
    assert "Did you mean IMAGE_BACKEND?" in warning


def test_a_name_exported_in_the_process_is_reported_as_in_the_environment(env_file, monkeypatch, caplog):
    env_file.write_text("PORT=8000\n", encoding="utf-8")
    monkeypatch.setenv("COMIC_CYCLE_MINUTES", "30")
    with caplog.at_level(logging.WARNING, logger="comack.config"):
        config.warn_on_unknown_env()
    (warning,) = unknown_warnings(caplog)
    assert "Unknown setting COMIC_CYCLE_MINUTES in the environment" in warning


def test_an_explicit_mapping_is_still_called_the_environment(caplog):
    with caplog.at_level(logging.WARNING, logger="comack.config"):
        config.warn_on_unknown_env({"FLUX_TOKEN": "x"})
    (warning,) = unknown_warnings(caplog)
    assert "Unknown setting FLUX_TOKEN in the environment" in warning


# --- (8) the Whisper cache probe looks where Hugging Face is told to cache ---

HF_VARS = ("HF_HUB_CACHE", "HF_HOME", "XDG_CACHE_HOME")


@pytest.fixture
def no_hf_vars(monkeypatch):
    for name in HF_VARS:
        monkeypatch.delenv(name, raising=False)


def cached_model(hub, size="base.en"):
    model = hub / f"models--Systran--faster-whisper-{size}"
    model.mkdir(parents=True)
    return model


def test_whisper_cache_probe_honours_hf_home(no_hf_vars, monkeypatch, tmp_path):
    model = cached_model(tmp_path / "hf" / "hub")
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    assert config_test._model_cache_dirs("base.en") == [model]
    assert config_test._model_cache_dirs("small.en") == []


def test_hf_hub_cache_wins_over_hf_home(no_hf_vars, monkeypatch, tmp_path):
    cached_model(tmp_path / "home" / "hub")
    model = cached_model(tmp_path / "hub-cache")
    monkeypatch.setenv("HF_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub-cache"))
    assert config_test._model_cache_dirs("base.en") == [model]


def test_whisper_cache_probe_defaults_to_the_home_cache(no_hf_vars, monkeypatch, tmp_path):
    model = cached_model(tmp_path / ".cache" / "huggingface" / "hub")
    monkeypatch.setattr(config_test.Path, "home", classmethod(lambda cls: tmp_path))
    assert config_test._model_cache_dirs("base.en") == [model]


def test_whisper_cache_probe_follows_xdg_cache_home(no_hf_vars, monkeypatch, tmp_path):
    model = cached_model(tmp_path / "xdg" / "huggingface" / "hub")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert config_test._model_cache_dirs("base.en") == [model]
