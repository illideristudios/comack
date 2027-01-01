/**
 * The real page modules over a small stand-in DOM, server and event socket:
 * what the dashboard shows after an event, and what Settings sends.
 */
import assert from 'node:assert/strict';
import { mock, test } from 'node:test';

// Before any import: pollers and reconnects must not keep the process alive.
mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });

class Node {
  constructor(tag = 'div') {
    this.tagName = tag.toUpperCase();
    this.nodeType = 1;
    this.attributes = {};
    this.childNodes = [];
    this.listeners = {};
    this.dataset = {};
    this.style = {};
    this.hidden = false;
    this.className = '';
    this.ownText = '';
    const classes = new Set();
    this.classList = {
      add: (name) => classes.add(name),
      remove: (name) => classes.delete(name),
      contains: (name) => classes.has(name),
      toggle: (name, on = !classes.has(name)) => (on ? classes.add(name) : classes.delete(name)),
    };
  }
  get id() { return this.attributes.id ?? ''; }
  set id(value) { this.attributes.id = value; }
  get firstElementChild() { return this.childNodes.find((n) => n.nodeType === 1) ?? null; }
  get options() { return this.childNodes; }
  get textContent() { return this.ownText + this.childNodes.map((n) => n.textContent).join(' '); }
  set textContent(text) { this.ownText = String(text); this.childNodes = []; }
  get innerText() { return this.textContent; }
  set innerText(text) { this.textContent = text; }
  // A <select> behaves like a browser's: no match selects nothing, and with
  // no option marked selected the first one is shown.
  get value() {
    if (this.tagName !== 'SELECT') return this.attributes.value ?? '';
    const chosen = this.chosen === undefined
      ? this.options.find((o) => 'selected' in o.attributes) ?? this.options[0] : this.chosen;
    return chosen?.attributes.value ?? '';
  }
  set value(value) {
    if (this.tagName === 'SELECT') this.chosen = this.options.find((o) => o.attributes.value === value) ?? null;
    else this.attributes.value = String(value);
  }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (name === 'checked') this.checked = true;
  }
  getAttribute(name) { return this.attributes[name] ?? null; }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener(type, fn) { (this.listeners[type] ??= []).push(fn); }
  removeEventListener() {}
  fire(type) { return Promise.all((this.listeners[type] ?? []).map((fn) => fn({ target: this }))); }
  append(...nodes) { this.childNodes.push(...nodes); }
  replaceChildren(...nodes) { this.ownText = ''; this.childNodes = nodes; if (this.tagName === 'SELECT') this.chosen = undefined; }
  remove() {}
  focus() {}
  contains() { return false; }
  closest() { return this; }
  querySelector(selector) { return selector.startsWith('#') ? byId(selector.slice(1)) : null; }
  querySelectorAll() { return []; }
}

const page = new Map();
function byId(id) {
  if (!page.has(id)) page.set(id, new Node());
  return page.get(id);
}
function find(node, matches) {
  if (matches(node)) return node;
  for (const child of node.childNodes ?? []) {
    const hit = find(child, matches);
    if (hit) return hit;
  }
  return null;
}

const windowEvents = new EventTarget();
globalThis.document = Object.assign(new Node('document'), {
  hidden: false, body: new Node('body'), activeElement: null, getElementById: byId,
  createElement: (tag) => new Node(tag),
  createTextNode: (text) => ({ nodeType: 3, textContent: String(text) }),
});
globalThis.window = {
  location: { protocol: 'http:', host: 'comack.test', reload() {} },
  addEventListener: windowEvents.addEventListener.bind(windowEvents),
  dispatchEvent: windowEvents.dispatchEvent.bind(windowEvents),
};
Object.defineProperty(globalThis, 'localStorage', { value: { getItem: () => null }, configurable: true });
let socket = null;
globalThis.WebSocket = class {
  constructor() { this.readyState = 1; socket = this; }
  send() {}
  close() {}
};

// ── the server ──────────────────────────────────────────────────────────
const note = (id) => ({ id, scrambled_text: `note ${id}`, timestamp: id, duration_seconds: 1 });
const sneaky = (over = {}) => ({
  is_speaking: false, current_silence_seconds: 1, required_silence_seconds: 50, silence_progress_pct: 2,
  has_stealth_comic: false, ...over,
});
const server = {
  '/api/status': { identity: { hostname: 'h', port: 1, display: 'd' }, stages: { stt_fabricating: false }, sneaky: sneaky() },
  '/api/config': { values: { ONBOARDED: true }, fields: {} },
  '/api/plugins': { demo_mode: false, stages: {} },
  '/api/devices': { devices: [], unregistered_connections: [] },
  '/api/transcripts/recent': [],
  '/api/prompts': [],
  '/api/arcs': [],
  '/api/comics/history': [],
};
const patches = [];
let slow = null;   // { path, until }: while set, a GET of `path` is answered as of now, but only once `until` resolves
globalThis.fetch = async (path, { method = 'GET', body } = {}) => {
  let answer = server[path.split('?')[0]] ?? {};
  if (method === 'PATCH') {
    const updates = JSON.parse(body);
    patches.push(updates);
    Object.assign(server['/api/config'].values, updates);
    answer = { results: Object.fromEntries(Object.keys(updates).map((k) => [k, 'applied'])), notes: [] };
  }
  answer = structuredClone(answer);
  if (slow?.path === path) await slow.until;
  return { ok: true, status: 200, json: async () => answer };
};
const settle = async () => { for (let i = 0; i < 5; i += 1) await new Promise((resolve) => { setImmediate(resolve); }); };
const push = async (event) => { socket.onmessage({ data: JSON.stringify(event) }); await settle(); };

await import('../../server/web/static/js/main.js');
await settle();
const { initSettings } = await import('../../server/web/static/js/views/settings.js');
const { initOnboarding } = await import('../../server/web/static/js/views/onboarding.js');

// ── live updates ────────────────────────────────────────────────────────
for (const event of ['STAGES_CHECKED', 'INIT_SNAPSHOT']) {
  test(`${event} re-reads whether speech is being made up`, async () => {
    const banner = byId('sttFabricatingBanner');
    server['/api/status'].stages.stt_fabricating = true;
    banner.hidden = true;
    await push({ event });
    assert.equal(banner.hidden, false);
    server['/api/status'].stages.stt_fabricating = false;
    await push({ event });
    assert.equal(banner.hidden, true);
  });
}

test('a status answer from before the check, arriving last, does not hide the warning', async () => {
  const banner = byId('sttFabricatingBanner');
  let release;
  slow = { path: '/api/status', until: new Promise((resolve) => { release = resolve; }) };
  await push({ event: 'INIT_SNAPSHOT' });            // asked while the check still runs: "not made up"
  slow = null;
  server['/api/status'].stages.stt_fabricating = true;
  await push({ event: 'STAGES_CHECKED' });
  assert.equal(banner.hidden, false);
  release();
  await settle();
  assert.equal(banner.hidden, false);
  server['/api/status'].stages.stt_fabricating = false;
});

test("another room's queued comic leaves the house card alone", async () => {
  const held = { has_stealth_comic: true, pending_issue_number: 7 };
  await push({ event: 'INIT_SNAPSHOT', sneaky_status: sneaky({ device_id: 'default' }) });
  await push({ event: 'NEW_COMIC_QUEUED', status: sneaky({ device_id: 'kitchen', ...held }) });
  assert.equal(byId('sneakyBadge').innerText, 'Waiting');
  await push({ event: 'NEW_COMIC_QUEUED', status: sneaky({ device_id: 'default', ...held }) });
  assert.equal(byId('sneakyBadge').innerText, 'Holding');
  await push({ event: 'NEW_COMIC_QUEUED', status: sneaky() });
  assert.equal(byId('sneakyBadge').innerText, 'Waiting', 'a status without a device is the house');
});

test('notes missed while the socket was down appear on reconnect, once and newest first', async () => {
  for (const id of [1, 2]) await push({ event: 'NEW_TRANSCRIPT', transcript: note(id) });
  server['/api/transcripts/recent'] = [note(2), note(3), note(4)];   // 1 went into a comic meanwhile
  await push({ event: 'INIT_SNAPSHOT' });
  const shown = byId('transcriptList').childNodes.map((n) => n.textContent.match(/note \d+/)[0]);
  assert.deepEqual(shown, ['note 4', 'note 3', 'note 2', 'note 1']);
  assert.equal(byId('transcriptCount').textContent, '4 notes');
});

// ── settings ────────────────────────────────────────────────────────────
const BUILTIN = { source: 'builtin', dist: 'comack', version: '1' };

async function openSettings(name, value, { choices, stage, error } = {}) {
  const field = { value_type: 'enum', choices, runtime_adjustable: true };
  server['/api/config'] = { values: { [name]: value }, fields: { [name]: field } };
  server['/api/plugins'] = {
    demo_mode: false,
    stage_errors: error ? { [stage]: error } : {},
    stages: { [stage]: { setting: name, selected: value, resolved: value,
      available: choices.map((choice) => ({ name: choice, ...BUILTIN })) } },
  };
  page.set('saveSettings', new Node('button'));   // the previous view's listeners go with it
  initSettings(new Node(), structuredClone(server['/api/config']));
  await settle();
  const groups = byId('settingsGroups');
  return { select: find(groups, (n) => n.id === `setting-${name}`), line: find(groups, (n) => n.id === `setting-${name}-running`) };
}

test('a selected plugin that is not installed is its own option, so auto can be saved over it', async () => {
  const { select } = await openSettings('STT_BACKEND', 'wisper', { choices: ['auto', 'whisper'], stage: 'stt' });
  assert.equal(select.value, 'wisper');
  assert.equal(select.options.find((o) => o.attributes.value === 'wisper').textContent, 'wisper (not installed)');
  select.value = 'auto';
  await select.fire('change');
  await byId('saveSettings').fire('click');
  assert.deepEqual(patches.at(-1), { STT_BACKEND: 'auto' });
  assert.equal(select.value, 'auto');
  assert.deepEqual(select.options.map((o) => o.attributes.value), ['auto', 'whisper'], 'the repaired value is gone');
});

test('a module that failed to start shows why instead of "Running"', async () => {
  const error = 'IMAGE_BACKEND=acme: RuntimeError: no licence file';
  const { line } = await openSettings('IMAGE_BACKEND', 'acme', { choices: ['acme', 'auto'], stage: 'image', error });
  assert.ok(line.textContent.includes(error), line.textContent);
  assert.doesNotMatch(line.textContent, /Running/);
});

test('a module found broken by a later check says so without a save or a reload', async () => {
  const { line } = await openSettings('IMAGE_BACKEND', 'acme', { choices: ['acme', 'auto'], stage: 'image' });
  assert.match(line.textContent, /Running acme/);
  let release;
  slow = { path: '/api/plugins', until: new Promise((resolve) => { release = resolve; }) };
  await push({ event: 'STAGES_CHECKED' });           // an answer from before the failure is known, held back
  slow = null;
  server['/api/plugins'].stage_errors = { image: 'no licence file' };
  await push({ event: 'STAGES_CHECKED' });
  assert.match(line.textContent, /Not working .* no licence file/);
  release();
  await settle();
  assert.match(line.textContent, /Not working .* no licence file/, 'the older answer does not win');
});

// ── consent ─────────────────────────────────────────────────────────────
test('the consent step says what really happens to speech', () => {
  initOnboarding({ values: {} }, { onComplete() {} });
  const root = byId('onboarding-root');
  const next = find(root, (n) => n.tagName === 'BUTTON' && n.textContent === 'Next');
  for (let i = 0; i < 4; i += 1) next.fire('click');
  const text = root.textContent;
  assert.match(text, /Consent to capture/);
  for (const claim of [
    /while a device is connected, speech is detected continuously/i,
    /held in memory and transcribed on this server/i,
    /about every 10 seconds to listen for a secret phrase/i,
    /scrambled and sent to the LLM you configured/i,
    /lines .* are stored/i,
    /sneaky mode only delays when a finished comic is shown/i,
    /secret phrase only makes the display refresh/i,
    /only some of the words are swapped/i,
    /names and facts can survive/i,
  ]) assert.match(text, claim);
  assert.doesNotMatch(text, /nothing is recorded|when sneaky mode is on|implausible|impossible/i);
});
