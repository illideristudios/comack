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
    fields: ['LLM_URL', 'LLM_MODEL', 'LLM_API_KEY', 'MINER_LLM_URL', 'MINER_LLM_MODEL'],
    test: 'llm',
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
