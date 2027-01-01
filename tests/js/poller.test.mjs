import assert from 'node:assert/strict';
import { beforeEach, afterEach, test } from 'node:test';

import {
  createBackoff, createPoller, interpolateSilence, switchOnConnection,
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
beforeEach((t) => { timers = t.mock.timers; timers.enable({ apis: ['setInterval'] }); });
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
