import assert from 'node:assert/strict';
import { afterEach, beforeEach, test } from 'node:test';

import { INFO_DWELL_MS, createNotifier } from '../../server/web/static/js/notices.js';

// ── just enough DOM for dom.js el() ────────────────────────────────────────
class FakeNode {
  constructor(tag) {
    this.nodeType = 1;
    this.tagName = tag.toUpperCase();
    this.attrs = {};
    this.children = [];
    this.handlers = {};
    this.parent = null;
    this.className = '';
  }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  addEventListener(name, fn) { this.handlers[name] = fn; }
  append(...nodes) { for (const n of nodes) { n.parent = this; this.children.push(n); } }
  remove() {
    this.parent.children.splice(this.parent.children.indexOf(this), 1);
    this.parent = null;
  }
  get text() { return this.children.map((c) => c.text).join(''); }
  find(tag) {
    for (const c of this.children) {
      if (c.tagName === tag.toUpperCase()) return c;
      const deeper = c.find?.(tag);
      if (deeper) return deeper;
    }
    return null;
  }
}

let timers;
let body;
beforeEach((t) => {
  timers = t.mock.timers;
  timers.enable({ apis: ['setTimeout'] });
  body = new FakeNode('body');
  globalThis.document = {
    body,
    createElement: (tag) => new FakeNode(tag),
    createTextNode: (text) => ({ nodeType: 3, text }),
  };
});
afterEach(() => { timers.reset(); delete globalThis.document; });

const notices = () => body.children[0].children;

test('notices go into one polite live region, created on first use', () => {
  const notify = createNotifier();
  assert.equal(body.children.length, 0);
  notify('Nothing is waiting.', 'info');
  notify('Still nothing.', 'info');
  assert.equal(body.children.length, 1);
  assert.equal(body.children[0].attrs['aria-live'], 'polite');
  assert.deepEqual(notices().map((n) => n.text), ['Nothing is waiting.', 'Still nothing.']);
});

test('an info notice clears itself after its dwell', () => {
  const notify = createNotifier();
  notify('Nothing is waiting.', 'info');
  timers.tick(INFO_DWELL_MS - 1);
  assert.equal(notices().length, 1);
  timers.tick(1);
  assert.equal(notices().length, 0);
});

test('an error notice stays until it is dismissed', () => {
  const notify = createNotifier();
  notify('New comic failed \u2014 HTTP 500');   // error is the default kind
  timers.tick(60 * 60 * 1000);                    // nobody was looking for an hour
  assert.equal(notices().length, 1);
  const [notice] = notices();
  assert.equal(notice.attrs.role, 'alert');
  const dismiss = notice.find('button');
  assert.equal(dismiss.attrs['aria-label'], 'Dismiss: New comic failed \u2014 HTTP 500');
  assert.equal(dismiss.attrs.type, 'button');
  dismiss.handlers.click();
  assert.equal(notices().length, 0);
});

test('dismissing one error leaves the others up', () => {
  const notify = createNotifier();
  notify('first');
  notify('second');
  notices()[0].find('button').handlers.click();
  assert.deepEqual(notices().map((n) => n.find('span').text), ['second']);
});
