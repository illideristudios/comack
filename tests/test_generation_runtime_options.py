"""Plugin options (COMACK_PLUGIN_<NAME>_<KEY>) reach the default stages from
the env file as well as from the process environment."""
import pytest

from server import config
from server.generation import registry, runtime


@pytest.fixture
def created(monkeypatch):
    """Record what each stage's plugin is created with, loading no plugin."""
    calls = {}

    def recording_create(stage, name, settings, **options):
        calls[stage] = (name, options)
        return object()

    monkeypatch.setattr(registry, "create", recording_create)
    runtime.reset()
    return calls


@pytest.fixture
def env_file(monkeypatch, tmp_path):
    path = tmp_path / "plugins.env"
    monkeypatch.setattr(config, "ENV_FILE", path)
    return path


def test_option_set_only_in_the_env_file_reaches_the_plugin(created, env_file, default_settings, monkeypatch):
    monkeypatch.delenv("COMACK_PLUGIN_STUB_SEED", raising=False)
    env_file.write_text("IMAGE_BACKEND=stub\nCOMACK_PLUGIN_STUB_SEED=7\nCOMACK_PLUGIN_OTHER_X=1\n", encoding="utf-8")
    default_settings.IMAGE_BACKEND = "stub"

    runtime.stages()

    assert created["image"] == ("stub", {"seed": "7"})


def test_process_environment_wins_over_the_env_file(created, env_file, default_settings, monkeypatch):
    env_file.write_text("COMACK_PLUGIN_STUB_SEED=7\n", encoding="utf-8")
    monkeypatch.setenv("COMACK_PLUGIN_STUB_SEED", "11")
    default_settings.IMAGE_BACKEND = "stub"

    runtime.stages()

    assert created["image"] == ("stub", {"seed": "11"})


def test_runtime_reads_options_through_the_public_config_candidate_env(created, default_settings, monkeypatch):
    monkeypatch.setattr(config, "candidate_env", lambda: {"COMACK_PLUGIN_STUB_SEED": "3"})
    # The private spelling is not what runtime depends on.
    monkeypatch.setattr(config, "_candidate_env", lambda: {"COMACK_PLUGIN_STUB_SEED": "wrong"})
    default_settings.IMAGE_BACKEND = "stub"

    runtime.stages()

    assert created["image"] == ("stub", {"seed": "3"})
