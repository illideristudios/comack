"""The plugin registry: built-ins, entry-point discovery, lazy loading, options."""
import subprocess
import sys
import types
from importlib.metadata import EntryPoint

import pytest

from server.generation import registry
from server.generation.errors import PluginNotFound


def fake_entry_points(*eps):
    """Stands in for importlib.metadata.entry_points(group=...)."""
    return lambda *, group: [ep for ep in eps if ep.group == group]


def run_python(code: str) -> str:
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def third_party(monkeypatch):
    """An importable plugin module `acme_plugin` exposing create()."""
    module = types.ModuleType("acme_plugin")
    module.create = lambda settings, **options: ("acme", settings, options)
    monkeypatch.setitem(sys.modules, "acme_plugin", module)
    return module


def test_builtins_listed_for_each_stage(monkeypatch):
    monkeypatch.setattr(registry, "entry_points", fake_entry_points())
    assert set(registry.STAGES) == {"stt", "miner", "story", "image"}
    assert registry.names("stt") == ["auto", "demo", "none", "whisper"]
    assert registry.names("miner") == ["demo", "llm"]
    assert registry.names("story") == ["canned", "llm"]
    assert registry.names("image") == ["auto", "diffusers", "openai", "stub"]
    for stage in registry.STAGES:
        for info in registry.available(stage):
            assert set(info) == {"name", "source", "dist", "version"}
            assert info["source"] == "builtin"


def test_unknown_stage_is_rejected():
    with pytest.raises(ValueError, match="stt"):
        registry.available("tts")


def test_unknown_name_raises_plugin_not_found_with_choices_and_suggestion(monkeypatch):
    monkeypatch.setattr(registry, "entry_points", fake_entry_points())
    with pytest.raises(PluginNotFound) as caught:
        registry.load("image", "stubb")
    err = caught.value
    assert (err.stage, err.name, err.suggestion) == ("image", "stubb", "stub")
    assert err.choices == ["auto", "diffusers", "openai", "stub"]
    message = str(err)
    assert "auto, diffusers, openai, stub" in message and "Did you mean 'stub'?" in message
    with pytest.raises(PluginNotFound) as caught:
        registry.load("image", "zzzzzz")
    assert caught.value.suggestion is None and "Did you mean" not in str(caught.value)


def test_entry_point_plugin_is_discovered(monkeypatch, third_party):
    ep = EntryPoint(name="acme", value="acme_plugin:create", group="comack.image_generators")
    monkeypatch.setattr(registry, "entry_points", fake_entry_points(ep))
    assert "acme" in registry.names("image")
    assert "acme" not in registry.names("stt")  # a plugin belongs to its group's stage only
    info = next(i for i in registry.available("image") if i["name"] == "acme")
    assert info["source"] == "entry_point"
    assert registry.load("image", "acme") is third_party.create
    settings = object()
    assert registry.create("image", "acme", settings, quality="hd") == ("acme", settings, {"quality": "hd"})


def test_entry_point_names_are_lowercased_so_a_listed_plugin_can_be_selected(monkeypatch, third_party):
    from types import SimpleNamespace

    from server.generation import composition
    ep = EntryPoint(name="Acme", value="acme_plugin:create", group="comack.image_generators")
    shadow = EntryPoint(name="Stub", value="acme_plugin:create", group="comack.image_generators")
    monkeypatch.setattr(registry, "entry_points", fake_entry_points(ep, shadow))
    assert registry.names("image") == ["acme", "auto", "diffusers", "openai", "stub"]
    # selectors are lowercased, so the listed name is the one a selector resolves to
    name = composition.resolve_name("image", SimpleNamespace(IMAGE_BACKEND="Acme"))
    assert name == "acme" and registry.load("image", name) is third_party.create


def test_only_the_selected_plugin_is_imported(monkeypatch, third_party):
    good = EntryPoint(name="acme", value="acme_plugin:create", group="comack.stt")
    broken = EntryPoint(name="broken", value="comack_no_such_module_xyz:create", group="comack.stt")
    monkeypatch.setattr(registry, "entry_points", fake_entry_points(good, broken))
    assert {"acme", "broken"} <= set(registry.names("stt"))  # listing imports nothing
    assert registry.load("stt", "acme") is third_party.create
    assert "comack_no_such_module_xyz" not in sys.modules

    out = run_python(
        "import sys\n"
        "from server.generation import registry\n"
        "registry.available('image'); registry.load('image', 'stub')\n"
        "print(sorted(m for m in sys.modules if m.startswith('server.generation.builtin.')))\n"
    )
    assert out.strip() == "['server.generation.builtin.image']"


def test_importing_the_registry_stays_light():
    out = run_python(
        "import sys\n"
        "import server.generation.registry, server.generation.composition, server.generation.runtime\n"
        "heavy = ('nltk', 'torch', 'fastapi', 'server.config', 'PIL')\n"
        "print([m for m in heavy if m in sys.modules])\n"
    )
    assert out.strip() == "[]"


def test_entry_point_cannot_shadow_builtin_silently(monkeypatch, third_party, caplog):
    ep = EntryPoint(name="stub", value="acme_plugin:create", group="comack.image_generators")
    monkeypatch.setattr(registry, "entry_points", fake_entry_points(ep))
    with caplog.at_level("WARNING", logger="comack.plugins"):
        infos = registry.available("image")
        factory = registry.load("image", "stub")
    assert [i["source"] for i in infos if i["name"] == "stub"] == ["builtin"]
    assert factory is not third_party.create
    assert "stub" in caplog.text and "built-in" in caplog.text


def test_plugin_options_collected_from_COMACK_PLUGIN_env():
    env = {
        "COMACK_PLUGIN_ACME_QUALITY": "hd",
        "COMACK_PLUGIN_ACME_API_KEY": "k",
        "COMACK_PLUGIN_OTHER_QUALITY": "low",
        "COMACK_PLUGIN_ACME_": "ignored",
        "IMAGE_BACKEND": "acme",
    }
    assert registry.plugin_options("acme", env) == {"quality": "hd", "api_key": "k"}
    assert registry.plugin_options("my-plugin", {"COMACK_PLUGIN_MY_PLUGIN_SEED": "7"}) == {"seed": "7"}
    assert registry.plugin_options("acme", {}) == {}
