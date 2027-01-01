"""Selection rules: which plugin runs each stage, and building the set.

Reads settings structurally (getattr with defaults), so any object will do and a Settings
class without the selector fields behaves exactly like today.
"""
import os
from dataclasses import dataclass
from typing import Any, Mapping

from server.generation import registry

# stage -> the setting that names its plugin
SELECTORS = {
    "stt": "STT_BACKEND",
    "miner": "MINER_BACKEND",
    "story": "STORY_BACKEND",
    "image": "IMAGE_BACKEND",
}
AUTO = "auto"
# What `auto` means: today's behaviour...
DEFAULTS = {"stt": "auto", "miner": "llm", "story": "llm", "image": "auto"}
# ...or, with DEMO_MODE on, a pipeline that needs no LLM, GPU or network.
DEMO_DEFAULTS = {"stt": "demo", "miner": "demo", "story": "canned", "image": "stub"}


@dataclass(frozen=True)
class Stages:
    """One plugin instance per stage, and the plugin name each was resolved to."""
    stt: Any
    miner: Any
    story: Any
    image: Any
    names: Mapping[str, str]


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def demo_mode(settings: Any) -> bool:
    return _truthy(getattr(settings, "DEMO_MODE", False))


def selected(stage: str, settings: Any) -> str:
    """The selector's value as configured (normalised); `auto` when unset."""
    return str(getattr(settings, SELECTORS[stage], None) or AUTO).strip().lower() or AUTO


def resolve_name(stage: str, settings: Any) -> str:
    """An explicit plugin name wins; `auto` follows DEMO_MODE."""
    name = selected(stage, settings)
    if name != AUTO:
        return name
    return (DEMO_DEFAULTS if demo_mode(settings) else DEFAULTS)[stage]


def build_stages(settings: Any, env: Mapping[str, str] | None = None) -> Stages:
    """Create the selected plugin of every stage, each with its COMACK_PLUGIN_* options."""
    env = os.environ if env is None else env
    names = {stage: resolve_name(stage, settings) for stage in SELECTORS}
    built = {stage: registry.create(stage, name, settings, **registry.plugin_options(name, env))
             for stage, name in names.items()}
    return Stages(names=names, **built)
