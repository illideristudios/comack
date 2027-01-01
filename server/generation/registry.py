"""Which plugins exist for each generation stage, and how to load one.

Built-ins are named here as lazy "module:attr" strings; third parties register under the
stage's entry-point group (e.g. `[project.entry-points."comack.image_generators"]`).
Listing never imports a plugin: only the selected one is loaded.
A plugin factory is `create(settings, **options)`.
"""
import logging
import re
from functools import cache
from importlib import import_module
from importlib.metadata import PackageNotFoundError, entry_points, version
from typing import Any, Callable, Mapping

from server.generation.errors import PluginNotFound

logger = logging.getLogger("comack.plugins")

# stage -> entry-point group
STAGES = {
    "stt": "comack.stt",
    "miner": "comack.miners",
    "story": "comack.story_writers",
    "image": "comack.image_generators",
}

_BUILTIN = "server.generation.builtin"
BUILTINS: dict[str, dict[str, str]] = {
    "stt": {
        "auto": f"{_BUILTIN}.stt:create_auto",
        "whisper": f"{_BUILTIN}.stt:create_whisper",
        "demo": f"{_BUILTIN}.stt:create_demo",
        "none": f"{_BUILTIN}.stt:create_none",
    },
    "miner": {
        "llm": f"{_BUILTIN}.miner:create_llm",
        "demo": f"{_BUILTIN}.miner:create_demo",
    },
    "story": {
        "llm": f"{_BUILTIN}.story:create_llm",
        "canned": f"{_BUILTIN}.story:create_canned",
    },
    "image": {
        "auto": f"{_BUILTIN}.image:create_auto",
        "openai": f"{_BUILTIN}.image:create_openai",
        "diffusers": f"{_BUILTIN}.image:create_diffusers",
        "stub": f"{_BUILTIN}.image:create_stub",
    },
}

OPTION_PREFIX = "COMACK_PLUGIN_"
_DIST = "comack"
# Shadowing plugins already reported: listings are polled, the warning is said once each.
_reported_shadows: set[tuple[str, str, str]] = set()
# stage -> (the lookup that was scanned, name -> EntryPoint). Scanning the installed
# distributions costs milliseconds per stage and listings are polled: see `invalidate`.
_scans: dict[str, tuple[Any, dict]] = {}


def _group(stage: str) -> str:
    if stage not in STAGES:
        raise ValueError(f"Unknown stage {stage!r}. Stages: {', '.join(STAGES)}.")
    return STAGES[stage]


def _third_party(stage: str) -> dict:
    """name -> EntryPoint for the stage. Names are lowercased, as selectors are, so any
    plugin that is listed can be selected. A plugin named like a built-in is ignored, loudly.
    Scanned once and kept until `invalidate()` (or until the lookup itself is replaced)."""
    group = _group(stage)
    scanned = _scans.get(stage)
    if scanned is not None and scanned[0] is entry_points:
        return scanned[1]
    found = {}
    for ep in entry_points(group=group):
        name = ep.name.lower()
        if name in BUILTINS[stage]:
            _report_shadow(stage, ep)
            continue
        found.setdefault(name, ep)
    _scans[stage] = (entry_points, found)
    return found


def invalidate() -> None:
    """Forget the scans: the next listing looks at what is installed now."""
    _scans.clear()
    _own_version.cache_clear()


def _report_shadow(stage: str, ep) -> None:
    key = (stage, ep.name, ep.value)
    if key in _reported_shadows:
        return
    _reported_shadows.add(key)
    logger.warning("Ignoring %s plugin %r from entry point %s: it would shadow the "
                   "built-in of that name; the built-in is used.", stage, ep.name, ep.value)


@cache
def _own_version() -> str | None:
    try:
        return version(_DIST)
    except PackageNotFoundError:
        return None


def _describe(name: str, ep) -> dict:
    dist = getattr(ep, "dist", None)
    return {"name": name, "source": "entry_point",
            "dist": getattr(dist, "name", None), "version": getattr(dist, "version", None)}


def available(stage: str) -> list[dict]:
    """Every installed plugin for the stage, by name: {"name", "source", "dist", "version"}
    with source "builtin" or "entry_point". Imports none of them."""
    third_party = _third_party(stage)  # validates the stage
    own = _own_version()
    infos = [{"name": name, "source": "builtin", "dist": _DIST, "version": own}
             for name in BUILTINS[stage]]
    infos += [_describe(name, ep) for name, ep in third_party.items()]
    return sorted(infos, key=lambda info: info["name"])


def names(stage: str) -> list[str]:
    return [info["name"] for info in available(stage)]


def _import(target: str) -> Callable[..., Any]:
    module, _, attr = target.partition(":")
    return getattr(import_module(module), attr)


def load(stage: str, name: str) -> Callable[..., Any]:
    """The factory of one plugin; imports that plugin's module and no other."""
    _group(stage)
    if name in BUILTINS[stage]:
        return _import(BUILTINS[stage][name])
    plugins = _third_party(stage)
    if name not in plugins:  # installed since the last scan?
        _scans.pop(stage, None)
        plugins = _third_party(stage)
    if name not in plugins:
        raise PluginNotFound(stage, name, sorted([*BUILTINS[stage], *plugins]))
    return plugins[name].load()


def create(stage: str, name: str, settings: Any, **options: Any) -> Any:
    """Build the named plugin: `factory(settings, **options)`."""
    return load(stage, name)(settings, **options)


def plugin_options(name: str, env: Mapping[str, str]) -> dict[str, str]:
    """Options for one plugin from `COMACK_PLUGIN_<NAME>_<KEY>=value` as {key: value}
    (lowercased keys; a plugin name's non-alphanumerics become underscores)."""
    prefix = OPTION_PREFIX + re.sub(r"[^A-Za-z0-9]", "_", name).upper() + "_"
    return {key[len(prefix):].lower(): value
            for key, value in env.items() if key.startswith(prefix) and len(key) > len(prefix)}
