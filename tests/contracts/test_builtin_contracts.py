"""Every built-in plugin loads through the registry and honours its stage's contract."""
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image

from server import llm
from server.audio import transcriber
from server.generation import registry
from server.privacy import thematic_miner
from server.render import flux_generator as fg

from stage_contracts import (
    assert_image_generator_contract,
    assert_miner_contract,
    assert_stt_contract,
    assert_story_writer_contract,
)

CONTRACTS = {
    "stt": assert_stt_contract,
    "miner": assert_miner_contract,
    "story": assert_story_writer_contract,
    "image": assert_image_generator_contract,
}
BUILTIN_PLUGINS = [(stage, name) for stage, plugins in registry.BUILTINS.items() for name in plugins]


def llm_reply(system, prompt, *args, **kwargs):
    """A model that answers every kind of request the built-ins make."""
    return {
        "sentences": [{"vibe": "calm", "energy": "low", "content": "Pass the kazoo."}],
        "title": "T", "genre": "g", "premise": "p", "tone": "t", "art_style": "a", "cast": [],
        "layout_type": "splash", "panels": [{"panel_number": 1}], "lines_wanted_next": 3,
    }


@pytest.fixture
def offline():
    """No model, GPU or network: every outside collaborator of the legacy adapters is faked."""
    with ExitStack() as stack:
        for target, name, fake in (
            (transcriber, "_get_whisper_model", lambda: None),
            (llm, "complete_json", AsyncMock(side_effect=llm_reply)),
            (thematic_miner, "scramble_text", lambda text, rate: text),
            (fg.settings, "FLUX_API_URL", "http://image-api.test"),
            (fg.flux_generator, "_generate_via_api", lambda prompt, size: Image.new("RGB", size)),
            (fg, "_load_flux_pipeline", lambda: (_ for _ in ()).throw(fg.FluxUnavailable("no torch"))),
            (fg, "release_pipeline", lambda: None),
            (fg.time, "sleep", lambda s: None),
        ):
            stack.enter_context(patch.object(target, name, fake))
        yield


def test_every_stage_has_a_contract():
    assert set(CONTRACTS) == set(registry.STAGES) == set(registry.BUILTINS)


@pytest.mark.parametrize("stage,name", BUILTIN_PLUGINS, ids=[f"{s}:{n}" for s, n in BUILTIN_PLUGINS])
def test_builtin_honours_its_stage_contract(stage, name, offline):
    options = {"scramble": str.upper} if (stage, name) == ("miner", "demo") else {}
    plugin = registry.create(stage, name, SimpleNamespace(), **options)
    CONTRACTS[stage](plugin)
