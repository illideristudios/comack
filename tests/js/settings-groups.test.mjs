import assert from 'node:assert/strict';
import { test } from 'node:test';

import { GROUPS, groupFields } from '../../server/web/static/js/settings-groups.js';

const fieldsOf = (...names) => Object.fromEntries(names.map((name) => [name, { value_type: 'str' }]));

test('fields no group claims land in an Advanced group', () => {
  const fields = fieldsOf('LLM_URL', 'STT_BACKEND', 'IMAGE_BACKEND', 'DEMO_MODE');
  const groups = groupFields(GROUPS, fields);
  const advanced = groups.at(-1);
  assert.equal(advanced.id, 'advanced');
  assert.equal(advanced.title, 'Advanced');
  assert.deepEqual(advanced.fields, ['STT_BACKEND', 'IMAGE_BACKEND', 'DEMO_MODE']);
});

test('every server field is rendered exactly once', () => {
  const claimed = GROUPS.flatMap((g) => g.fields);
  const fields = fieldsOf(...claimed, 'DISPLAY_WIDTH', 'COLOR_BIN');
  const rendered = groupFields(GROUPS, fields).flatMap((g) => g.fields);
  assert.deepEqual([...rendered].sort(), Object.keys(fields).sort());
});

test('a group lists only the fields the server actually returned, in group order', () => {
  const groups = groupFields(GROUPS, fieldsOf('LLM_MODEL', 'LLM_URL'));
  const llm = groups.find((g) => g.id === 'llm');
  assert.deepEqual(llm.fields, ['LLM_URL', 'LLM_MODEL']);
  assert.equal(llm.test, 'llm');   // presentation metadata survives
});

test('no Advanced group when every field is claimed', () => {
  const groups = groupFields(GROUPS, fieldsOf('LLM_URL', 'HOST'));
  assert.ok(!groups.some((g) => g.id === 'advanced'));
  assert.equal(groups.length, GROUPS.length);
});

test('GROUPS itself is not mutated', () => {
  const before = JSON.stringify(GROUPS);
  groupFields(GROUPS, fieldsOf('NEW_THING'));
  assert.equal(JSON.stringify(GROUPS), before);
});

test('no field is claimed by two groups', () => {
  const claimed = GROUPS.flatMap((g) => g.fields);
  assert.equal(new Set(claimed).size, claimed.length);
});
