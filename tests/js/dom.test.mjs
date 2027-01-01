import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

// dom.js only needs createElement/createTextNode; this stand-in records what
// el() does to a node so the tests run without a browser.
class FakeNode {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.nodeType = 1;
    this.attributes = {};
    this.children = [];
    this.listeners = {};
    this.className = '';
    this.textContent = '';
  }
  get id() { return this.attributes.id ?? ''; }
  set id(value) { this.attributes.id = value; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  append(...nodes) { this.children.push(...nodes); }
}

beforeEach(() => {
  globalThis.document = {
    createElement: (tag) => new FakeNode(tag),
    createTextNode: (text) => ({ nodeType: 3, textContent: String(text) }),
  };
});

const { el, labelFor, uid } = await import('../../server/web/static/js/dom.js');

test('el sets class, text, attributes and listeners', () => {
  let clicked = 0;
  const node = el('button', { class: 'a b', text: 'Go', type: 'button', onclick: () => { clicked += 1; } });
  assert.equal(node.tagName, 'BUTTON');
  assert.equal(node.className, 'a b');
  assert.equal(node.textContent, 'Go');
  assert.equal(node.getAttribute('type'), 'button');
  node.listeners.click();
  assert.equal(clicked, 1);
});

test('el skips null/false attributes and renders true as an empty attribute', () => {
  const node = el('input', { disabled: false, placeholder: null, readonly: true });
  assert.deepEqual(node.attributes, { readonly: '' });
});

test('el flattens children, drops empties and wraps strings as text nodes', () => {
  const child = el('span', {});
  const node = el('div', {}, 'hi', [child, null], false, 7);
  assert.deepEqual(node.children.map((c) => c.nodeType), [3, 1, 3]);
  assert.equal(node.children[0].textContent, 'hi');
  assert.equal(node.children[2].textContent, '7');
});

test('uid never repeats and carries its prefix', () => {
  const ids = new Set([uid('field'), uid('field'), uid('other')]);
  assert.equal(ids.size, 3);
  assert.ok([...ids][0].startsWith('field-'));
});

test('labelFor ties a label to its control by id', () => {
  const input = el('input', { type: 'text' });
  const label = labelFor(input, 'Device name', { class: 'sr-only' });
  assert.equal(label.tagName, 'LABEL');
  assert.ok(input.id, 'the control received an id');
  assert.equal(label.getAttribute('for'), input.id);
  assert.equal(label.className, 'sr-only');
  assert.equal(label.children[0].textContent, 'Device name');
});

test('labelFor keeps an id the control already has', () => {
  const input = el('input', { id: 'simInput' });
  assert.equal(labelFor(input, 'Try a line').getAttribute('for'), 'simInput');
  assert.equal(input.id, 'simInput');
});
