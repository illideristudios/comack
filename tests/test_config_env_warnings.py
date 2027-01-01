"""Startup drift warnings that depend on WHERE a variable was set: the env
file or the process environment."""
import logging

import pytest

from server import config

PATH_VARS = ("COMACK_DATA_DIR", "COMACK_ENV_FILE")


@pytest.fixture
def env_file(monkeypatch, tmp_path):
    """Write the env file the no-argument scans read; returns the writer."""
    path = tmp_path / "scanned.env"
    monkeypatch.setattr(config, "ENV_FILE", path)

    def write(text: str):
        path.write_text(text, encoding="utf-8")
        return path

    return write


@pytest.fixture
def no_path_vars_in_process_env(monkeypatch):
    for name in PATH_VARS:
        monkeypatch.delenv(name, raising=False)


def warnings_about(caplog, text: str) -> list[str]:
    return [record.getMessage() for record in caplog.records
            if record.levelno == logging.WARNING and text in record.getMessage()]


class TestPathOverridesInTheEnvFile:
    def test_one_warning_names_both_when_only_the_env_file_sets_them(
            self, env_file, no_path_vars_in_process_env, caplog):
        path = env_file("COMACK_DATA_DIR=/srv/comack\nCOMACK_ENV_FILE=/etc/comack.env\nPORT=8000\n")
        with caplog.at_level(logging.INFO, logger="comack.config"):
            unknown = config.warn_on_unknown_env()

        ignored = warnings_about(caplog, "COMACK_DATA_DIR")
        assert len(ignored) == 1
        assert "COMACK_ENV_FILE" in ignored[0]
        assert str(path) in ignored[0]
        assert "ignored" in ignored[0] and "process environment" in ignored[0]
        assert not set(PATH_VARS) & set(unknown)  # known names, just set in the wrong place

    def test_only_the_misplaced_one_is_named(self, env_file, monkeypatch, no_path_vars_in_process_env, caplog):
        env_file("COMACK_DATA_DIR=/srv/comack\nCOMACK_ENV_FILE=/etc/comack.env\n")
        monkeypatch.setenv("COMACK_ENV_FILE", "/etc/comack.env")
        with caplog.at_level(logging.INFO, logger="comack.config"):
            config.warn_on_unknown_env()

        (ignored,) = warnings_about(caplog, "ignored")
        assert "COMACK_DATA_DIR" in ignored and "COMACK_ENV_FILE" not in ignored

    def test_silent_when_the_process_environment_sets_them_too(self, env_file, monkeypatch, caplog):
        env_file("COMACK_DATA_DIR=/srv/comack\n")
        monkeypatch.setenv("COMACK_DATA_DIR", "/srv/comack")
        with caplog.at_level(logging.INFO, logger="comack.config"):
            config.warn_on_unknown_env()

        assert warnings_about(caplog, "COMACK_DATA_DIR") == []

    def test_exported_empty_counts_as_unset_because_config_ignores_an_empty_value(
            self, env_file, monkeypatch, no_path_vars_in_process_env, caplog):
        """`COMACK_DATA_DIR: ${COMACK_DATA_DIR:-}` in a compose file exports it empty."""
        env_file("COMACK_DATA_DIR=/srv/comack\n")
        monkeypatch.setenv("COMACK_DATA_DIR", " ")
        with caplog.at_level(logging.INFO, logger="comack.config"):
            config.warn_on_unknown_env()

        assert len(warnings_about(caplog, "COMACK_DATA_DIR")) == 1

    def test_silent_when_the_env_file_does_not_mention_them(self, env_file, no_path_vars_in_process_env, caplog):
        env_file("PORT=8000\n")
        with caplog.at_level(logging.INFO, logger="comack.config"):
            config.warn_on_unknown_env()

        assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []

    def test_an_explicit_env_mapping_has_no_file_to_warn_about(self, env_file, no_path_vars_in_process_env, caplog):
        env_file("COMACK_DATA_DIR=/srv/comack\n")
        with caplog.at_level(logging.INFO, logger="comack.config"):
            config.warn_on_unknown_env({"COMACK_DATA_DIR": "/srv/comack"})

        assert warnings_about(caplog, "COMACK_DATA_DIR") == []

    def test_path_vars_in_the_process_environment_are_not_unknown(self, env_file, monkeypatch):
        env_file("")
        monkeypatch.setenv("COMACK_DATA_DIR", "/srv/comack")
        monkeypatch.setenv("COMACK_ENV_FILE", "/etc/comack.env")

        assert not set(PATH_VARS) & set(config.find_unknown_env_vars())


class TestGenericPrefixes:
    UNRELATED = {"IMAGE_TAG": "v1", "COLOR_TERM": "truecolor", "DEMO_USER": "x", "STORY_ID": "7"}

    def test_unrelated_process_env_vars_are_not_reported(self, env_file, monkeypatch, caplog):
        env_file("")
        for name, value in self.UNRELATED.items():
            monkeypatch.setenv(name, value)
        with caplog.at_level(logging.INFO, logger="comack.config"):
            unknown = config.warn_on_unknown_env()

        assert not set(self.UNRELATED) & set(unknown)
        assert not set(self.UNRELATED) & set(config.find_unknown_env_vars())
        assert not any(name in r.getMessage() for r in caplog.records for name in self.UNRELATED)

    def test_the_same_names_in_the_env_file_are_reported(self, env_file, caplog):
        env_file("".join(f"{name}={value}\n" for name, value in self.UNRELATED.items()) + "IMAGE_BACKND=stub\n")
        with caplog.at_level(logging.INFO, logger="comack.config"):
            unknown = config.warn_on_unknown_env()

        assert set(self.UNRELATED) | {"IMAGE_BACKND"} <= set(unknown)
        assert any("IMAGE_BACKND" in message and "IMAGE_BACKEND" in message
                   for message in warnings_about(caplog, "Unknown setting"))

    def test_comack_specific_prefixes_are_still_reported_from_the_process_env(self, env_file, monkeypatch):
        env_file("")
        for name in ("COMIC_CYCLE_MINUTES", "FLUX_TYPO_X", "COMACK_DATA_DIRECTORY", "STT_BACKED"):
            monkeypatch.setenv(name, "1")

        assert {"COMIC_CYCLE_MINUTES", "FLUX_TYPO_X", "COMACK_DATA_DIRECTORY", "STT_BACKED"} <= set(
            config.find_unknown_env_vars())

    def test_an_explicit_env_mapping_is_checked_against_every_prefix(self):
        assert config.find_unknown_env_vars({"IMAGE_TAG": "v1", "LLM_URL": "http://x/"}) == ["IMAGE_TAG"]


class TestCandidateEnv:
    def test_env_file_overlaid_by_the_process_environment(self, env_file, monkeypatch):
        env_file("COMACK_PLUGIN_STUB_SEED=7\nCOMACK_PLUGIN_STUB_SIZE=file\n")
        monkeypatch.setenv("COMACK_PLUGIN_STUB_SIZE", "process")
        env = config.candidate_env()

        assert env["COMACK_PLUGIN_STUB_SEED"] == "7"
        assert env["COMACK_PLUGIN_STUB_SIZE"] == "process"

    def test_the_old_private_name_still_works(self):
        assert config._candidate_env is config.candidate_env

    def test_a_missing_env_file_is_just_the_process_environment(self, monkeypatch, tmp_path):
        monkeypatch.setattr(config, "ENV_FILE", tmp_path / "absent.env")
        monkeypatch.setenv("COMACK_PLUGIN_STUB_SEED", "9")

        assert config.candidate_env()["COMACK_PLUGIN_STUB_SEED"] == "9"
