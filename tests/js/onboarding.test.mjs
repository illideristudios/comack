import assert from 'node:assert/strict';
import { test } from 'node:test';

import { buildFinishUpdates, initialState } from '../../server/web/static/js/views/onboarding.js';

test('a fresh wizard state can be finished without touching the image step', () => {
  const updates = buildFinishUpdates(initialState({ values: {} }));
  assert.equal(updates.FLUX_API_URL, '');
  assert.equal(updates.LLM_URL, '');
  assert.equal(updates.WHISPER_MODEL_SIZE, 'base.en');
  assert.equal(updates.ONBOARDED, true);
});

test('initialState tolerates a config without values', () => {
  assert.doesNotThrow(() => buildFinishUpdates(initialState({})));
  assert.doesNotThrow(() => buildFinishUpdates(initialState(undefined)));
});

test('initialState prefills the image API URL from the saved config', () => {
  const state = initialState({ values: { FLUX_API_URL: 'http://render.local:8000/v1', LLM_URL: 'http://llm:1/v1' } });
  assert.equal(state.FLUX_API_URL, 'http://render.local:8000/v1');
  assert.equal(buildFinishUpdates(state).FLUX_API_URL, 'http://render.local:8000/v1');
  assert.equal(buildFinishUpdates(state).LLM_URL, 'http://llm:1/v1');
});

test('masked values from the server are never echoed back', () => {
  const state = initialState({ values: {
    LLM_API_KEY: '********',
    FLUX_API_KEY: '********',
    FLUX_API_URL: 'http://user:********@render.local/v1',
  } });
  const updates = buildFinishUpdates(state);
  assert.ok(!('LLM_API_KEY' in updates));
  assert.ok(!('FLUX_API_KEY' in updates));
  assert.ok(!('FLUX_API_URL' in updates));
});

test('buildFinishUpdates survives missing and non-string fields', () => {
  const updates = buildFinishUpdates({ preset: null, LLM_MODEL: 42, FLUX_API_MODEL: '  m  ' });
  assert.equal(updates.LLM_URL, '');
  assert.equal(updates.LLM_MODEL, '42');
  assert.equal(updates.FLUX_API_MODEL, 'm');
});
