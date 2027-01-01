"""Which plugin each stage resolves to, and the runtime default used by legacy singletons."""
from types import SimpleNamespace

import pytest

from server.generation import composition, registry, runtime
from server.generation.composition import Stages, build_stages, resolve_name


def names(settings):
    return {stage: resolve_name(stage, settings) for stage in composition.SELECTORS}


def settings_with(**overrides):
    base = dict(STT_BACKEND="auto", MINER_BACKEND="auto", STORY_BACKEND="auto",
                IMAGE_BACKEND="auto", DEMO_MODE=False)
    return SimpleNamespace(**(base | overrides))


@pytest.fixture(autouse=True)
def clean_runtime():
    runtime.reset()
    yield
    runtime.reset()


def test_selector_setting_names():
    assert composition.SELECTORS == {"stt": "STT_BACKEND", "miner": "MINER_BACKEND",
                                     "story": "STORY_BACKEND", "image": "IMAGE_BACKEND"}


def test_auto_selectors_resolve_to_legacy_defaults():
    assert names(settings_with()) == {"stt": "auto", "miner": "llm", "story": "llm", "image": "auto"}


def test_demo_mode_resolves_to_demo_canned_stub():
    assert names(settings_with(DEMO_MODE=True)) == {
        "stt": "demo", "miner": "demo", "story": "canned", "image": "stub"}


def test_explicit_selector_beats_demo_mode():
    settings = settings_with(DEMO_MODE=True, STORY_BACKEND="llm", IMAGE_BACKEND=" OpenAI ")
    assert names(settings) == {"stt": "demo", "miner": "demo", "story": "llm", "image": "openai"}


def test_settings_without_selector_fields_behave_as_auto():
    assert names(SimpleNamespace()) == names(settings_with())
    assert names(SimpleNamespace(IMAGE_BACKEND="", STT_BACKEND=None)) == names(settings_with())


def test_build_stages_creates_each_selected_plugin_with_its_options(monkeypatch):
    calls = []

    def fake_create(stage, name, settings, **options):
        calls.append((stage, name, settings, options))
        return f"{stage}:{name}"

    monkeypatch.setattr(registry, "create", fake_create)
    settings = settings_with(DEMO_MODE=True)
    stages = build_stages(settings, {"COMACK_PLUGIN_STUB_SEED": "3"})
    assert stages == Stages(stt="stt:demo", miner="miner:demo", story="story:canned", image="image:stub",
                            names={"stt": "demo", "miner": "demo", "story": "canned", "image": "stub"})
    assert ("image", "stub", settings, {"seed": "3"}) in calls
    assert ("stt", "demo", settings, {}) in calls


def test_build_stages_with_real_builtins_is_cheap_and_typed():
    from server.generation import ports
    stages = build_stages(settings_with(DEMO_MODE=True), {})
    assert isinstance(stages.stt, ports.SpeechToText)
    assert isinstance(stages.miner, ports.NoteMiner)
    assert isinstance(stages.story, ports.StoryWriter)
    assert isinstance(stages.image, ports.ImageGenerator)


def test_runtime_caches_and_reset_rebuilds(monkeypatch):
    built = []

    def fake_build(settings, env=None):
        built.append(settings)
        return Stages(stt=len(built), miner=None, story=None, image=None, names={})

    monkeypatch.setattr(runtime, "build_stages", fake_build)
    first = runtime.stages()
    assert runtime.stages() is first and len(built) == 1
    from server.config import settings
    assert built[0] is settings
    runtime.reset()
    assert runtime.stages() is not first and len(built) == 2


def test_configure_overrides(monkeypatch):
    monkeypatch.setattr(runtime, "build_stages", lambda *a, **k: pytest.fail("must not build"))
    mine = Stages(stt="s", miner="m", story="w", image="i", names={"stt": "fake"})
    runtime.configure(mine)
    assert runtime.stages() is mine
