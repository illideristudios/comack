/**
 * Battery-friendly timing primitives for the dashboard. Nothing here touches
 * the network or the DOM tree: a poller is an interval that sleeps while the
 * tab is hidden, a visible gate defers work a hidden tab does not need, a
 * backoff hands out reconnect delays, and the silence
 * interpolation lets the countdown tick locally between server updates.
 */

/**
 * Calls `fn` every `intervalMs` while started AND the document is visible.
 * Returning to a visible tab fires once straight away, then resumes.
 */
export function createPoller(fn, intervalMs, { doc = globalThis.document } = {}) {
  let timer = null;
  let running = false;
  const visible = () => !doc?.hidden;
  const arm = () => { if (timer === null) timer = setInterval(fn, intervalMs); };
  const disarm = () => { clearInterval(timer); timer = null; };
  const onVisibility = () => {
    if (!visible()) { disarm(); return; }
    fn();
    arm();
  };

  return {
    start({ immediate = false } = {}) {
      if (running) return this;
      running = true;
      doc?.addEventListener('visibilitychange', onVisibility);
      if (visible()) {
        if (immediate) fn();
        arm();
      }
      return this;
    },
    stop() {
      running = false;
      doc?.removeEventListener('visibilitychange', onVisibility);
      disarm();
    },
    /** Run now because something changed; a hidden tab catches up on return. */
    poke() {
      if (running && visible()) fn();
    },
    get running() { return running; },
  };
}

/**
 * Runs one poller while the event socket is up and another while it is down,
 * so HTTP polling is only ever a fallback. `subscribe` is ws.onConnectionStatus.
 */
export function switchOnConnection(subscribe, { connected, disconnected }) {
  return subscribe((state) => {
    const up = state === 'connected';
    (up ? disconnected : connected)?.stop();
    (up ? connected : disconnected)?.start({ immediate: true });
  });
}

/**
 * Work only a visible tab needs (repainting an image nobody can see). A
 * visible tab runs it at once; a hidden one holds the newest piece as stale
 * and runs it once on return, so a pushed event costs a hidden tab no fetch.
 */
export function createVisibleGate({ doc = globalThis.document } = {}) {
  let pending = null;
  doc?.addEventListener('visibilitychange', () => {
    if (doc.hidden || !pending) return;
    const work = pending;
    pending = null;
    work();
  });
  return {
    run(work) {
      if (doc?.hidden) pending = work;
      else work();
    },
    get stale() { return pending !== null; },
  };
}

/** Exponential reconnect delays: 2.5 s doubling to a 30 s cap, jittered down by up to 20%. */
export function createBackoff({ baseMs = 2500, maxMs = 30_000, jitter = 0.2, random = Math.random } = {}) {
  let attempt = 0;
  return {
    next() {
      const nominal = Math.min(maxMs, baseMs * 2 ** attempt);
      attempt += 1;
      return Math.round(nominal * (1 - jitter + jitter * random()));
    },
    reset() { attempt = 0; },
  };
}

/** The sneaky status as it would read `elapsedSeconds` after the server sent it. */
export function interpolateSilence(status, elapsedSeconds) {
  if (status.is_speaking) return status;
  const silence = status.current_silence_seconds + elapsedSeconds;
  const required = status.required_silence_seconds;
  return {
    ...status,
    current_silence_seconds: silence,
    silence_progress_pct: required > 0 ? Math.min(100, (silence / required) * 100) : 100,
  };
}
