import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  associateLabels, createAnnouncer, focusableIn, trapFocus, wrapTarget,
} from '../../server/web/static/js/a11y.js';

// ── a small stand-in DOM: enough tree, attributes, focus and key events ────
class FakeElement {
  constructor(doc, tag, attrs = {}, children = []) {
    this.ownerDocument = doc;
    this.tagName = tag.toUpperCase();
    this.attributes = {};
    this.children = [];
    this.parentElement = null;
    this.textContent = '';
    this.className = '';
    for (const [k, v] of Object.entries(attrs)) this.setAttribute(k, v);
    this.append(...children);
  }
  get id() { return this.attributes.id ?? ''; }
  set id(value) { this.attributes.id = value; }
  get inert() { return this.hasAttribute('inert'); }
  set inert(on) { if (on) this.setAttribute('inert', ''); else this.removeAttribute('inert'); }
  get disabled() { return this.hasAttribute('disabled'); }
  get hidden() { return this.hasAttribute('hidden'); }
  get type() { return this.attributes.type ?? ''; }
  get isConnected() { return this === this.ownerDocument.body || !!this.parentElement?.isConnected; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  hasAttribute(name) { return name in this.attributes; }
  removeAttribute(name) { delete this.attributes[name]; }
  append(...nodes) { for (const n of nodes) { n.parentElement = this; this.children.push(n); } }
  remove() {
    const siblings = this.parentElement.children;
    siblings.splice(siblings.indexOf(this), 1);
    this.parentElement = null;
  }
  contains(node) { for (let n = node; n; n = n.parentElement) if (n === this) return true; return false; }
  closest(tag) {
    for (let n = this; n; n = n.parentElement) if (n.tagName === tag.toUpperCase()) return n;
    return null;
  }
  matches(selector) {
    return selector.split(',').some((part) => {
      const [, tag, attr] = part.trim().match(/^([a-z]*)(?:\[([\w-]+)\])?$/);
      return (!tag || this.tagName === tag.toUpperCase()) && (!attr || this.hasAttribute(attr));
    });
  }
  querySelectorAll(selector) {
    const found = [];
    const walk = (node) => {
      for (const child of node.children) {
        if (child.matches(selector)) found.push(child);
        walk(child);
      }
    };
    walk(this);
    return found;
  }
  focus() { this.ownerDocument.activeElement = this; }
}

function fakeDocument() {
  const listeners = [];
  const doc = {
    activeElement: null,
    createElement: (tag) => new FakeElement(doc, tag),
    addEventListener: (type, fn) => listeners.push(fn),
    removeEventListener: (type, fn) => listeners.splice(listeners.indexOf(fn), 1),
    /** Dispatch a keydown; returns true when a handler called preventDefault. */
    press(key, { shiftKey = false } = {}) {
      let prevented = false;
      const event = { key, shiftKey, preventDefault: () => { prevented = true; }, stopPropagation() {} };
      for (const fn of [...listeners]) fn(event);
      return prevented;
    },
    listenerCount: () => listeners.length,
  };
  doc.body = new FakeElement(doc, 'body');
  doc.activeElement = doc.body;
  return doc;
}

function page() {
  const doc = fakeDocument();
  const h = (tag, attrs, ...children) => new FakeElement(doc, tag, attrs, children);
  return { doc, h };
}

function dialogPage() {
  const { doc, h } = page();
  const opener = h('button', { id: 'opener' });
  const background = h('main', {}, opener);
  const first = h('input', { id: 'first' });
  const last = h('button', { id: 'last' });
  const dialog = h('div', { id: 'dialog' }, h('p', {}), first, h('button', { disabled: '' }), last);
  doc.body.append(background, dialog);
  opener.focus();
  return { doc, h, opener, background, dialog, first, last };
}

// ── focusableIn ────────────────────────────────────────────────────────────

test('focusableIn lists controls in order and skips the unreachable ones', () => {
  const { h } = page();
  const box = h('div', {},
    h('a', { href: '/x', id: 'link' }),
    h('a', { id: 'anchor-without-href' }),
    h('button', { id: 'ok' }),
    h('button', { id: 'off', disabled: '' }),
    h('input', { id: 'secret', type: 'hidden' }),
    h('div', { hidden: '' }, h('button', { id: 'in-hidden-parent' })),
    h('span', { id: 'skipped', tabindex: '-1' }),
    h('span', { id: 'custom', tabindex: '0' }),
    h('select', { id: 'pick' }));
  assert.deepEqual(focusableIn(box).map((n) => n.id), ['link', 'ok', 'custom', 'pick']);
});

// ── wrapTarget: where Tab must go to stay inside ──────────────────────────

test('wrapTarget only intervenes at the edges', () => {
  const { dialog, first, last, opener } = dialogPage();
  const items = [first, last];
  assert.equal(wrapTarget(dialog, items, first, false), null, 'Tab from first moves natively');
  assert.equal(wrapTarget(dialog, items, last, false), first, 'Tab from last wraps to first');
  assert.equal(wrapTarget(dialog, items, first, true), last, 'Shift+Tab from first wraps to last');
  assert.equal(wrapTarget(dialog, items, opener, false), first, 'focus outside is pulled in');
  assert.equal(wrapTarget(dialog, items, opener, true), last);
  assert.equal(wrapTarget(dialog, [], opener, false), dialog, 'nothing focusable: hold the container');
});

// ── trapFocus ──────────────────────────────────────────────────────────────

test('trapFocus moves focus in, wraps Tab, and restores focus on release', () => {
  const { doc, dialog, opener, first, last } = dialogPage();
  const release = trapFocus(dialog, { doc });
  assert.equal(doc.activeElement, first);

  assert.equal(doc.press('Tab'), false, 'mid-dialog Tab is left to the browser');
  last.focus();
  assert.equal(doc.press('Tab'), true);
  assert.equal(doc.activeElement, first);
  assert.equal(doc.press('Tab', { shiftKey: true }), true);
  assert.equal(doc.activeElement, last);

  release();
  assert.equal(doc.activeElement, opener);
  assert.equal(doc.listenerCount(), 0);
  assert.equal(doc.press('Tab'), false, 'released traps no longer interfere');
});

test('trapFocus honours initialFocus and calls onEscape', () => {
  const { doc, dialog, last } = dialogPage();
  let escaped = 0;
  trapFocus(dialog, { doc, initialFocus: last, onEscape: () => { escaped += 1; } });
  assert.equal(doc.activeElement, last);
  assert.equal(doc.press('Escape'), true);
  assert.equal(escaped, 1);
});

test('Escape is left alone when the dialog cannot be dismissed', () => {
  const { doc, dialog } = dialogPage();
  trapFocus(dialog, { doc });
  assert.equal(doc.press('Escape'), false);
});

test('trapFocus makes the rest of the page inert and undoes only that', () => {
  const { doc, h, dialog, background } = dialogPage();
  const alreadyInert = h('aside', { inert: '' });
  doc.body.append(alreadyInert);
  const release = trapFocus(dialog, { doc });
  assert.equal(background.inert, true);
  assert.equal(dialog.inert, false);
  release();
  assert.equal(background.inert, false);
  assert.equal(alreadyInert.inert, true, 'a region that was inert before stays inert');
});

test('focus that fell out of the dialog (a re-render) is pulled back on Tab', () => {
  const { doc, dialog, first } = dialogPage();
  trapFocus(dialog, { doc });
  doc.body.focus();
  assert.equal(doc.press('Tab'), true);
  assert.equal(doc.activeElement, first);
});

test('only the topmost of two stacked traps handles keys', () => {
  const { doc, h, dialog, first } = dialogPage();
  const inner = h('button', { id: 'inner' });
  const top = h('div', {}, inner);
  doc.body.append(top);
  const closed = [];
  const releaseLower = trapFocus(dialog, { doc, onEscape: () => closed.push('lower') });
  const releaseTop = trapFocus(top, { doc, onEscape: () => closed.push('top') });
  assert.equal(doc.activeElement, inner);
  doc.press('Tab');
  assert.equal(doc.activeElement, inner, 'the lower trap did not steal focus');
  doc.press('Escape');
  assert.deepEqual(closed, ['top']);

  releaseTop();
  assert.equal(doc.activeElement, first, 'focus returns to where it was in the lower dialog');
  assert.equal(dialog.inert, false);
  doc.press('Escape');
  assert.deepEqual(closed, ['top', 'lower']);
  releaseLower();
});

test('release does not focus an opener that left the page', () => {
  const { doc, dialog, opener, first } = dialogPage();
  const release = trapFocus(dialog, { doc });
  opener.remove();
  release();
  assert.equal(doc.activeElement, first);
});

// ── createAnnouncer ────────────────────────────────────────────────────────

test('the announcer writes into one polite live region', () => {
  const { doc } = page();
  const { announce } = createAnnouncer(doc);
  announce('Token copied');
  announce('Saved');
  assert.equal(doc.body.children.length, 1);
  const region = doc.body.children[0];
  assert.equal(region.getAttribute('aria-live'), 'polite');
  assert.equal(region.getAttribute('role'), 'status');
  assert.equal(region.className, 'sr-only');
  assert.equal(region.textContent, 'Saved');
});

test('urgent messages go to a separate assertive region', () => {
  const { doc } = page();
  const { announce } = createAnnouncer(doc);
  announce('Saved');
  announce('Dashboard offline', { assertive: true });
  const [polite, assertive] = doc.body.children;
  assert.equal(assertive.getAttribute('aria-live'), 'assertive');
  assert.equal(assertive.getAttribute('role'), 'alert');
  assert.equal(assertive.textContent, 'Dashboard offline');
  assert.equal(polite.textContent, 'Saved');
});

test('a live region stays audible while a dialog is open', () => {
  const { doc, dialog } = dialogPage();
  const { announce } = createAnnouncer(doc);
  announce('Saved');
  const region = doc.body.children.at(-1);
  const release = trapFocus(dialog, { doc });
  assert.equal(region.inert, false, 'inert content is hidden from screen readers');
  release();
});

// ── associateLabels ────────────────────────────────────────────────────────

test('a label followed by its control gets for/id (flat wizard layout)', () => {
  const { h } = page();
  const url = h('input', {});
  const model = h('input', { id: 'model' });
  const labels = [h('label', {}), h('label', {})];
  const root = h('div', {}, labels[0], url, labels[1], model);
  assert.equal(associateLabels(root), 2);
  assert.ok(url.id);
  assert.equal(labels[0].getAttribute('for'), url.id);
  assert.equal(labels[1].getAttribute('for'), 'model', 'an existing id is reused');
});

test('a label in a header row finds the control of its field (settings layout)', () => {
  const { h } = page();
  const label = h('label', {});
  const select = h('select', {});
  const row = h('div', {}, h('div', {}, label, h('span', {})), h('div', {}, select), h('p', {}));
  associateLabels(h('div', {}, row));
  assert.equal(label.getAttribute('for'), select.id);
});

test('labels and controls that are already named are left alone', () => {
  const { h } = page();
  const wrapped = h('input', { type: 'checkbox' });
  const wrapping = h('label', {}, wrapped);
  const explicit = h('label', { for: 'x' });
  const x = h('input', { id: 'x' });
  const ariaNamed = h('input', { 'aria-label': 'Access token' });
  const stray = h('label', {});
  const root = h('div', {}, wrapping, explicit, x, stray, ariaNamed);
  assert.equal(associateLabels(root), 0);
  assert.equal(wrapping.hasAttribute('for'), false);
  assert.equal(stray.hasAttribute('for'), false);
  assert.equal(wrapped.id, '');
});

test('a caption for a button group does not grab a far-away input', () => {
  const { h } = page();
  const caption = h('label', {});
  const far = h('input', {});
  const root = h('div', {},
    h('section', {}, h('div', {}, h('div', {}, caption)), h('button', {})),
    h('section', {}, far));
  assert.equal(associateLabels(root), 0);
  assert.equal(caption.hasAttribute('for'), false);
});

test('associateLabels is idempotent', () => {
  const { h } = page();
  const input = h('input', {});
  const root = h('div', {}, h('label', {}), input);
  assert.equal(associateLabels(root), 1);
  const id = input.id;
  assert.equal(associateLabels(root), 0);
  assert.equal(input.id, id);
});
