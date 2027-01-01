"""Reusable contract checks for Comack generation-stage plugins.

Plugin authors: build your plugin the way Comack would (`create(settings, **options)`)
and hand the instance to the helper for its stage from your own test suite, e.g.

    from stage_contracts import assert_image_generator_contract
    assert_image_generator_contract(my_plugin.create(settings))

Each helper checks the runtime Protocol (server.generation.ports) and makes one
behavioural call with tiny inputs. Stub out your network or model before calling:
the helpers do not.
"""
import asyncio
from collections.abc import Mapping

from PIL import Image

from server.generation import ports

BIBLE_KEYS = ("title", "genre", "premise", "tone", "art_style")
SILENCE = b"\0\0" * 16000  # one second of 16-bit mono PCM at 16 kHz
SCRAMBLED = "Who moved the kazoo? The toaster knows."
ARC = {
    "id": 1, "title": "Contract Town", "genre": "deadpan western", "premise": "A town argues with a clock.",
    "panels_used": 0, "target_panels": 12,
    "metadata_json": '{"tone": "dry", "art_style": "woodcut", "cast": ["Sheriff Ada: patient"]}',
}


def assert_stt_contract(stt) -> str:
    """transcribe is blocking and returns a str ('' when nothing was heard)."""
    assert isinstance(stt, ports.SpeechToText), f"{stt!r} does not implement SpeechToText"
    heard = stt.transcribe(SILENCE, 16000)
    assert isinstance(heard, str), f"transcribe returned {type(heard).__name__}, not str"
    assert isinstance(stt.transcribe(SILENCE), str), "sample_rate must default to 16000"
    return heard


def assert_miner_contract(miner) -> list:
    """mine is a coroutine returning the rows to store (a list of str, possibly empty)."""
    assert isinstance(miner, ports.NoteMiner), f"{miner!r} does not implement NoteMiner"
    pending = miner.mine(SCRAMBLED)
    assert asyncio.iscoroutine(pending), "mine must be async"
    rows = asyncio.run(pending)
    assert isinstance(rows, list) and all(isinstance(r, str) for r in rows), f"mine returned {rows!r}"
    return rows


def assert_story_writer_contract(writer) -> tuple:
    """invent_arc and write_script are coroutines returning a Mapping, or None for 'no output'."""
    assert isinstance(writer, ports.StoryWriter), f"{writer!r} does not implement StoryWriter"
    bible = asyncio.run(writer.invent_arc([]))
    assert bible is None or isinstance(bible, Mapping), f"invent_arc returned {bible!r}"
    if bible is not None:
        missing = [k for k in BIBLE_KEYS if not str(bible.get(k) or "").strip()]
        assert not missing, f"arc bible lacks {missing}"
    brief = ports.ScriptBrief(arc=ARC, series_issue=1, arc_comics=[],
                              mined_elements=["[CALM • LOW] Pass the kazoo."])
    script = asyncio.run(writer.write_script(brief))
    assert script is None or isinstance(script, Mapping), f"write_script returned {script!r}"
    if script is not None:
        panels = script.get("panels")
        assert isinstance(panels, list) and panels, "a script needs a non-empty 'panels' list"
        assert all(isinstance(p, Mapping) for p in panels), "each panel is a mapping"
    return bible, script


def assert_image_generator_contract(generator):
    """generate returns a PIL image or None (the caller draws procedural art); release is safe to call."""
    assert isinstance(generator, ports.ImageGenerator), f"{generator!r} does not implement ImageGenerator"
    request = ports.PanelRequest("woodcut. A sheriff faces a clock.", (96, 64),
                                 art_style="woodcut", text_anchor="top")
    art = generator.generate(request)
    assert art is None or isinstance(art, Image.Image), f"generate returned {art!r}"
    generator.release()
    generator.release()  # idempotent
    return art
