"""The process-wide default set of stages, for the legacy module singletons only.

New code takes its stages through its constructor; the singletons that predate that
(compositor, narrative engines, transcribers) fall back to `stages()` when given none.
"""
import os
import threading
from typing import Mapping

from server.generation.composition import Stages, build_stages

_stages: Stages | None = None
_lock = threading.Lock()


def _environment() -> Mapping[str, str]:
    """Where plugin options come from: the .env file overlaid by the real environment
    (config's own view of it), or just the environment if config no longer offers that."""
    from server import config
    candidate_env = getattr(config, "_candidate_env", None)
    return candidate_env() if candidate_env else os.environ


def stages() -> Stages:
    """The configured stages, built from server.config.settings on first use."""
    global _stages
    with _lock:
        if _stages is None:
            from server.config import settings
            _stages = build_stages(settings, _environment())
        return _stages


def configure(stages: Stages) -> None:
    """Use these stages from now on (tests, or a composition root that built its own)."""
    global _stages
    with _lock:
        _stages = stages


def reset() -> None:
    """Forget the cached stages; the next `stages()` rebuilds from the current settings."""
    global _stages
    with _lock:
        _stages = None
