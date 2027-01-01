"""The process-wide default set of stages, for the legacy module singletons only.

New code takes its stages through its constructor; the singletons that predate that
(compositor, narrative engines, transcribers) fall back to `stages()` when given none.
"""
import threading
from typing import Any, Callable, Mapping

from server.generation import composition, registry
from server.generation.composition import IsolatedStages, Stages

_stages: Stages | IsolatedStages | None = None
_lock = threading.Lock()
_reset_listeners: list[Callable[[], None]] = []


def build_stages(settings: Any, env: Mapping[str, str] | None = None) -> IsolatedStages:
    """What `stages()` builds: every stage on its own, so one broken selector breaks one stage."""
    return IsolatedStages(settings, env)


def _environment() -> Mapping[str, str]:
    """Where plugin options come from: the .env file overlaid by the real environment."""
    from server import config
    return config.candidate_env()


def current() -> Stages | IsolatedStages:
    """The configured stages as far as they are built: never waits for a plugin factory, so
    the event loop may call it."""
    global _stages
    with _lock:
        if _stages is None:
            from server.config import settings
            _stages = build_stages(settings, _environment())
        return _stages


def stages() -> Stages | IsolatedStages:
    """The configured stages, built from server.config.settings on first use. A stage that
    cannot be built raises where it is used, not here: see `problems()`. Blocking while a
    plugin factory runs: call it from a worker thread, or use `current()`."""
    now = current()
    if isinstance(now, IsolatedStages):  # outside the lock: a factory may be slow
        now.build()
    return now


def configure(stages: Stages) -> None:
    """Use these stages from now on (tests, or a composition root that built its own)."""
    global _stages
    with _lock:
        _stages = stages


def problems() -> dict[str, str]:
    """stage -> why it cannot run, for each configured stage that could not be built."""
    return composition.problems(stages())


def reset() -> None:
    """Forget the cached stages and the plugin listing; the next `stages()` rebuilds from the
    current settings. Then tells whoever asked to hear of it (`on_reset`)."""
    global _stages
    with _lock:
        _stages = None
    registry.invalidate()
    for listener in list(_reset_listeners):
        listener()


def on_reset(listener: Callable[[], None]) -> Callable[[], None]:
    """Call `listener()` after every `reset()`, from the resetting thread. Returns the
    function that stops it."""
    _reset_listeners.append(listener)

    def stop() -> None:
        if listener in _reset_listeners:
            _reset_listeners.remove(listener)

    return stop
