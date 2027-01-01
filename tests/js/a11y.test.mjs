import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  announceChanges, ariaPressed, createAnnouncer, focusableIn, keepChoiceFocus, progressAttrs,
  setProgress, trapFocus, wrapTarget,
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

// ── state semantics ────────────────────────────────────────────────────────

test('ariaPressed spells both states out (a missing attribute is not "off")', () => {
  assert.equal(ariaPressed(true), 'true');
  assert.equal(ariaPressed(false), 'false');
  assert.equal(ariaPressed(undefined), 'false');
});

test('progressAttrs describes a 0-100 progress bar with a whole, clamped value', () => {
  assert.deepEqual(progressAttrs(41.7, 'Room quiet so far'), {
    role: 'progressbar', 'aria-label': 'Room quiet so far',
    'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': '42',
  });
  assert.equal(progressAttrs(140, 'x')['aria-valuenow'], '100');
  assert.equal(progressAttrs(-3, 'x')['aria-valuenow'], '0');
  assert.equal(progressAttrs(NaN, 'x')['aria-valuenow'], '0');
});

test('setProgress updates the value and its spoken text', () => {
  const { h } = page();
  const bar = h('div', progressAttrs(0, 'Room quiet so far'));
  setProgress(bar, 50.4, '25 of 50 seconds');
  assert.equal(bar.getAttribute('aria-valuenow'), '50');
  assert.equal(bar.getAttribute('aria-valuetext'), '25 of 50 seconds');
  assert.equal(bar.getAttribute('aria-valuemax'), '100');
});

test('announceChanges speaks a changed state once and never the first reading', () => {
  const said = [];
  const report = announceChanges((text) => said.push(text));
  report('Quiet');                    // page load: not news
  report('Quiet');
  report('Hearing talk');
  report('Hearing talk');             // every later status tick
  report('Hearing talk');
  report('Quiet');
  assert.deepEqual(said, ['Hearing talk', 'Quiet']);
});

// ── keepChoiceFocus: a redraw must not drop the keyboard user to <body> ────

/** A filter row that, like the archive, rebuilds its chips on every redraw. */
function chipRow(names) {
  const { doc, h } = page();
  const row = h('div', {});
  const outside = h('button', { id: 'outside' });
  doc.body.append(row, outside);
  const redraw = (shown = names) => {
    for (const chip of [...row.children]) chip.remove();
    row.append(...shown.map((name) => h('button', { 'data-choice': name })));
  };
  redraw();
  const chip = (name) => row.children.find((c) => c.getAttribute('data-choice') === name);
  return { doc, row, outside, redraw, chip };
}

test('the chip that replaces the pressed one takes focus back after a redraw', () => {
  const { doc, row, redraw, chip } = chipRow(['device:all', 'device:kitchen']);
  const pressed = chip('device:kitchen');
  pressed.focus();
  keepChoiceFocus(row, redraw);
  assert.notEqual(chip('device:kitchen'), pressed, 'the row really was rebuilt');
  assert.equal(doc.activeElement, chip('device:kitchen'));
});

test('a redraw does not pull focus in from elsewhere on the page', () => {
  const { doc, row, outside, redraw } = chipRow(['device:all', 'device:kitchen']);
  outside.focus();
  keepChoiceFocus(row, redraw);   // e.g. a pushed comics-changed refresh
  assert.equal(doc.activeElement, outside);
});

test('a focused choice that the redraw removed moves focus nowhere else', () => {
  const { doc, row, redraw, chip } = chipRow(['arc:all', 'arc:7']);
  const gone = chip('arc:7');
  gone.focus();
  keepChoiceFocus(row, () => redraw(['arc:all']));
  assert.equal(doc.activeElement, gone, 'no other chip is focused in its place');
});
