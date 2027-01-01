"""The built-in stage plugins: legacy adapters look their collaborators up at call time,
and the demo ones need no model, GPU or network."""
import asyncio
import json
import random
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from server import llm
from server.audio import transcriber
from server.generation.builtin import image as image_plugins
from server.generation.builtin import miner as miner_plugins
from server.generation.builtin import story as story_plugins
from server.generation.builtin import stt as stt_plugins
from server.generation.ports import PanelRequest, ScriptBrief
from server.layouts import LAYOUTS, resolve_layout
from server.privacy import thematic_miner
from server.render import flux_generator as fg
from server.story import narrative_engine

SETTINGS = SimpleNamespace()
SECOND = b"\0\0" * 16000  # one second of 16 kHz silence


# ── image ────────────────────────────────────────────────────────────────

def test_stub_image_is_deterministic_rgb_with_requested_aspect_and_imports_no_torch():
    stub = image_plugins.create_stub(SETTINGS)
    request = PanelRequest("a lighthouse keeper argues with a gull", (320, 200), art_style="ink wash")
    art = stub.generate(request)
    assert isinstance(art, Image.Image) and art.mode == "RGB" and art.size == (320, 200)
    assert art.tobytes() == image_plugins.create_stub(SETTINGS).generate(request).tobytes()
    other = stub.generate(PanelRequest("a submarine full of bees", (320, 200), art_style="ink wash"))
    assert other.tobytes() != art.tobytes()
    assert len(art.getcolors(maxcolors=320 * 200)) > 2  # a drawing, not a flat fill
    assert stub.generate(PanelRequest("tall", (90, 240))).size == (90, 240)
    assert stub.release() is None

    code = (
        "import sys\n"
        "from types import SimpleNamespace\n"
        "from server.generation.builtin.image import create_stub\n"
        "from server.generation.ports import PanelRequest\n"
        "create_stub(SimpleNamespace()).generate(PanelRequest('x', (64, 48)))\n"
        "print([m for m in ('torch', 'httpx', 'server.render.flux_generator', 'server.config') if m in sys.modules])\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


def test_auto_image_calls_flux_generator_generate_panel_art_at_call_time():
    auto = image_plugins.create_auto(SETTINGS)  # built before the patch: the lookup is per call
    request = PanelRequest("a scene", (640, 400), art_style="woodcut", text_anchor="bottom-left")
    with patch.object(fg.flux_generator, "generate_panel_art", return_value="art") as generate, \
         patch.object(fg, "release_pipeline") as release:
        assert auto.generate(request) == "art"
        generate.assert_called_once_with("a scene", (640, 400), art_style="woodcut", text_anchor="bottom-left")
        auto.release()
        release.assert_called_once_with()


def test_openai_image_retries_then_raises_panel_art_failed():
    openai = image_plugins.create_openai(SETTINGS)
    request = PanelRequest("a scene", (640, 400), art_style="woodcut", text_anchor="bottom")
    prompt = fg.panel_art_prompt("a scene", "woodcut", text_anchor="bottom")
    sleeps = []
    with patch.object(fg.settings, "FLUX_API_URL", "http://image-api.test"), \
         patch.object(fg.flux_generator, "_generate_via_api", side_effect=[RuntimeError("503"), "art"]) as api, \
         patch.object(fg.time, "sleep", sleeps.append):
        assert openai.generate(request) == "art"
    assert sleeps == [fg.RETRY_DELAYS_S[0]]
    api.assert_called_with(prompt, (640, 400))

    sleeps.clear()
    with patch.object(fg.settings, "FLUX_API_URL", "http://image-api.test"), \
         patch.object(fg.flux_generator, "_generate_via_api", side_effect=RuntimeError("503")) as api, \
         patch.object(fg.time, "sleep", sleeps.append), \
         patch.object(fg.flux_generator, "_generate_local_loop") as local:
        with pytest.raises(fg.PanelArtFailed):
            openai.generate(request)
    assert sleeps == list(fg.RETRY_DELAYS_S) and api.call_count == len(fg.RETRY_DELAYS_S) + 1
    local.assert_not_called()  # remote-only: never touches the local stack
    assert openai.release() is None


def test_openai_image_without_a_url_fails_at_once():
    with patch.object(fg.settings, "FLUX_API_URL", ""), \
         patch.object(fg.flux_generator, "_generate_via_api") as api, \
         patch.object(fg.time, "sleep") as sleep:
        with pytest.raises(fg.PanelArtFailed, match="FLUX_API_URL"):
            image_plugins.create_openai(SETTINGS).generate(PanelRequest("a scene", (64, 64)))
    api.assert_not_called()  # a missing URL is not transient: no attempts, no backoff
    sleep.assert_not_called()


def test_diffusers_image_returns_none_when_stack_missing():
    diffusers = image_plugins.create_diffusers(SETTINGS)
    with patch.object(fg, "_load_flux_pipeline", side_effect=fg.FluxUnavailable("no torch")), \
         patch.object(fg.flux_generator, "_generate_via_api") as api, \
         patch.object(fg.time, "sleep") as sleep:
        assert diffusers.generate(PanelRequest("a scene", (64, 64))) is None
    api.assert_not_called()
    sleep.assert_not_called()


def test_diffusers_image_delegates_to_the_local_loop_and_releases():
    diffusers = image_plugins.create_diffusers(SETTINGS)
    request = PanelRequest("a scene", (64, 48), art_style="noir", text_anchor="top-right")
    with patch.object(fg.flux_generator, "_generate_local_loop", return_value="art") as loop, \
         patch.object(fg, "release_pipeline") as release:
        assert diffusers.generate(request) == "art"
        loop.assert_called_once_with("a scene", (64, 48), "noir", "top-right")
        diffusers.release()
        release.assert_called_once_with()


# ── speech to text ───────────────────────────────────────────────────────

def segment(text, *, ratio=1.0, no_speech=0.0, logprob=-0.1):
    return SimpleNamespace(text=text, compression_ratio=ratio, no_speech_prob=no_speech, avg_logprob=logprob)


def whisper_model(*segments):
    model = MagicMock()
    model.transcribe.return_value = (iter(segments), None)
    return model


def test_auto_stt_uses_loaded_model_and_filters_unreliable_segments():
    auto = stt_plugins.create_auto(SETTINGS)
    model = whisper_model(segment(" Pass the mug. "), segment("ha ha ha ha", ratio=99.0),
                          segment("Thanks."), segment("...", no_speech=0.99, logprob=-9.0))
    with patch.object(transcriber, "_get_whisper_model", return_value=model):
        assert auto.transcribe(SECOND) == "Pass the mug. Thanks."
    assert auto.fabricating is False
    (wav,), kwargs = model.transcribe.call_args
    assert wav.read(4) == b"RIFF" and kwargs == {"beam_size": 2, "language": "en"}


def test_auto_stt_without_model_returns_canned_phrase_and_sets_fabricating(caplog):
    auto = stt_plugins.create_auto(SETTINGS)
    assert auto.fabricating is False
    with patch.object(transcriber, "_get_whisper_model", return_value=None), \
         caplog.at_level("WARNING", logger="comack.stt"):
        heard = [auto.transcribe(SECOND), auto.transcribe(SECOND * 3), auto.transcribe(SECOND * 6)]
    assert heard[0] in stt_plugins.SHORT_PHRASES
    assert heard[1] in stt_plugins.MEDIUM_PHRASES
    assert heard[2] in stt_plugins.LONG_PHRASES
    assert auto.fabricating is True
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1 and "STT_BACKEND=whisper" in warnings[0].getMessage()


def test_auto_stt_decode_error_returns_empty_not_a_canned_phrase():
    model = MagicMock()
    model.transcribe.side_effect = RuntimeError("decode blew up")
    with patch.object(transcriber, "_get_whisper_model", return_value=model):
        assert stt_plugins.create_auto(SETTINGS).transcribe(SECOND) == ""


def test_whisper_stt_without_model_returns_empty():
    whisper = stt_plugins.create_whisper(SETTINGS)
    with patch.object(transcriber, "_get_whisper_model", return_value=None):
        assert whisper.transcribe(SECOND * 6) == ""
    with patch.object(transcriber, "_get_whisper_model", return_value=whisper_model(segment("Hello."))):
        assert whisper.transcribe(SECOND) == "Hello."


def test_demo_stt_phrases_match_the_legacy_fallback_and_can_be_seeded():
    random.seed(7)
    legacy = transcriber.Transcriber()._generate_fallback_speech(1.0)
    assert legacy in stt_plugins.SHORT_PHRASES
    one, two = stt_plugins.create_demo(SETTINGS, seed="7"), stt_plugins.create_demo(SETTINGS, seed="7")
    assert [one.transcribe(SECOND) for _ in range(5)] == [two.transcribe(SECOND) for _ in range(5)]
    # duration follows the sample rate, not a fixed 16 kHz
    assert stt_plugins.create_demo(SETTINGS).transcribe(SECOND * 6, sample_rate=48000) in stt_plugins.MEDIUM_PHRASES


def test_none_stt_returns_empty():
    assert stt_plugins.create_none(SETTINGS).transcribe(SECOND * 6) == ""


# ── miner ────────────────────────────────────────────────────────────────

def test_demo_miner_needs_no_llm_and_emits_tagged_rows():
    miner = miner_plugins.create_demo(SETTINGS, scramble=lambda text: f"~{text}~")
    with patch.object(llm, "complete_json", AsyncMock(side_effect=AssertionError("no LLM"))) as complete:
        rows = asyncio.run(miner.mine("Who moved the kazoo? I did. "))
    complete.assert_not_called()
    assert rows == ["[DEADPAN • MEDIUM] ~Who moved the kazoo?~", "[DEADPAN • MEDIUM] ~I did.~"]
    assert asyncio.run(miner.mine("   ")) == []


def test_demo_miner_default_second_pass_is_the_pos_scrambler_at_the_configured_rate():
    from server.privacy import pos_scrambler
    settings = SimpleNamespace(POS_SCRAMBLE_RATE=0.5)
    miner = miner_plugins.create_demo(settings)
    with patch.object(pos_scrambler, "scramble_text", side_effect=lambda text, rate: f"{text}@{rate}") as scramble:
        rows = asyncio.run(miner.mine("Hello there."))
        scramble.assert_called_once_with("Hello there.", 0.5)
        assert rows == ["[DEADPAN • MEDIUM] Hello there.@0.5"]
        settings.POS_SCRAMBLE_RATE = 0.9  # changed while running (/api/config): the next call follows it
        assert asyncio.run(miner.mine("Hello there.")) == ["[DEADPAN • MEDIUM] Hello there.@0.9"]


def test_llm_miner_delegates_to_thematic_miner_at_call_time():
    miner = miner_plugins.create_llm(SETTINGS)
    with patch.object(thematic_miner, "mine_sentences", AsyncMock(return_value=["[X • LOW] y"])) as mine:
        assert asyncio.run(miner.mine("scrambled text.")) == ["[X • LOW] y"]
    mine.assert_awaited_once_with("scrambled text.")


# ── story ────────────────────────────────────────────────────────────────

ARC = {"id": 4, "title": "Moth Court", "genre": "legal whimsy", "premise": "Moths sue the moon.",
       "panels_used": 2, "target_panels": 20,
       "metadata_json": json.dumps({"tone": "dry", "art_style": "ink wash", "cast": ["Judge Lumen: a stern moth"]})}


def test_llm_story_writer_calls_complete_json_bible_then_script_with_todays_prompts():
    writer = story_plugins.create_llm(SETTINGS)
    past = [{"title": "Old", "genre": "noir", "premise": "rain", "metadata_json": "{}"}]
    brief = ScriptBrief(arc=ARC, series_issue=3, arc_comics=[], mined_elements=["[CALM • LOW] Pass the kazoo."])
    with patch.object(llm, "complete_json", AsyncMock(side_effect=[{"title": "T"}, {"panels": []}])) as complete:
        assert asyncio.run(writer.invent_arc(past)) == {"title": "T"}
        assert asyncio.run(writer.write_script(brief)) == {"panels": []}
    bible_call, script_call = complete.await_args_list
    assert bible_call.args == (
        "You invent self-contained comic series. Each series is independent. Output ONLY valid JSON.",
        narrative_engine.arc_bible_prompt(past),
    )
    assert script_call.args == narrative_engine.build_comic_script_prompts(
        ARC, series_issue=3, arc_comics=[], mined_elements=["[CALM • LOW] Pass the kazoo."])
    assert bible_call.kwargs == {} and script_call.kwargs == {}


def test_llm_story_writer_passes_a_failed_call_through_as_none():
    with patch.object(llm, "complete_json", AsyncMock(return_value=None)):
        assert asyncio.run(story_plugins.create_llm(SETTINGS).invent_arc([])) is None


def test_canned_story_writer_returns_complete_bible_and_layout_valid_script():
    writer = story_plugins.create_canned(SETTINGS)
    with patch.object(llm, "complete_json", AsyncMock(side_effect=AssertionError("no LLM"))):
        bible = asyncio.run(writer.invent_arc([]))
        assert bible == asyncio.run(writer.invent_arc([]))  # deterministic
        assert all(str(bible[k]).strip() for k in narrative_engine.BIBLE_KEYS)
        assert bible["cast"] and all(isinstance(c, str) for c in bible["cast"])
        assert asyncio.run(writer.invent_arc([bible]))["title"] != bible["title"]  # next series differs

        notes = ["[CALM • LOW] Pass the kazoo.", "[WARY • HIGH] The toaster knows."]
        for mined in ([], notes[:1], notes):
            brief = ScriptBrief(arc=ARC, series_issue=2, arc_comics=[], mined_elements=mined)
            script = asyncio.run(writer.write_script(brief))
            assert script == asyncio.run(writer.write_script(brief))
            panels = script["panels"]
            assert 2 <= len(panels) <= 3
            assert resolve_layout(script["layout_type"], len(panels)) == script["layout_type"]
            assert len(LAYOUTS[script["layout_type"]][1]) == len(panels)
            assert narrative_engine.lines_wanted(script) == script["lines_wanted_next"]
            assert script["title"].strip()
            spoken = " ".join(b["text"] for p in panels for b in p["speech_balloons"])
            for note in mined:
                assert note.split("] ", 1)[1] in spoken  # the supplied notes are quoted
            for number, panel in enumerate(panels, 1):
                assert panel["panel_number"] == number
                assert panel["scene_description"].startswith("ink wash")
                assert fg.normalize_text_anchor(panel["text_anchor"]) == panel["text_anchor"]


def test_canned_story_writer_never_repeats_the_latest_series_given_a_capped_window():
    writer = story_plugins.create_canned(SETTINGS)
    arcs = []
    for _ in range(30):  # the engine passes only the device's last 12 arcs, oldest first
        bible = asyncio.run(writer.invent_arc(arcs[-12:]))
        assert not arcs or bible["title"] != arcs[-1]["title"]
        arcs.append(bible)
    assert len({a["title"] for a in arcs}) == len(story_plugins.CANNED_BIBLES)


def test_canned_story_writer_copes_with_an_arc_without_metadata():
    brief = ScriptBrief(arc={"title": "Bare", "genre": "noir"}, series_issue=1, arc_comics=[], mined_elements=[])
    script = asyncio.run(story_plugins.create_canned(SETTINGS).write_script(brief))
    assert script["panels"][0]["scene_description"].startswith("noir")
