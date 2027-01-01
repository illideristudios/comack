"""Intake: the privacy gate.

The only place raw transcribed text is handled. It is scrambled before anything
else sees it; the miner, the note store and the event stream only ever receive
scrambled text. Scrambling is core behaviour, injected as a callable, never a
plugin stage.
"""
from __future__ import annotations

import asyncio
import logging

from server.application.ports import EventSink, Miner, NoteStore, Scrambler

logger = logging.getLogger("comack.application.intake")


class Intake:
    def __init__(self, scramble: Scrambler, miner: Miner, notes: NoteStore, events: EventSink):
        self._scramble = scramble
        self._miner = miner
        self._notes = notes
        self._events = events

    async def ingest_text(self, raw_text: str, timestamp: float, duration: float, device_id: str) -> list[int]:
        """Raw speech text -> scrambled (off the event loop) -> mined -> stored. Returns the stored row ids."""
        scrambled = await asyncio.to_thread(self._scramble, raw_text)
        return await self.ingest_scrambled(scrambled, timestamp, duration, device_id)

    async def ingest_scrambled(self, scrambled: str, timestamp: float, duration: float,
                               device_id: str) -> list[int]:
        """Already-scrambled text -> mined rows, each stored against the device that heard it."""
        return [self._store(row, timestamp, duration, device_id) for row in await self._miner.mine(scrambled)]

    def _store(self, row: str, timestamp: float, duration: float, device_id: str) -> int:
        logger.info(f"Mined Story Element: {row}")
        note_id = self._notes.save_transcript(timestamp, duration, row, device_id)
        self._events({"event": "NEW_TRANSCRIPT", "transcript": {
            "id": note_id, "timestamp": timestamp, "duration_seconds": duration, "scrambled_text": row,
            "device_id": device_id}})
        return note_id
