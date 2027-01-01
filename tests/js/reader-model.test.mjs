import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  arcStep, buildIssues, clampIndex, indexOfIssue, keyTarget, panelSources, parseIssueHash,
  visibleArcs,
} from '../../server/web/static/js/reader-model.js';

const ARCS = [
  { id: 1, device_id: 'kitchen', comics: [{ issue_number: 1 }, { issue_number: 2 }] },
  { id: 2, device_id: 'den', comics: [{ issue_number: 3 }] },
  { id: 3, device_id: 'kitchen', comics: [{ issue_number: 4 }, { issue_number: 5 }] },
];
const ISSUES = buildIssues(ARCS);
const key = (k, extra = {}) => ({ key: k, target: { tagName: 'BODY' }, ...extra });

test('buildIssues flattens arcs in order and links each issue to its arc', () => {
  assert.deepEqual(ISSUES.map((c) => c.issue_number), [1, 2, 3, 4, 5]);
  assert.equal(ISSUES[2].arc, ARCS[1]);
});

test('visibleArcs scopes to one device, or all when unfiltered', () => {
  assert.deepEqual(visibleArcs(ARCS, 'kitchen').map((a) => a.id), [1, 3]);
  assert.equal(visibleArcs(ARCS, null).length, 3);
});

test('clampIndex keeps the index inside the list', () => {
  assert.equal(clampIndex(-3, 5), 0);
  assert.equal(clampIndex(9, 5), 4);
  assert.equal(clampIndex(2, 5), 2);
});

test('clampIndex on an empty list does not throw and reports no issue', () => {
  assert.equal(clampIndex(0, 0), -1);
  assert.equal(clampIndex(NaN, 5), 0);
});

test('arcStep jumps to the first issue of the neighbouring arc', () => {
  assert.equal(arcStep(ARCS, ISSUES, 0, 1), 2);
  assert.equal(arcStep(ARCS, ISSUES, 4, -1), 2);
});

test('arcStep stays put at either end of the shelf', () => {
  assert.equal(arcStep(ARCS, ISSUES, 0, -1), -1);
  assert.equal(arcStep(ARCS, ISSUES, 4, 1), -1);
});

test('arcStep on an empty issue list does not throw', () => {
  assert.equal(arcStep([], [], 0, 1), -1);
  assert.equal(arcStep(ARCS, [], 0, -1), -1);
});

test('arrow, Home and End keys page through issues', () => {
  assert.equal(keyTarget(key('ArrowLeft'), 2, 5), 1);
  assert.equal(keyTarget(key('ArrowRight'), 2, 5), 3);
  assert.equal(keyTarget(key('Home'), 2, 5), 0);
  assert.equal(keyTarget(key('End'), 2, 5), 4);
  assert.equal(keyTarget(key('ArrowLeft'), 0, 5), 0);   // clamped
  assert.equal(keyTarget(key('a'), 2, 5), null);
});

test('key handling ignores Alt/Meta/Ctrl so browser shortcuts keep working', () => {
  for (const modifier of ['altKey', 'metaKey', 'ctrlKey']) {
    assert.equal(keyTarget(key('ArrowLeft', { [modifier]: true }), 2, 5), null, modifier);
  }
});

test('key handling ignores an empty list, form controls and an open lightbox', () => {
  assert.equal(keyTarget(key('ArrowRight'), 0, 0), null);
  assert.equal(keyTarget(key('End'), 0, 0), null);
  assert.equal(keyTarget(key('ArrowRight', { target: { tagName: 'SELECT' } }), 2, 5), null);
  assert.equal(keyTarget(key('ArrowRight', { target: { tagName: 'INPUT' } }), 2, 5), null);
  assert.equal(keyTarget(key('ArrowRight'), 2, 5, { lightboxOpen: true }), null);
  assert.equal(keyTarget({ key: 'ArrowRight' }, 2, 5), 3);   // no target at all
});

test('parseIssueHash reads #12 and rejects anything else', () => {
  assert.equal(parseIssueHash('#12'), 12);
  assert.equal(parseIssueHash(''), undefined);
  assert.equal(parseIssueHash('#abc'), undefined);
});

test('indexOfIssue finds a deep-linked issue or reports -1', () => {
  assert.equal(indexOfIssue(ISSUES, 4), 3);
  assert.equal(indexOfIssue(ISSUES, 99), -1);
  assert.equal(indexOfIssue([], undefined), -1);
});

// ── raw panel art: which PNGs to ask the server for ────────────────────────
test('without a list of saved panel images every panel is probed', () => {
  assert.deepEqual(panelSources({ issue_number: 7, panel_count: 3 }), [
    { index: 1, src: '/api/comics/7/panel1.png' },
    { index: 2, src: '/api/comics/7/panel2.png' },
    { index: 3, src: '/api/comics/7/panel3.png' },
  ]);
});

test('a comic that lists its saved panel images is asked for exactly those', () => {
  const comic = { issue_number: 7, panel_count: 3, panel_images: [1, 3] };
  assert.deepEqual(panelSources(comic).map((p) => p.index), [1, 3]);
  assert.deepEqual(panelSources({ ...comic, panel_images: [] }), []);   // procedural page: no request, no 404
});

test('a comic without a panel count has no panel art to ask for', () => {
  assert.deepEqual(panelSources({ issue_number: 7 }), []);
  assert.deepEqual(panelSources({ issue_number: 7, panel_count: null }), []);
});
