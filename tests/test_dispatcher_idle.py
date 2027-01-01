"""The sneaky dispatcher is idle when nothing is pending: no task, no SQLite.

Its monitor runs only while a comic waits, ends when that comic is released
(by silence or by force), and sleeps for the silence still owed instead of
polling once a second.
"""
import asyncio
from unittest.mock import patch

import server.dispatcher.sneaky_dispatcher as sd
from server.config import settings
from server.dispatcher.sneaky_dispatcher import SneakyDispatcher

COMIC = {"id": 1, "issue_number": 42, "title": "Idle"}


class FakeVAD:
    def __init__(self, silence=0.0, speaking=False):
        self.silence = silence
        self.is_speaking = speaking

    @property
    def current_silence_seconds(self):
        return 0.0 if self.is_speaking else self.silence


class FakeDB:
    def __init__(self):
        self.hold_queries = 0
        self.displayed = []

    def get_stealth_hold_comic(self, device_id):
        self.hold_queries += 1
        return None

    def mark_comic_displayed(self, comic_id, silence_seconds):
        self.displayed.append(comic_id)


class Clock:
    """An injected sleep that advances the fake room's silence instead of waiting."""

    def __init__(self, vad):
        self.vad = vad
        self.delays = []

    async def sleep(self, delay):
        self.delays.append(delay)
        self.vad.silence += delay
        await asyncio.sleep(0)


async def settle(rounds=5):
    for _ in range(rounds):
        await asyncio.sleep(0)


def test_monitor_task_ends_after_queue_then_force_dispatch():
    fake_db = FakeDB()

    async def run():
        never = asyncio.Event()

        async def parked(_delay):
            await never.wait()

        dispatcher = SneakyDispatcher(FakeVAD(), "living-room", None, sleep=parked)
        dispatcher.queue_comic(dict(COMIC))
        await settle()
        task = dispatcher._task
        alive_while_pending = task is not None and not task.done()
        dispatcher.force_dispatch()
        await settle()
        return alive_while_pending, task.done()

    with patch.object(sd, "db", fake_db), patch.object(settings, "SNEAKY_SILENCE_SECONDS", 60):
        alive_while_pending, done_after = asyncio.run(run())
    assert alive_while_pending
    assert done_after
    assert fake_db.displayed == [1]


def test_no_database_polling_while_nothing_is_pending():
    fake_db = FakeDB()

    async def run():
        vad = FakeVAD()
        clock = Clock(vad)
        dispatcher = SneakyDispatcher(vad, "living-room", None, sleep=clock.sleep)
        dispatcher.start()  # armed with nothing to release
        await settle(20)
        idle_task_done = dispatcher._task is None or dispatcher._task.done()
        dispatcher.queue_comic(dict(COMIC))
        dispatcher.force_dispatch()
        await settle(20)
        return idle_task_done, dispatcher._task.done(), len(clock.delays)

    with patch.object(sd, "db", fake_db), patch.object(settings, "SNEAKY_SILENCE_SECONDS", 60):
        idle_task_done, done_after_reveal, wakeups = asyncio.run(run())
    assert fake_db.hold_queries == 0
    assert idle_task_done and done_after_reveal
    assert wakeups <= 2


def test_force_dispatch_still_falls_back_to_the_database():
    fake_db = FakeDB()
    dispatcher = SneakyDispatcher(FakeVAD(), "living-room", None)
    with patch.object(sd, "db", fake_db):
        assert dispatcher.force_dispatch() is None
    assert fake_db.hold_queries == 1


def test_silence_release_wakes_a_bounded_number_of_times():
    fake_db, dispatched = FakeDB(), []

    async def run():
        vad = FakeVAD(silence=0.0)
        clock = Clock(vad)
        dispatcher = SneakyDispatcher(vad, "living-room", dispatched.append, sleep=clock.sleep)
        dispatcher.queue_comic(dict(COMIC))
        await settle(200)
        return clock.delays, dispatcher._task.done()

    with patch.object(sd, "db", fake_db), patch.object(settings, "SNEAKY_SILENCE_SECONDS", 60):
        delays, done = asyncio.run(run())
    assert len(dispatched) == 1 and dispatched[0]["forced"] is False
    assert len(delays) <= 5, delays
    assert sum(delays) >= 60
    assert done


def test_speech_keeps_the_comic_held_and_wakes_at_most_once_a_second():
    fake_db, dispatched = FakeDB(), []

    async def run():
        vad = FakeVAD(speaking=True)
        clock = Clock(vad)
        dispatcher = SneakyDispatcher(vad, "living-room", dispatched.append, sleep=clock.sleep)
        dispatcher.queue_comic(dict(COMIC))
        await settle(10)
        delays = list(clock.delays)
        dispatcher.stop()
        return delays

    with patch.object(sd, "db", fake_db), patch.object(settings, "SNEAKY_SILENCE_SECONDS", 60):
        delays = asyncio.run(run())
    assert dispatched == []
    assert delays and all(0.25 <= d <= 1.0 for d in delays)


def test_gate_lowered_while_waiting_is_seen_within_the_wake_cap():
    """SNEAKY_SILENCE_SECONDS is hot-adjustable (PATCH /api/config): the monitor
    must not sleep through the whole of a long gate the user has since turned off."""
    fake_db, dispatched, delays = FakeDB(), [], []

    async def run():
        async def sleep_while_the_user_turns_the_gate_off(delay):
            delays.append(delay)
            settings.SNEAKY_SILENCE_SECONDS = 0
            await asyncio.sleep(0)

        dispatcher = SneakyDispatcher(FakeVAD(), "living-room", dispatched.append,
                                      sleep=sleep_while_the_user_turns_the_gate_off)
        dispatcher.queue_comic(dict(COMIC))
        await settle(20)
        return dispatcher._task.done()

    with patch.object(sd, "db", fake_db), patch.object(settings, "SNEAKY_SILENCE_SECONDS", 3600):
        done = asyncio.run(run())
    assert delays == [sd.MAX_WAKE_SECONDS]
    assert len(dispatched) == 1 and done


def test_gate_zero_releases_on_first_tick():
    fake_db, dispatched = FakeDB(), []

    async def run():
        vad = FakeVAD(speaking=True)
        clock = Clock(vad)
        dispatcher = SneakyDispatcher(vad, "living-room", dispatched.append, sleep=clock.sleep)
        dispatcher.queue_comic(dict(COMIC))
        await settle(20)
        return clock.delays, dispatcher._task.done()

    with patch.object(sd, "db", fake_db), patch.object(settings, "SNEAKY_SILENCE_SECONDS", 0):
        delays, done = asyncio.run(run())
    assert len(dispatched) == 1
    assert delays == [0.25]
    assert done
