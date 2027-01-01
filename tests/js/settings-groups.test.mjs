import assert from 'node:assert/strict';
import { test } from 'node:test';

import { GROUPS, describeStages, groupFields, pluginOrigin } from '../../server/web/static/js/settings-groups.js';

const fieldsOf = (...names) => Object.fromEntries(names.map((name) => [name, { value_type: 'str' }]));

test('fields no group claims land in an Advanced group', () => {
  const fields = fieldsOf('LLM_URL', 'DISPLAY_WIDTH', 'COLOR_BIN', 'NEW_THING');
  const groups = groupFields(GROUPS, fields);
  const advanced = groups.at(-1);
  assert.equal(advanced.id, 'advanced');
  assert.equal(advanced.title, 'Advanced');
  assert.deepEqual(advanced.fields, ['DISPLAY_WIDTH', 'COLOR_BIN', 'NEW_THING']);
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

// ── Generation modules: the plugin selectors and what GET /api/plugins says ──
const BUILTIN = { source: 'builtin', dist: 'comack', version: '1.4.0' };
const PLUGINS = {
  demo_mode: true,
  stages: {
    stt: { setting: 'STT_BACKEND', selected: 'auto', resolved: 'demo',
      available: [{ name: 'auto', ...BUILTIN }, { name: 'demo', ...BUILTIN }] },
    miner: { setting: 'MINER_BACKEND', selected: 'auto', resolved: 'demo',
      available: [{ name: 'demo', ...BUILTIN }, { name: 'llm', ...BUILTIN }] },
    story: { setting: 'STORY_BACKEND', selected: 'llm', resolved: 'llm',
      available: [{ name: 'canned', ...BUILTIN }, { name: 'llm', ...BUILTIN }] },
    image: { setting: 'IMAGE_BACKEND', selected: 'checkerboard', resolved: 'checkerboard',
      available: [
        { name: 'checkerboard', source: 'entry_point', dist: 'comack-plugin-example', version: '0.1.0' },
        { name: 'stub', ...BUILTIN }] },
  },
};

test('one Generation modules group claims Demo mode and the four selectors', () => {
  const modules = GROUPS.find((g) => g.id === 'modules');
  assert.equal(modules.title, 'Generation modules');
  assert.deepEqual(modules.fields, ['DEMO_MODE', 'STT_BACKEND', 'MINER_BACKEND', 'STORY_BACKEND', 'IMAGE_BACKEND']);
  const groups = groupFields(GROUPS, fieldsOf('STT_BACKEND', 'IMAGE_BACKEND', 'DEMO_MODE'));
  assert.ok(!groups.some((g) => g.id === 'advanced'));
});

test('a plugin is described as built-in or third-party, with its package and version', () => {
  assert.equal(pluginOrigin({ name: 'stub', ...BUILTIN }), 'built-in (comack 1.4.0)');
  assert.equal(pluginOrigin(PLUGINS.stages.image.available[0]), 'third-party plugin (comack-plugin-example 0.1.0)');
  assert.equal(pluginOrigin({ name: 'x', source: 'entry_point', dist: null, version: null }), 'third-party plugin');
  assert.equal(pluginOrigin({ name: 'x', source: 'builtin', dist: 'comack', version: null }), 'built-in (comack)');
  assert.equal(pluginOrigin(undefined), 'not installed');
});

test('each selector setting gets its stage, what is selected and what actually runs', () => {
  const stages = describeStages(PLUGINS);
  assert.deepEqual(Object.keys(stages), ['STT_BACKEND', 'MINER_BACKEND', 'STORY_BACKEND', 'IMAGE_BACKEND']);
  assert.deepEqual(stages.IMAGE_BACKEND, {
    stage: 'image',
    title: 'Panel art',
    selected: 'checkerboard',
    resolved: 'checkerboard',
    origin: 'third-party plugin (comack-plugin-example 0.1.0)',
    thirdParty: true,
    summary: 'Running checkerboard \u2014 third-party plugin (comack-plugin-example 0.1.0)',
    optionLabels: {
      checkerboard: 'checkerboard \u2014 third-party plugin (comack-plugin-example 0.1.0)',
      stub: 'stub \u2014 built-in (comack 1.4.0)',
    },
  });
});

test('"auto" says which plugin it currently picks, and that Demo mode chose it', () => {
  const { STT_BACKEND } = describeStages(PLUGINS);
  assert.equal(STT_BACKEND.thirdParty, false);
  assert.deepEqual(Object.keys(STT_BACKEND.optionLabels), ['demo'],
    'the "auto" choice is the selector itself, not a plugin to attribute');
  assert.equal(STT_BACKEND.summary, 'Running demo \u2014 built-in (comack 1.4.0), picked by auto because Demo mode is on');
  const normal = describeStages({ ...PLUGINS, demo_mode: false });
  assert.equal(normal.MINER_BACKEND.summary, 'Running demo \u2014 built-in (comack 1.4.0), picked by auto');
});

test('a selected plugin that is not installed is called out', () => {
  const stages = describeStages({ demo_mode: false, stages: {
    image: { setting: 'IMAGE_BACKEND', selected: 'gone', resolved: 'gone', available: [] } } });
  assert.equal(stages.IMAGE_BACKEND.origin, 'not installed');
  assert.equal(stages.IMAGE_BACKEND.summary, 'Running gone \u2014 not installed');
});

test('the miner key sits with the miner URL, and only when the server has it', () => {
  const llm = (fields) => groupFields(GROUPS, fields).find((g) => g.id === 'llm').fields;
  assert.deepEqual(llm(fieldsOf('MINER_LLM_URL', 'MINER_LLM_API_KEY')), ['MINER_LLM_URL', 'MINER_LLM_API_KEY']);
  assert.deepEqual(llm(fieldsOf('MINER_LLM_URL')), ['MINER_LLM_URL']);
});

test('describeStages tolerates a missing or failed /api/plugins answer', () => {
  assert.deepEqual(describeStages(null), {});
  assert.deepEqual(describeStages({}), {});
});
