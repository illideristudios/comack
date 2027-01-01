"""Built-in story writers. A writer only writes: the engine owns arcs and issue numbers."""
import json
from typing import Any, Mapping, Sequence

from server.generation.ports import ScriptBrief

ARC_SYSTEM_PROMPT = (
    "You invent self-contained comic series. Each series is independent. Output ONLY valid JSON."
)


class LLMStoryWriter:
    """Today's writer: the prompts in server.story.narrative_engine, sent with
    `llm.complete_json` (both looked up per call)."""

    async def invent_arc(self, past_arcs: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
        from server import llm
        from server.story import narrative_engine
        return await llm.complete_json(ARC_SYSTEM_PROMPT, narrative_engine.arc_bible_prompt(list(past_arcs)))

    async def write_script(self, brief: ScriptBrief) -> Mapping[str, Any] | None:
        from server import llm
        from server.story import narrative_engine
        system, user = narrative_engine.build_comic_script_prompts(
            brief.arc,
            series_issue=brief.series_issue,
            arc_comics=brief.arc_comics,
            mined_elements=brief.mined_elements,
        )
        return await llm.complete_json(system, user)


CANNED_BIBLES = (
    {
        "title": "The Night Shift at Lighthouse Nine",
        "genre": "cozy maritime mystery",
        "premise": "Two keepers and a suspicious gull log everything the fog says, "
                   "convinced it is leaving them clues.",
        "tone": "deadpan and warm; small worries treated as grand cases",
        "art_style": "bold black ink with flat spot colors, vintage newspaper strip",
        "cast": ["Keeper Odile: writes everything down", "Keeper Bram: trusts the gull",
                 "The Gull: knows more than it says"],
    },
    {
        "title": "Moth Court",
        "genre": "legal whimsy",
        "premise": "A tiny night court of moths hears every complaint made near a porch lamp.",
        "tone": "dry and ceremonious; absurd rulings delivered with total gravity",
        "art_style": "scratchy woodcut linework with heavy shadows",
        "cast": ["Judge Lumen: a stern moth", "Clerk Dusty: stamps everything twice"],
    },
    {
        "title": "Orbital Laundromat",
        "genre": "slice-of-life science fiction",
        "premise": "The only laundromat in low orbit, where every lost sock is a diplomatic incident.",
        "tone": "gentle and bemused; cosmic stakes, domestic problems",
        "art_style": "clean retro-futurist line art with halftone shading",
        "cast": ["Pim: the attendant", "Unit 7: a dryer with opinions"],
    },
)

CANNED_LINES = (
    "Log it. The fog said something again.",
    "It says that every night. Write it down anyway.",
    "Then tomorrow we ask it what it meant.",
)
CANNED_PANELS = (
    ("top", "Wide establishing shot. Clear empty sky across the top; two small figures low in the frame.", "HMMMM"),
    ("top-right", "Close two-shot on the left. Clear empty space upper-right; one figure leans in, listening.", None),
    ("bottom", "Quiet wide shot of the whole scene from above. Clear empty ground across the bottom.", "CLICK"),
)
CANNED_LAYOUTS = {2: "two-columns", 3: "three-columns"}
CANNED_LINES_WANTED = 3
DEFAULT_CAST = ("Odile", "Bram")
MAX_QUOTE_CHARS = 140


def _metadata(arc: Mapping[str, Any]) -> dict:
    try:
        meta = json.loads(arc.get("metadata_json") or "{}")
    except (TypeError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _quote(note: str) -> str:
    """A stored row (`[VIBE • ENERGY] content`) as a line of dialogue."""
    text = note.split("] ", 1)[1] if note.startswith("[") and "] " in note else note
    text = text.strip()
    return text if len(text) <= MAX_QUOTE_CHARS else text[:MAX_QUOTE_CHARS - 1].rstrip() + "…"


def _cast_names(meta: Mapping[str, Any]) -> list[str]:
    names = [str(c).split(":", 1)[0].strip() for c in meta.get("cast") or []]
    return [n for n in names if n] or list(DEFAULT_CAST)


class CannedStoryWriter:
    """No LLM: a fixed rotation of series bibles, and short scripts that put the supplied
    room notes into the characters' mouths."""

    async def invent_arc(self, past_arcs: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
        # Follow on from the latest arc, not the count: the engine passes a capped window.
        titles = [b["title"] for b in CANNED_BIBLES]
        last = past_arcs[-1].get("title") if past_arcs else None
        bible = CANNED_BIBLES[(titles.index(last) + 1) % len(titles) if last in titles else 0]
        return {**bible, "cast": list(bible["cast"])}

    async def write_script(self, brief: ScriptBrief) -> Mapping[str, Any]:
        arc = brief.arc
        meta = _metadata(arc)
        style = meta.get("art_style") or arc.get("genre") or "graphic novel"
        cast = _cast_names(meta)
        quotes = [_quote(n) for n in brief.mined_elements if n and n.strip()]
        count = 3 if len(quotes) >= 2 else 2
        lines = (quotes + list(CANNED_LINES))[:count]  # one line a panel; extra notes go unused
        panels = [self._panel(i, style, cast[i % len(cast)], lines[i]) for i in range(count)]
        return {
            "title": f"{arc.get('title') or 'Untitled'}, Part {brief.series_issue}",
            "layout_type": CANNED_LAYOUTS[count],
            "panels": panels,
            "lines_wanted_next": CANNED_LINES_WANTED,
        }

    @staticmethod
    def _panel(index: int, style: str, speaker: str, line: str) -> dict:
        anchor, scene, sfx = CANNED_PANELS[index]
        return {
            "panel_number": index + 1,
            "text_anchor": anchor,
            "scene_description": f"{style}. {scene}",
            "narration": "Meanwhile..." if index == 0 else None,
            "speech_balloons": [{"character": speaker, "text": line}],
            "sound_effect": sfx,
        }


def create_llm(settings: Any, **options: Any) -> LLMStoryWriter:
    return LLMStoryWriter()


def create_canned(settings: Any, **options: Any) -> CannedStoryWriter:
    return CannedStoryWriter()
