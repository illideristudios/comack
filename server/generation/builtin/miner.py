"""Built-in note miners. Both only ever receive text that is already scrambled once."""
import asyncio
from typing import Any, Callable

DEFAULT_SCRAMBLE_RATE = 0.25
DEMO_VIBE = "deadpan"
DEMO_ENERGY = "medium"


def _thematic_miner():
    from server.privacy import thematic_miner
    return thematic_miner


class LLMMiner:
    """Today's miner: the LLM passes in server.privacy.thematic_miner, looked up per call."""

    async def mine(self, scrambled: str) -> list[str]:
        return await _thematic_miner().mine_sentences(scrambled)


class DemoMiner:
    """No LLM: each sentence is scrambled a second time and stored under a fixed tag."""

    def __init__(self, scramble: Callable[[str], str]):
        self._scramble = scramble

    async def mine(self, scrambled: str) -> list[str]:
        miner = _thematic_miner()
        sentences = miner.split_sentences(scrambled)
        # The second scramble is CPU work: keep it off the event loop.
        twice = await asyncio.to_thread(lambda: [self._scramble(s) for s in sentences])
        return [miner.format_row({"vibe": DEMO_VIBE, "energy": DEMO_ENERGY, "content": s})
                for s in twice if s and s.strip()]


def _pos_scramble(settings: Any) -> Callable[[str], str]:
    """The core scrambler at POS_SCRAMBLE_RATE, read per call: settings change while running."""
    def scramble(text: str) -> str:
        from server.privacy import pos_scrambler
        rate = float(getattr(settings, "POS_SCRAMBLE_RATE", DEFAULT_SCRAMBLE_RATE))
        return pos_scrambler.scramble_text(text, rate)
    return scramble


def create_llm(settings: Any, **options: Any) -> LLMMiner:
    return LLMMiner()


def create_demo(settings: Any, scramble: Callable[[str], str] | None = None, **options: Any) -> DemoMiner:
    return DemoMiner(scramble or _pos_scramble(settings))
