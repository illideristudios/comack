import assert from 'node:assert/strict';
import { beforeEach, afterEach, test } from 'node:test';

import {
  createBackoff, createPoller, createVisibleGate, interpolateSilence, switchOnConnection,
} from '../../server/web/static/js/poller.js';

function fakeDocument({ hidden = false } = {}) {
  const handlers = new Set();
  return {
    hidden,
    addEventListener: (name, fn) => { if (name === 'visibilitychange') handlers.add(fn); },
    removeEventListener: (name, fn) => handlers.delete(fn),
    setHidden(value) { this.hidden = value; handlers.forEach((fn) => fn()); },
    get listenerCount() { return handlers.size; },
  };
}

function counter() {
  const fn = () => { fn.calls += 1; };
  fn.calls = 0;
  return fn;
}

let timers;
beforeEach((t) => { timers = t.mock.timers; timers.enable({ apis: ['setInterval', 'setTimeout'] }); });
afterEach(() => timers.reset());

test('a visible poller fires once per interval', () => {
  const fn = counter();
  createPoller(fn, 1000, { doc: fakeDocument() }).start();
  assert.equal(fn.calls, 0);
  timers.tick(3000);
  assert.equal(fn.calls, 3);
});

test('start({immediate}) fires straight away when visible', () => {
  const fn = counter();
  createPoller(fn, 1000, { doc: fakeDocument() }).start({ immediate: true });
  assert.equal(fn.calls, 1);
});

test('a poller does not fire while the document is hidden', () => {
  const fn = counter();
  const doc = fakeDocument({ hidden: true });
  createPoller(fn, 1000, { doc }).start({ immediate: true });
  timers.tick(10_000);
  assert.equal(fn.calls, 0);
});

test('a poller suspends when the document becomes hidden', () => {
  const fn = counter();
  const doc = fakeDocument();
  createPoller(fn, 1000, { doc }).start();
  timers.tick(2000);
  doc.setHidden(true);
  timers.tick(10_000);
  assert.equal(fn.calls, 2);
});

test('a poller fires once on becoming visible, then resumes its interval', () => {
  const fn = counter();
  const doc = fakeDocument({ hidden: true });
  createPoller(fn, 1000, { doc }).start();
  doc.setHidden(false);
  assert.equal(fn.calls, 1);
  timers.tick(2000);
  assert.equal(fn.calls, 3);
});

test('stop() ends the interval and detaches the visibility listener', () => {
  const fn = counter();
  const doc = fakeDocument();
  const poller = createPoller(fn, 1000, { doc }).start();
  timers.tick(1000);
  poller.stop();
  timers.tick(10_000);
  doc.setHidden(true);
  doc.setHidden(false);
  assert.equal(fn.calls, 1);
  assert.equal(doc.listenerCount, 0);
  assert.equal(poller.running, false);
});

test('start() twice does not double the cadence', () => {
  const fn = counter();
  const poller = createPoller(fn, 1000, { doc: fakeDocument() });
  poller.start();
  poller.start();
  timers.tick(1000);
  assert.equal(fn.calls, 1);
});

test('poke() runs now only while running and visible', () => {
  const fn = counter();
  const doc = fakeDocument();
  const poller = createPoller(fn, 1000, { doc });
  poller.poke();
  assert.equal(fn.calls, 0);          // not started
  poller.start();
  poller.poke();
  assert.equal(fn.calls, 1);
  doc.setHidden(true);
  poller.poke();
  assert.equal(fn.calls, 1);          // hidden: the return-to-visible fire covers it
});

function fakeConnection() {
  const handlers = new Set();
  return {
    subscribe: (fn) => { handlers.add(fn); return () => handlers.delete(fn); },
    emit: (state) => handlers.forEach((fn) => fn(state)),
  };
}

test('the status poll runs only while the socket is reported disconnected', () => {
  const status = counter();
  const ping = counter();
  const doc = fakeDocument();
  const conn = fakeConnection();
  switchOnConnection(conn.subscribe, {
    connected: createPoller(ping, 5000, { doc }),
    disconnected: createPoller(status, 5000, { doc }),
  });

  timers.tick(20_000);
  assert.equal(status.calls, 0);      // no verdict yet: nothing polls

  conn.emit('disconnected');
  assert.equal(status.calls, 1);      // fallback starts immediately
  timers.tick(10_000);
  assert.equal(status.calls, 3);
  assert.equal(ping.calls, 0);

  conn.emit('connected');
  timers.tick(10_000);
  assert.equal(status.calls, 3);      // healthy socket: the HTTP poll is gone
  assert.equal(ping.calls, 3);        // immediate + two intervals

  conn.emit('disconnected');
  timers.tick(5000);
  assert.equal(ping.calls, 3);
  assert.equal(status.calls, 5);
});

test('reconnect delay doubles from 2.5 s to a 30 s cap', () => {
  const backoff = createBackoff({ random: () => 1 });
  const delays = Array.from({ length: 7 }, () => backoff.next());
  assert.deepEqual(delays, [2500, 5000, 10_000, 20_000, 30_000, 30_000, 30_000]);
});

test('reconnect jitter only ever shortens the delay, by at most 20%', () => {
  const low = createBackoff({ random: () => 0 });
  assert.deepEqual([low.next(), low.next()], [2000, 4000]);
  const real = createBackoff();
  for (const nominal of [2500, 5000, 10_000, 20_000, 30_000, 30_000]) {
    const delay = real.next();
    assert.ok(delay >= nominal * 0.8 && delay <= nominal, `${delay} outside jitter bounds of ${nominal}`);
  }
});

test('reconnect delay resets on open', () => {
  const backoff = createBackoff({ random: () => 1 });
  backoff.next(); backoff.next(); backoff.next();
  backoff.reset();
  assert.equal(backoff.next(), 2500);
});

const STATUS = {
  is_speaking: false, current_silence_seconds: 4, required_silence_seconds: 10, silence_progress_pct: 40,
};

test('the silence counter advances locally between server updates', () => {
  const later = interpolateSilence(STATUS, 2.5);
  assert.equal(later.current_silence_seconds, 6.5);
  assert.equal(later.silence_progress_pct, 65);
  assert.equal(STATUS.current_silence_seconds, 4);   // input untouched
});

test('the interpolated progress bar stops at 100%', () => {
  assert.equal(interpolateSilence(STATUS, 60).silence_progress_pct, 100);
});

test('the silence counter does not advance while someone is speaking', () => {
  const speaking = { ...STATUS, is_speaking: true };
  assert.deepEqual(interpolateSilence(speaking, 3), speaking);
});

test('a zero silence requirement never divides by zero', () => {
  const status = { ...STATUS, required_silence_seconds: 0 };
  assert.equal(interpolateSilence(status, 1).silence_progress_pct, 100);
});

// ── ws.js: the event socket's reconnect policy (fake WebSocket and document) ──
class FakeSocket {
  static opened = [];
  constructor(url) { this.url = url; this.readyState = 0; this.sent = []; FakeSocket.opened.push(this); }
  send(text) { this.sent.push(text); }
  close() { this.drop(); }
  open() { this.readyState = 1; this.onopen(); }
  drop() { this.readyState = 3; this.onclose(); }
}

let socketCase = 0;

function fakeWindow() {
  const handlers = new Map();
  return {
    location: { protocol: 'http:', host: 'comack.test' },
    addEventListener: (name, fn) => handlers.set(name, fn),
    fire: (name) => handlers.get(name)?.(),
  };
}

/** A fresh ws.js instance (it keeps module state) wired to fake browser globals. */
async function eventSocket(t) {
  const doc = fakeDocument();
  const fakes = {
    document: doc,
    window: fakeWindow(),
    localStorage: { getItem: () => null },
    WebSocket: FakeSocket,
  };
  const saved = Object.keys(fakes).map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)]);
  for (const [name, value] of Object.entries(fakes)) {
    Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
  }
  t.after(() => {
    for (const [name, descriptor] of saved) {
      if (descriptor) Object.defineProperty(globalThis, name, descriptor);
      else delete globalThis[name];
    }
  });
  FakeSocket.opened = [];
  socketCase += 1;
  const ws = await import(`../../server/web/static/js/ws.js?case=${socketCase}`);
  return { ws, doc, win: fakes.window, sockets: FakeSocket.opened };
}

test('a dropped event socket is retried after 2-2.5 s, then 4-5 s', async (t) => {
  const { ws, sockets } = await eventSocket(t);
  ws.connect();
  sockets[0].drop();
  timers.tick(1999);
  assert.equal(sockets.length, 1);
  timers.tick(501);
  assert.equal(sockets.length, 2);
  sockets[1].drop();
  timers.tick(3999);
  assert.equal(sockets.length, 2);
  timers.tick(1001);
  assert.equal(sockets.length, 3);
});

test('an event socket that opens resets the reconnect delay', async (t) => {
  const { ws, sockets } = await eventSocket(t);
  ws.connect();
  sockets[0].drop();
  timers.tick(2500);
  sockets[1].drop();
  timers.tick(5000);
  sockets[2].open();
  sockets[2].drop();
  timers.tick(2500);                  // without the reset the third retry waits 8-10 s
  assert.equal(sockets.length, 4);
});

test('the event socket does not reconnect while hidden and reconnects at once on return', async (t) => {
  const { ws, doc, sockets } = await eventSocket(t);
  ws.connect();
  sockets[0].open();
  doc.setHidden(true);
  sockets[0].drop();
  timers.tick(120_000);
  assert.equal(sockets.length, 1);
  doc.setHidden(false);
  assert.equal(sockets.length, 2);
});

test('returning to a tab whose event socket is still open opens no second socket', async (t) => {
  const { ws, doc, sockets } = await eventSocket(t);
  ws.connect();
  sockets[0].open();
  doc.setHidden(true);
  doc.setHidden(false);
  assert.equal(sockets.length, 1);
});

test('hiding the tab cancels a reconnect that was already scheduled', async (t) => {
  const { ws, doc, sockets } = await eventSocket(t);
  ws.connect();
  sockets[0].drop();
  doc.setHidden(true);
  timers.tick(120_000);
  assert.equal(sockets.length, 1);
  doc.setHidden(false);
  timers.tick(120_000);
  assert.equal(sockets.length, 2);    // one attempt on return, not one per timer
});

test('every connection-status handler is told until it unsubscribes', async (t) => {
  const { ws, sockets } = await eventSocket(t);
  const badge = [];
  const pollers = [];
  const unsubscribe = ws.onConnectionStatus((state) => badge.push(state));
  ws.onConnectionStatus((state) => pollers.push(state));
  ws.connect();
  sockets[0].open();
  unsubscribe();
  sockets[0].drop();
  assert.deepEqual(badge, ['connected']);
  assert.deepEqual(pollers, ['connected', 'disconnected']);
});

test('send() writes JSON to an open event socket and refuses otherwise', async (t) => {
  const { ws, sockets } = await eventSocket(t);
  assert.equal(ws.send({ cmd: 'PING' }), false);   // never connected
  ws.connect();
  assert.equal(ws.send({ cmd: 'PING' }), false);   // still connecting
  sockets[0].open();
  assert.equal(ws.send({ cmd: 'PING' }), true);
  assert.deepEqual(sockets[0].sent, ['{"cmd":"PING"}']);
});

/** Three failed attempts: the next retry is 16-20 s away unless something resets it. */
function failThrice(sockets) {
  sockets[0].drop();
  timers.tick(2500);
  sockets[1].drop();
  timers.tick(5000);
  sockets[2].drop();
  timers.tick(10_000);
  sockets[3].drop();
}

test('returning to the tab forgets the failures that piled up before it was hidden', async (t) => {
  const { ws, doc, sockets } = await eventSocket(t);
  ws.connect();
  failThrice(sockets);
  doc.setHidden(true);
  doc.setHidden(false);
  assert.equal(sockets.length, 5);    // one attempt on return
  sockets[4].drop();
  timers.tick(2500);                  // without the reset this retry waits 30 s
  assert.equal(sockets.length, 6);
});

test("the browser's 'online' event reconnects at once with a fresh delay", async (t) => {
  const { ws, win, sockets } = await eventSocket(t);
  ws.connect();
  failThrice(sockets);
  win.fire('online');
  assert.equal(sockets.length, 5);
  timers.tick(120_000);
  assert.equal(sockets.length, 5, 'the retry scheduled before is cancelled, not doubled up');
  sockets[4].drop();
  timers.tick(2500);
  assert.equal(sockets.length, 6);
});

test("'online' opens no second socket beside a live one and none in a hidden tab", async (t) => {
  const { ws, doc, win, sockets } = await eventSocket(t);
  ws.connect();
  sockets[0].open();
  win.fire('online');
  assert.equal(sockets.length, 1);
  doc.setHidden(true);
  sockets[0].drop();
  win.fire('online');
  assert.equal(sockets.length, 1);
});

// ── createVisibleGate: work that only a visible tab needs ──────────────────
test('a visible tab runs gated work at once', () => {
  const gate = createVisibleGate({ doc: fakeDocument() });
  const fn = counter();
  gate.run(fn);
  assert.equal(fn.calls, 1);
  assert.equal(gate.stale, false);
});

test('a hidden tab holds gated work as stale and runs it once on return', () => {
  const doc = fakeDocument({ hidden: true });
  const gate = createVisibleGate({ doc });
  const fn = counter();
  gate.run(fn);
  assert.equal(fn.calls, 0);
  assert.equal(gate.stale, true);
  doc.setHidden(false);
  assert.equal(fn.calls, 1);
  assert.equal(gate.stale, false);
  doc.setHidden(true);
  doc.setHidden(false);
  assert.equal(fn.calls, 1, 'nothing is replayed on later returns');
});

test('only the newest of several pieces of work held while hidden runs', () => {
  const doc = fakeDocument({ hidden: true });
  const gate = createVisibleGate({ doc });
  const first = counter();
  const second = counter();
  gate.run(first);
  gate.run(second);
  doc.setHidden(false);
  assert.equal(first.calls, 0);
  assert.equal(second.calls, 1);
});
