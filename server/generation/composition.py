"""Selection rules: which plugin runs each stage, and building the set.

Reads settings structurally (getattr with defaults), so any object will do and a Settings
class without the selector fields behaves exactly like today.
"""
import os
import threading
from dataclasses import dataclass
from typing import Any, Mapping

from server.generation import registry
from server.generation.errors import PluginNotFound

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


class IsolatedStages:
    """The same attributes as `Stages`, each stage built on its own. One that cannot be built
    (a mistyped selector, a plugin factory that raises) leaves the others working: its error
    is kept for `errors()` and raised only where that stage is used, which tries it again.

    Nothing is built until `build()` or the first use of a stage, and each stage has its own
    lock, so a slow factory holds up only those who want that stage. `names`, `errors()`,
    `peek()`, `settled` and `build_in_background()` never wait."""

    def __init__(self, settings: Any, env: Mapping[str, str] | None = None):
        self._settings = settings
        self._env = os.environ if env is None else env
        self.names: Mapping[str, str] = {stage: resolve_name(stage, settings) for stage in SELECTORS}
        self._built: dict[str, Any] = {}
        self._errors: dict[str, Exception] = {}
        self._locks = {stage: threading.Lock() for stage in SELECTORS}  # one slow build blocks one stage
        self._begun = False

    def build(self) -> None:
        """Try every stage not tried yet; returns when all have been. Blocking."""
        self._begun = True
        for stage in SELECTORS:
            with self._locks[stage]:
                if not self._tried(stage):
                    self._try(stage)

    def build_in_background(self) -> None:
        """Start `build()` in a thread of its own, unless it was started before."""
        if not self._begun:
            self._begun = True
            threading.Thread(target=self.build, name="build-stages", daemon=True).start()

    def _tried(self, stage: str) -> bool:
        return stage in self._built or stage in self._errors

    @property
    def settled(self) -> bool:
        """Whether every stage has been built or has failed."""
        return all(self._tried(stage) for stage in SELECTORS)

    def peek(self, stage: str) -> Any:
        """The stage's plugin if it is built, else None."""
        return self._built.get(stage)

    def _try(self, stage: str) -> None:
        name = self.names[stage]
        try:
            self._built[stage] = registry.create(
                stage, name, self._settings, **registry.plugin_options(name, self._env))
        except Exception as error:  # a third-party factory may raise anything
            self._errors[stage] = error
        else:
            self._errors.pop(stage, None)

    def _get(self, stage: str) -> Any:
        if stage not in self._built:
            with self._locks[stage]:
                if stage not in self._built:
                    self._try(stage)
                if stage not in self._built:
                    raise self._errors[stage]
        return self._built[stage]

    def errors(self) -> dict[str, Exception]:
        """stage -> why it could not be built, for the stages that are broken right now."""
        return dict(self._errors)

    @property
    def stt(self) -> Any:
        return self._get("stt")

    @property
    def miner(self) -> Any:
        return self._get("miner")

    @property
    def story(self) -> Any:
        return self._get("story")

    @property
    def image(self) -> Any:
        return self._get("image")


def describe_error(stage: str, name: str, error: Exception) -> str:
    """One line naming the setting, its value and what went wrong (with the did-you-mean)."""
    reason = str(error) if isinstance(error, PluginNotFound) else f"{type(error).__name__}: {error}"
    return f"{SELECTORS[stage]}={name}: {reason}"


def problems(stages: Any) -> dict[str, str]:
    """stage -> a readable line, for each stage of `stages` that could not be built.
    A plain `Stages` was built whole, so it has none."""
    errors = getattr(stages, "errors", None)
    if not callable(errors):
        return {}
    return {stage: describe_error(stage, stages.names[stage], error) for stage, error in errors().items()}
