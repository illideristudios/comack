/**
 * Settings grouping: which server field is shown in which card. Presentation
 * only — the server owns the fields. Anything the server returns that no
 * group claims lands in "Advanced", so a newly added setting is never hidden.
 */

// Presentation-only grouping, mirroring the sections in server/config.py.
// Story LLM sits near the top so URL / model / API key are editable without
// scrolling past server plumbing.
export const GROUPS = [
  { id: 'access', title: 'Dashboard & Access', icon: '\u{1F510}', fields: ['ONBOARDED', 'WEB_TOKEN'] },
  {
    id: 'llm',
    title: 'Story LLM',
    icon: '\u{1F9E0}',
    blurb: 'Any OpenAI-compatible chat endpoint (llama.cpp, vLLM, Ollama, hosted APIs\u2026). Edit here; Save applies immediately.',
    fields: ['LLM_URL', 'LLM_MODEL', 'LLM_API_KEY', 'MINER_LLM_URL', 'MINER_LLM_MODEL', 'MINER_LLM_API_KEY'],
    test: 'llm',
  },
  {
    id: 'modules',
    title: 'Generation modules',
    icon: '\u{1F9E9}',
    blurb: 'Which module does each step of making a comic. "auto" picks the built-in for your setup; plugins installed on the server appear here too. Saving applies at once.',
    fields: ['DEMO_MODE', 'STT_BACKEND', 'MINER_BACKEND', 'STORY_BACKEND', 'IMAGE_BACKEND'],
  },
  { id: 'hf', title: 'Hugging Face', icon: '\u{1F917}', fields: ['HF_TOKEN'] },
  { id: 'whisper', title: 'Speech-to-text (Whisper)', icon: '\u{1F399}', fields: [
    'WHISPER_MODEL_SIZE', 'WHISPER_DEVICE', 'WHISPER_MIN_AVG_LOGPROB', 'WHISPER_MAX_COMPRESSION', 'WHISPER_MAX_NO_SPEECH'], test: 'whisper' },
  {
    id: 'image',
    title: 'Image generation',
    icon: '\u{1F3A8}',
    blurb: 'Any OpenAI-compatible image endpoint (/v1/images/generations). Set API URL for remote-only renders; leave it empty to use the local knobs below.',
    fields: [
      'FLUX_API_URL', 'FLUX_API_MODEL', 'FLUX_API_KEY',
      'FLUX_MODEL_ID', 'FLUX_DEVICE', 'FLUX_INFERENCE_STEPS', 'FLUX_GUIDANCE_SCALE',
      'FLUX_GGUF_URL', 'FLUX_MIN_FREE_VRAM_GB', 'FLUX_VRAM_WAIT_SECONDS'],
    test: 'image',
  },
  { id: 'cadence', title: 'Comic Cadence & Triggers', icon: '\u{23F1}', fields: [
    'SNEAKY_SILENCE_SECONDS', 'SECRET_PHRASES', 'COMIC_MIN_MINUTES', 'COMIC_MAX_MINUTES',
    'DEFAULT_LINES_WANTED', 'PROCESS_INTERVAL_MINUTES'] },
  { id: 'privacy', title: 'Privacy Scramble', icon: '\u{1F7E4}', fields: ['POS_SCRAMBLE_RATE'] },
  { id: 'arcs', title: 'Story Arcs', icon: '\u{1F4DA}', fields: ['ARC_MIN_PANELS', 'ARC_MAX_PANELS'] },
  { id: 'server', title: 'Server', icon: '\u{1F310}', fields: ['HOST', 'PORT'] },
];

const ADVANCED = {
  id: 'advanced',
  title: 'Advanced',
  icon: '\u{1F9F0}',
  blurb: 'Settings without a dedicated section yet, including options added by newer servers and plugins.',
};

/**
 * GROUPS resolved against the server's field metadata: each group keeps only
 * the fields the server returned, and unclaimed fields form a trailing
 * Advanced group.
 */
export function groupFields(groups, fields) {
  const claimed = new Set(groups.flatMap((group) => group.fields));
  const resolved = groups.map((group) => ({ ...group, fields: group.fields.filter((name) => fields[name]) }));
  const unclaimed = Object.keys(fields).filter((name) => !claimed.has(name));
  return unclaimed.length ? [...resolved, { ...ADVANCED, fields: unclaimed }] : resolved;
}

// ── Generation modules: GET /api/plugins, ready to render ──────────────────
const STAGE_TITLES = { stt: 'Speech-to-text', miner: 'Note mining', story: 'Story writing', image: 'Panel art' };
const AUTO = 'auto';

/** Where a plugin comes from: "built-in (comack 1.4.0)" or "third-party plugin (dist 0.1.0)". */
export function pluginOrigin(plugin) {
  if (!plugin) return 'not installed';
  const kind = plugin.source === 'builtin' ? 'built-in' : 'third-party plugin';
  const release = [plugin.dist, plugin.version].filter(Boolean).join(' ');
  return release ? `${kind} (${release})` : kind;
}

function describeStage(stage, info, demoMode, error) {
  const available = info.available ?? [];
  const running = available.find((plugin) => plugin.name === info.resolved);
  const origin = pluginOrigin(running);
  const viaAuto = info.selected === AUTO && info.resolved !== AUTO
    ? `, picked by auto${demoMode ? ' because Demo mode is on' : ''}` : '';
  return {
    stage,
    title: STAGE_TITLES[stage] ?? stage,
    selected: info.selected,
    resolved: info.resolved,
    origin,
    thirdParty: running?.source === 'entry_point',
    ...(error ? { error } : {}),
    summary: error ? `Not working \u2014 ${error}` : `Running ${info.resolved} \u2014 ${origin}${viaAuto}`,
    // "auto" stays a bare choice: it is the selector deferring, whatever it picks.
    optionLabels: Object.fromEntries(available.filter((plugin) => plugin.name !== AUTO)
      .map((plugin) => [plugin.name, `${plugin.name} \u2014 ${pluginOrigin(plugin)}`])),
  };
}

/**
 * The /api/plugins answer keyed by selector setting (STT_BACKEND, …): the
 * stage, the selected and the running plugin, where that plugin comes from,
 * why it cannot run (`error`, from stage_errors) if it cannot, and a label for
 * every installed choice. {} when there is no answer.
 */
export function describeStages(plugins) {
  return Object.fromEntries(Object.entries(plugins?.stages ?? {}).map(
    ([stage, info]) => [info.setting, describeStage(stage, info, Boolean(plugins.demo_mode), plugins.stage_errors?.[stage])]));
}
