"""EventHub (server/events.py) and spawn (server/tasks.py).

The hub fans one published event out to every /ws/events subscriber: serialised
once, one bounded queue and one writer per subscriber, so a dead socket is
reaped and a slow one never delays the rest.
"""
import asyncio
import gc
import json
import logging
import warnings
from types import SimpleNamespace
from unittest.mock import patch

from starlette.websockets import WebSocketDisconnect

import server.main as main_module
from server import tasks
from server.config import settings
from server.devices import DeviceRegistry
from server.events import EventHub
from server.tasks import spawn


class FakeSocket:
    """Structural stand-in for a WebSocket: records, optionally blocks or fails."""

    def __init__(self, fail=False, gate=None):
        self.sent = []
        self.fail = fail
        self.gate = gate

    async def send_text(self, text):
        if self.fail:
            raise RuntimeError("socket is gone")
        if self.gate is not None:
            await self.gate.wait()
        self.sent.append(text)


async def settle(rounds=5):
    for _ in range(rounds):
        await asyncio.sleep(0)


def test_failing_subscriber_is_removed_after_first_publish():
    async def run():
        hub = EventHub()
        dead, alive = FakeSocket(fail=True), FakeSocket()
        hub.subscribe(dead)
        hub.subscribe(alive)
        hub.publish({"event": "ONE"})
        await settle()
        return hub, dead, alive

    hub, dead, alive = asyncio.run(run())
    assert dead not in hub.subscribers
    assert alive in hub.subscribers
    assert alive.sent == ['{"event": "ONE"}']


def test_main_broadcast_event_reaps_a_dead_socket():
    async def run():
        dead = FakeSocket(fail=True)
        main_module.event_subscribers.add(dead)
        try:
            main_module.broadcast_event({"event": "ONE"})
            await settle()
            return dead in main_module.event_subscribers
        finally:
            main_module.event_subscribers.discard(dead)

    assert asyncio.run(run()) is False


def test_ws_events_socket_receives_broadcasts_and_leaves_the_hub_on_disconnect():
    class FakeWebSocket(FakeSocket):
        url = SimpleNamespace(path="/ws/events")
        headers = query_params = {}
        client = SimpleNamespace(host="127.0.0.1")

        def __init__(self):
            super().__init__()
            self.hung_up = asyncio.Event()

        async def accept(self):
            pass

        async def receive_text(self):
            await self.hung_up.wait()
            raise WebSocketDisconnect()

    status = SimpleNamespace(get_status=lambda: {"is_speaking": False})
    fake_pipelines = SimpleNamespace(for_device=lambda device_id: SimpleNamespace(dispatcher=status))
    fake_db = SimpleNamespace(get_current_displayed_comic=lambda device_id: None,
                              get_active_arc=lambda device_id: None)

    async def run():
        ws = FakeWebSocket()
        handler = asyncio.create_task(main_module.ws_events(ws))
        await settle()
        subscribed = ws in main_module.event_subscribers
        main_module.broadcast_event({"event": "ONE"})
        await settle()
        ws.hung_up.set()
        await handler
        return ws, subscribed

    with patch.object(main_module, "pipelines", fake_pipelines), patch.object(main_module, "db", fake_db), \
            patch.object(main_module, "device_registry", DeviceRegistry()), patch.object(settings, "WEB_TOKEN", ""):
        ws, subscribed = asyncio.run(run())
    assert subscribed
    assert [json.loads(text)["event"] for text in ws.sent] == ["INIT_SNAPSHOT", "ONE"]
    assert ws not in main_module.event_subscribers
    assert ws not in main_module.event_hub._channels


def test_slow_subscriber_does_not_delay_others():
    async def run():
        hub = EventHub()
        gate = asyncio.Event()
        slow, fast = FakeSocket(gate=gate), FakeSocket()
        hub.subscribe(slow)
        hub.subscribe(fast)
        for n in range(3):
            hub.publish({"n": n})
        await settle()
        seen_while_blocked = (list(slow.sent), list(fast.sent))
        gate.set()
        await settle()
        hub.unsubscribe(slow)
        hub.unsubscribe(fast)
        return seen_while_blocked, slow.sent

    (slow_before, fast_before), slow_after = asyncio.run(run())
    assert slow_before == []
    assert [json.loads(t)["n"] for t in fast_before] == [0, 1, 2]
    assert [json.loads(t)["n"] for t in slow_after] == [0, 1, 2]


def test_events_arrive_in_publish_order():
    async def run():
        hub = EventHub()
        ws = FakeSocket()
        hub.subscribe(ws)
        for n in range(50):
            hub.publish({"n": n})
        await settle(120)
        hub.unsubscribe(ws)
        return ws.sent

    assert [json.loads(t)["n"] for t in asyncio.run(run())] == list(range(50))


def test_stalled_subscriber_keeps_only_the_newest_events():
    async def run():
        hub = EventHub(queue_size=4)
        gate = asyncio.Event()
        ws = FakeSocket(gate=gate)
        hub.subscribe(ws)
        for n in range(10):  # nothing is written until the gate opens
            hub.publish({"n": n})
        gate.set()
        await settle(20)
        hub.unsubscribe(ws)
        return ws.sent

    assert [json.loads(t)["n"] for t in asyncio.run(run())] == [6, 7, 8, 9]


def test_wire_text_equals_json_dumps_of_event():
    event = {"event": "SNEAKY_COMIC_REFRESH", "device_id": "default", "issue_number": 7,
             "series_issue": None, "title": "Caf\u00e9 \u2014 noir", "silence_seconds": 45.5,
             "forced": False, "bin_url": "/api/comics/current.bin", "nested": {"a": [1, 2.0, "x"]}}

    async def run():
        hub = EventHub()
        ws = FakeSocket()
        hub.subscribe(ws)
        hub.publish(event)
        await settle()
        hub.unsubscribe(ws)
        return ws.sent

    assert asyncio.run(run()) == [json.dumps(event)]


def test_unsubscribed_socket_receives_nothing_more():
    async def run():
        hub = EventHub()
        ws = FakeSocket()
        hub.subscribe(ws)
        hub.publish({"n": 1})
        await settle()
        hub.unsubscribe(ws)
        hub.publish({"n": 2})
        await settle()
        return hub, ws

    hub, ws = asyncio.run(run())
    assert ws not in hub.subscribers
    assert ws.sent == ['{"n": 1}']


def test_publish_without_running_loop_does_not_raise_or_leak_coroutines():
    hub = EventHub()
    ws = FakeSocket()
    hub.subscribe(ws)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        hub.publish({"event": "NOBODY_LISTENING"})
        main_module.broadcast_event({"event": "NOBODY_LISTENING"})
        gc.collect()
    assert not [w for w in caught if "never awaited" in str(w.message)]
    assert ws.sent == []
    assert ws in hub.subscribers  # no loop is not a dead socket


def test_spawn_keeps_a_reference_and_logs_exceptions(caplog):
    async def boom():
        raise ValueError("kaput")

    async def run():
        release = asyncio.Event()
        held = spawn(release.wait(), name="held")
        held_while_running = held in tasks._tasks
        failing = spawn(boom(), name="boom-task")
        release.set()
        await settle()
        return held, failing, held_while_running

    with caplog.at_level(logging.ERROR, logger="comack.tasks"):
        held, failing, held_while_running = asyncio.run(run())
    assert held_while_running
    assert held not in tasks._tasks and failing not in tasks._tasks
    assert any("boom-task" in r.getMessage() and r.exc_info and "kaput" in str(r.exc_info[1])
               for r in caplog.records)


def test_subscriber_left_over_from_an_ended_loop_is_served_on_the_next_one():
    hub = EventHub()
    ws = FakeSocket()
    hub.subscribe(ws)

    async def publish(n):
        hub.publish({"n": n})
        await settle()

    asyncio.run(publish(1))
    asyncio.run(publish(2))
    assert ws.sent == ['{"n": 1}', '{"n": 2}']
