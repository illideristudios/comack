"""examples/comack-plugin-example is a working third-party image generator: found through
its entry point, selected with IMAGE_BACKEND and held to the published stage contract."""
import sys
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest

from server.config import settings
from server.generation import registry, runtime
from server.generation.ports import PanelRequest

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_DIR = REPO_ROOT / "examples" / "comack-plugin-example"
sys.path.insert(0, str(REPO_ROOT / "tests" / "contracts"))

from stage_contracts import assert_image_generator_contract  # noqa: E402


def declared_entry_points() -> list[EntryPoint]:
    """The example's own pyproject, read the way an installer would."""
    import tomllib
    project = tomllib.loads((EXAMPLE_DIR / "pyproject.toml").read_text())["project"]
    return [EntryPoint(name=name, value=value, group=group)
            for group, entries in project["entry-points"].items() for name, value in entries.items()]


@pytest.fixture
def installed_example(monkeypatch):
    """As if `pip install examples/comack-plugin-example` had been run."""
    monkeypatch.syspath_prepend(str(EXAMPLE_DIR))
    monkeypatch.delitem(sys.modules, "comack_plugin_example", raising=False)
    declared = declared_entry_points()
    monkeypatch.setattr(registry, "entry_points",
                        lambda group: [ep for ep in declared if ep.group == group])
    return declared


def test_the_example_declares_one_image_generator(installed_example):
    assert [(ep.group, ep.name, ep.value) for ep in installed_example] == [
        ("comack.image_generators", "checkerboard", "comack_plugin_example:create")]


def test_the_plugin_is_listed_next_to_the_builtins(installed_example):
    listed = {info["name"]: info["source"] for info in registry.available("image")}
    assert listed["checkerboard"] == "entry_point"
    assert listed["stub"] == "builtin"


def test_image_backend_selects_it_and_it_honours_the_contract(installed_example):
    settings.IMAGE_BACKEND = "checkerboard"
    runtime.reset()

    stages = runtime.stages()

    assert stages.names["image"] == "checkerboard"
    assert type(stages.image).__name__ == "CheckerboardImageGenerator"
    art = assert_image_generator_contract(stages.image)
    assert art.size == (96, 64) and art.mode == "RGB"


def test_options_reach_the_factory_and_the_art_is_deterministic(installed_example):
    generator = registry.create("image", "checkerboard", settings,
                                **registry.plugin_options("checkerboard", {"COMACK_PLUGIN_CHECKERBOARD_SQUARE": "8"}))
    request = PanelRequest("a sheriff faces a clock", (32, 16))

    art = generator.generate(request)

    assert generator.square == 8
    assert art.getpixel((0, 0)) != art.getpixel((8, 0))      # neighbouring squares differ
    assert art.getpixel((0, 0)) == art.getpixel((8, 8))      # diagonal neighbours match
    assert art.tobytes() == generator.generate(request).tobytes()
