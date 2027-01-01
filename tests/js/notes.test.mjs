import assert from 'node:assert/strict';
import { test } from 'node:test';

import { NOTES_MAX, noteCountLabel, pushNote, seedNotes } from '../../server/web/static/js/notes.js';

const note = (id) => ({ id, scrambled_text: `note ${id}`, timestamp: id, duration_seconds: 1 });

test('the first note is counted as "1 note"', () => {
  const notes = pushNote([], note(1));
  assert.equal(notes.length, 1);
  assert.equal(noteCountLabel(notes.length), '1 note');
});

test('counts are plural otherwise', () => {
  assert.equal(noteCountLabel(0), '0 notes');
  assert.equal(noteCountLabel(2), '2 notes');
});

test('the newest note goes first and the input is not mutated', () => {
  const before = [note(1)];
  const after = pushNote(before, note(2));
  assert.deepEqual(after.map((n) => n.id), [2, 1]);
  assert.deepEqual(before.map((n) => n.id), [1]);
});

test('the list never exceeds the cap and drops the oldest', () => {
  let notes = [];
  for (let id = 1; id <= 120; id += 1) notes = pushNote(notes, note(id));
  assert.equal(NOTES_MAX, 50);
  assert.equal(notes.length, 50);
  assert.equal(notes[0].id, 120);
  assert.equal(notes.at(-1).id, 71);
  assert.equal(pushNote([note(1), note(2)], note(3), 2).length, 2);
});

test('a note already in the list is not added twice', () => {
  const notes = pushNote([note(1)], note(1));
  assert.equal(notes.length, 1);
});

test('seeding from the server (oldest first) keeps the newest, newest first', () => {
  const rows = Array.from({ length: 60 }, (_, i) => note(i + 1));
  const notes = seedNotes(rows);
  assert.equal(notes.length, 50);
  assert.equal(notes[0].id, 60);
  assert.equal(notes.at(-1).id, 11);
});

test('seeding keeps notes that arrived live before the seed landed', () => {
  const notes = seedNotes([note(1), note(2)], [note(3), note(2)]);
  assert.deepEqual(notes.map((n) => n.id), [3, 2, 1]);
});

test('seeding tolerates a non-list response', () => {
  assert.deepEqual(seedNotes(null), []);
});

// ── dashboard action helpers (live in views/dashboard.js beside their buttons) ──
const { errorText, withBusy } = await import('../../server/web/static/js/views/dashboard.js');
const { ApiError } = await import('../../server/web/static/js/api.js');

function fakeButton(label = 'New comic') {
  const attrs = {};
  return {
    disabled: false,
    textContent: label,
    attrs,
    setAttribute: (k, v) => { attrs[k] = v; },
    removeAttribute: (k) => { delete attrs[k]; },
  };
}

test('withBusy disables the button and marks it busy while the action is in flight', async () => {
  const button = fakeButton();
  let release;
  const running = withBusy(button, () => new Promise((resolve) => { release = resolve; }), { busyLabel: 'Working…' });
  assert.equal(button.disabled, true);
  assert.equal(button.attrs['aria-busy'], 'true');
  assert.equal(button.textContent, 'Working…');
  release('done');
  assert.equal(await running, 'done');
  assert.equal(button.disabled, false);
  assert.ok(!('aria-busy' in button.attrs));
  assert.equal(button.textContent, 'New comic');
});

test('withBusy ignores a second click while busy', async () => {
  const button = fakeButton();
  let calls = 0;
  let release;
  const first = withBusy(button, () => { calls += 1; return new Promise((resolve) => { release = resolve; }); });
  await withBusy(button, () => { calls += 1; });
  release();
  await first;
  assert.equal(calls, 1);
});

test('withBusy restores the button and reports which action failed instead of throwing', async () => {
  const button = fakeButton('\n  New comic\n');
  const seen = [];
  await withBusy(button, () => { throw new ApiError(500, { detail: 'LLM unreachable' }); },
    { busyLabel: 'Working\u2026', onError: (e, action) => seen.push(`${action}: ${errorText(e)}`) });
  assert.deepEqual(seen, ['New comic: LLM unreachable']);
  assert.equal(button.disabled, false);
  assert.ok(!('aria-busy' in button.attrs));
});

test('errorText prefers the server detail lines over "HTTP 500"', () => {
  assert.equal(errorText(new ApiError(422, { detail: { errors: ['a is bad', 'b is bad'] } })), 'a is bad \u2014 b is bad');
  assert.equal(errorText(new ApiError(500, null)), 'HTTP 500');
  assert.equal(errorText(new TypeError('Failed to fetch')), 'Failed to fetch');
  assert.equal(errorText('plain'), 'plain');
});
