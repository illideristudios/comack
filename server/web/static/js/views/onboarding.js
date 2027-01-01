/**
 * First-run onboarding wizard. Shown while the ONBOARDED config flag is false:
 * welcome -> story LLM -> speech-to-text -> image backend (preset prefill) ->
 * capture consent -> save. The final PATCH applies everything and sets
 * ONBOARDED=true; apply/restart statuses are shown per field before finishing.
 * The confirm step is deliberately unmistakable: this appliance listens to a room.
 */
import { ariaPressed } from '../a11y.js';
import { apiJson, ApiError, isMasked } from '../api.js';
import { el, labelFor, uid } from '../dom.js';

const INPUT = 'bg-gray-900 border border-gray-700 rounded px-3 py-2 text-sm text-white w-full focus:outline-none focus:border-indigo-500';
const WHISPER_SIZES = ['tiny.en', 'base.en', 'small.en', 'medium.en'];
const PRESETS = [
  { key: 'local-gpu', name: 'Local GPU', blurb: 'Prefills local rendering on this machine\'s NVIDIA GPU (leave API URL empty).' },
  { key: 'cpu-only', name: 'CPU only', blurb: 'Prefills local rendering on CPU — slower, no GPU required.' },
];
const IMAGE_KEYS = ['FLUX_MODEL_ID', 'FLUX_DEVICE', 'FLUX_INFERENCE_STEPS', 'FLUX_MIN_FREE_VRAM_GB'];

// ── finish-merge (pure, exported for tests) ────────────────────────────
// Preset values spread first so typed fields win: the external-api preset
// ships sample values like http://your-llm-host:8080/ that must never
// overwrite what the user typed in earlier steps. Non-empty typed image
// values still beat the preset. A masked value (api.js MASKED) is the
// server's placeholder, never new content — echoing one back would
// overwrite the stored secret with asterisks, so it is dropped.
// Placeholder sample values (your-llm-host, your-image-host, …) are
// scrubbed out so Finish never persists them into .env.
const TYPED_LLM_KEYS = ['LLM_URL', 'LLM_MODEL', 'LLM_API_KEY'];

/** Whatever a field holds (unset, number, string) as a trimmed string. */
const trimmed = (value) => String(value ?? '').trim();

export function isPlaceholderValue(value) {
  return typeof value === 'string' && /\byour[-_]/i.test(value);
}

export function scrubPresetValues(values) {
  const out = {};
  for (const [key, value] of Object.entries(values ?? {})) {
    if (isPlaceholderValue(value)) continue;
    out[key] = value;
  }
  return out;
}

export function nonEmptyImageOverrides(state) {
  const out = {};
  for (const k of IMAGE_KEYS) {
    const v = trimmed(state[k]);
    if (v !== '' && !isPlaceholderValue(v)) out[k] = v;
  }
  return out;
}

export function buildFinishUpdates(state) {
  const updates = {
    ...(state.preset ? { ...scrubPresetValues(state.presetValues), ...nonEmptyImageOverrides(state) } : {}),
    LLM_URL: trimmed(state.LLM_URL),
    LLM_MODEL: trimmed(state.LLM_MODEL),
    LLM_API_KEY: trimmed(state.LLM_API_KEY),
    // Image API fields are first-class like Story LLM — not gated on a preset.
    FLUX_API_URL: trimmed(state.FLUX_API_URL),
    FLUX_API_MODEL: trimmed(state.FLUX_API_MODEL),
    FLUX_API_KEY: trimmed(state.FLUX_API_KEY),
    WHISPER_MODEL_SIZE: state.WHISPER_MODEL_SIZE ?? 'base.en',
    ONBOARDED: true,
  };
  for (const key of ['LLM_URL', 'LLM_MODEL', 'LLM_API_KEY', 'FLUX_API_URL', 'FLUX_API_KEY']) {
    if (isMasked(updates[key])) delete updates[key];
  }
  return updates;
}

/** The wizard's starting state: every key buildFinishUpdates reads, prefilled from saved config. */
export function initialState(config) {
  const values = config?.values ?? {};
  return {
    LLM_URL: values.LLM_URL ?? '',
    LLM_MODEL: values.LLM_MODEL ?? '',
    // LLM_API_KEY / FLUX_API_KEY arrive masked when already set;
    // buildFinishUpdates drops the echo so stored keys are never clobbered.
    LLM_API_KEY: values.LLM_API_KEY ?? '',
    WHISPER_MODEL_SIZE: values.WHISPER_MODEL_SIZE ?? 'base.en',
    // Prefilled like LLM_URL so an image endpoint already in .env shows up.
    FLUX_API_URL: values.FLUX_API_URL ?? '',
    FLUX_API_KEY: values.FLUX_API_KEY ?? '',
    FLUX_API_MODEL: values.FLUX_API_MODEL ?? '',
    preset: null,
    presetValues: {},      // values the chosen preset would set
    consent: false,
    ...Object.fromEntries(IMAGE_KEYS.map((k) => [k, ''])),
  };
}

export function initOnboarding(config, { onComplete }) {
  const root = document.getElementById('onboarding-root');
  const state = initialState(config);
  let presetsCache = null;
  let step = 0;

  const STEPS = ['Welcome', 'Story LLM', 'Speech-to-text', 'Images', 'Consent', 'Finish'];
  // The one scroll area of the wizard: the step (heading included) scrolls
  // here, the title row and the Back/Next row stay put.
  const body = el('div', { class: 'flex-1 min-h-0 overflow-y-auto pr-1' });
  const dots = el('div', { class: 'flex items-center justify-center gap-1.5' });
  const backBtn = el('button', { type: 'button', class: 'text-sm mono px-4 py-2 rounded-md border border-gray-700 text-gray-400 hover:border-gray-500' }, 'Back');
  const nextBtn = el('button', { type: 'button', class: 'text-sm mono px-5 py-2 rounded-md bg-indigo-600 hover:bg-indigo-500 text-white font-bold' }, 'Next');
  // Save failures show here: the summary box only exists on the last step.
  const finishError = el('p', { class: 'hidden text-sm text-red-400', role: 'alert' });
  backBtn.addEventListener('click', () => { if (step > 0) { step -= 1; render(); } });
  nextBtn.addEventListener('click', next);

  const shell = el('div', { class: 'fixed inset-0 z-[60] bg-black/75 backdrop-blur-sm flex items-center justify-center p-4' },
    // Phones: as tall as the step needs, never taller than the screen. From
    // sm up: the fixed 40rem card, so steps do not jump in height.
    el('div', { class: 'bg-[var(--ink-2,#26211c)] border border-[var(--line,#3d362e)] rounded-2xl w-full max-w-2xl max-h-[calc(100dvh-2rem)] sm:h-[40rem] sm:max-h-[90vh] flex flex-col p-4 sm:p-6 space-y-4 shadow-2xl' },
      el('div', { class: 'flex items-center justify-between' },
        el('div', { class: 'flex items-center gap-2' },
          el('span', { class: 'text-lg font-bold tracking-tight text-indigo-300' }, 'Comack setup')),
        dots),
      body,
      finishError,
      el('div', { class: 'flex items-center justify-between pt-2 border-t border-gray-800' },
        backBtn, nextBtn)));
  root.replaceChildren(shell);

  /** The caption for a field: its name and, optionally, a hint. field() ties both to the control. */
  function label(text, hint) {
    return { text, hint };
  }

  /** A captioned control: <label for> names it, the hint describes it. */
  function field(caption, control) {
    const hint = caption.hint ? el('span', { id: uid('hint'), class: 'text-[11px] text-gray-500 ml-2' }, caption.hint) : null;
    if (hint) control.setAttribute('aria-describedby', hint.id);
    return [
      el('div', {}, labelFor(control, caption.text, { class: 'text-xs mono font-bold text-indigo-300' }), hint),
      control,
    ];
  }

  function boundInput(key, { type = 'text', placeholder = '', autocomplete = 'off' } = {}) {
    const input = el('input', {
      type, value: state[key] ?? '', placeholder, autocomplete,
      class: INPUT, spellcheck: 'false',
    });
    input.addEventListener('input', () => { state[key] = input.value; });
    return input;
  }

  function probeResultBox() {
    return el('div', { class: 'hidden' });
  }

  async function probe(kind, overrides, box) {
    box.classList.remove('hidden');
    box.replaceChildren(el('p', { class: 'text-xs mono text-gray-400 animate-pulse' }, 'Testing\u2026'));
    try {
      const r = await apiJson(`/api/config/test/${kind}`, { method: 'POST', json: overrides });
      const color = r.ok ? 'bg-emerald-950/60 border-emerald-800 text-emerald-300' : 'bg-red-950/60 border-red-800 text-red-300';
      box.className = `border rounded-lg p-3 text-xs ${color}`;
      box.replaceChildren(
        el('p', {}, (r.ok ? '\u2705 ' : '\u274C ') + r.message),
        el('details', { class: 'mt-1' },
          el('summary', { class: 'cursor-pointer opacity-70' }, 'details'),
          el('pre', { class: 'whitespace-pre-wrap text-[10px] mt-1 opacity-80' }, JSON.stringify(r.detail, null, 2))));
    } catch (e) {
      box.className = 'border rounded-lg p-3 text-xs bg-red-950/60 border-red-800 text-red-300';
      box.replaceChildren(el('p', {}, e instanceof ApiError ? e.errorLines().join(' \u2014 ') : String(e)));
    }
  }

  const probeBtn = (kind, overrides, box) => el('button', {
    type: 'button',
    class: 'text-xs mono px-3 py-2 rounded-md border border-gray-700 hover:border-indigo-500 hover:text-indigo-300 text-gray-400 whitespace-nowrap',
    onclick: () => probe(kind, overrides(), box),
  }, 'Test');

  function card({ title, subtitle, children }) {
    return el('div', { class: 'space-y-4' },
      el('div', { class: 'space-y-1' },
        // Focus lands here when the step changes (render), so it is announced.
        el('h2', { class: 'text-xl font-bold text-white', tabindex: '-1', 'data-step-heading': '' }, title),
        subtitle ? el('p', { class: 'text-sm text-gray-400' }, subtitle) : null),
      el('div', { class: 'space-y-4' }, children));
  }

  // ── steps ─────────────────────────────────────────────────────────────
  function stepWelcome() {
    return card({
      title: 'Welcome to Comack',
      subtitle: 'A quick once-through setup. You can change anything later in Settings.',
      children: [
        el('div', { class: 'bg-indigo-950/40 border border-indigo-900 rounded-xl p-4 text-sm text-indigo-200 space-y-2 leading-relaxed' },
          el('p', {}, 'Comack listens in your room, stores partly scrambled notes of what it hears, and has the LLM you choose turn them into a comic on the e-paper display.'),
          el('p', { class: 'text-indigo-300' }, 'Next: pick how stories and pictures get made, choose a speech model, and confirm you are okay with capture.')),
        el('div', { class: 'grid grid-cols-3 gap-2 text-center text-xs text-gray-400' },
          ...[['Story', 'Writes each issue'], ['Speech', 'Hears the room'], ['Art', 'Draws the panels']].map(([title, text]) =>
            el('div', { class: 'border border-gray-800 rounded-xl p-3 bg-gray-900/40' },
              el('div', { class: 'text-sm font-semibold text-indigo-200 mb-1' }, title), text))),
      ],
    });
  }

  function stepLlm() {
    const box = probeResultBox();
    return card({
      title: 'Story LLM',
      subtitle: 'Any OpenAI-compatible chat endpoint (llama.cpp, vLLM, Ollama, hosted APIs\u2026). Leave empty to skip story mining.',
      children: [
        ...field(label('API URL', 'LLM_URL — base URL ending in /v1 when the host serves that way'),
          boundInput('LLM_URL', { placeholder: 'http://localhost:8080/v1' })),
        ...field(label('Model', 'LLM_MODEL — whatever the endpoint expects (some local servers ignore it)'),
          boundInput('LLM_MODEL', { placeholder: 'model-id' })),
        ...field(label('API key', 'LLM_API_KEY — Bearer token when the endpoint authenticates; blank for local'),
          boundInput('LLM_API_KEY', {
            type: 'password',
            placeholder: 'blank if the endpoint does not require auth',
            autocomplete: 'new-password',
          })),
        el('div', { class: 'flex items-start gap-2' },
          probeBtn('llm', () => ({
            url: state.LLM_URL, model: state.LLM_MODEL, api_key: state.LLM_API_KEY,
          }), box), box),
      ],
    });
  }

  function stepWhisper() {
    const box = probeResultBox();
    const choices = el('div', { class: 'grid grid-cols-2 sm:grid-cols-4 gap-2', role: 'group', 'aria-label': 'Whisper model size' },
      ...WHISPER_SIZES.map((size) => {
        const selected = state.WHISPER_MODEL_SIZE === size;
        const short = size.replace('.en', '');
        return el('button', {
          type: 'button',
          'aria-pressed': ariaPressed(selected),
          'data-choice': `whisper:${size}`,
          class: `border rounded-lg p-2.5 text-center transition ${selected
            ? 'border-indigo-500 bg-indigo-950/40 text-indigo-200'
            : 'border-gray-800 bg-gray-900/40 text-gray-400 hover:border-gray-600'}`,
          onclick: () => { state.WHISPER_MODEL_SIZE = size; render(); },
        },
          el('div', { class: 'text-xs mono font-bold' }, short),
          el('div', { class: 'text-[10px] mt-0.5' }, { tiny: 'fastest', base: 'balanced', small: 'sharper', medium: 'sharpest' }[short]));
      }));
    return card({
      title: 'Speech-to-text',
      subtitle: 'Whisper runs locally on the server. Larger models transcribe more accurately and need more compute; English-only (.en) variants are the default trade. The model downloads on first use.',
      children: [choices, el('div', { class: 'flex items-start gap-2' },
        probeBtn('whisper', () => ({ model_size: state.WHISPER_MODEL_SIZE }), box), box)],
    });
  }

  function pickPreset(key) {
    state.preset = key;
    if (!presetsCache) {   // the background fetch may not have landed yet
      apiJson('/api/config/presets')
        .then((body) => {
          presetsCache = Object.fromEntries((body.presets ?? []).map((p) => [p.name, p.values ?? {}]));
        })
        .catch(() => { presetsCache = {}; })
        .finally(() => { applyPreset(key); });
      return;
    }
    applyPreset(key);
  }

  function applyPreset(key) {
    // presetsCache maps preset name -> its raw values dict (normalized from
    // GET /api/config/presets's [{name, values}] list).
    const values = presetsCache?.[key];
    state.presetValues = { ...(values ?? {}) };
    // Prefill the editable subset; placeholders (e.g. "your-remote-host") stay out.
    for (const k of IMAGE_KEYS) {
      const v = values?.[k];
      state[k] = typeof v === 'string' && v && !v.includes('your-') ? v : '';
    }
    render();
  }

  function stepImages() {
    const box = probeResultBox();
    const children = [
      ...field(label('API URL', 'FLUX_API_URL — OpenAI-compatible image endpoint (/v1/images/generations). Empty = render locally.'),
        boundInput('FLUX_API_URL', { placeholder: 'http://localhost:8000/v1' })),
      ...field(label('Model', 'FLUX_API_MODEL — whatever the endpoint expects (empty = provider default)'),
        boundInput('FLUX_API_MODEL', { placeholder: 'model-id' })),
      ...field(label('API key', 'FLUX_API_KEY — Bearer token when the endpoint authenticates; blank for local'),
        boundInput('FLUX_API_KEY', {
          type: 'password',
          placeholder: 'blank if the endpoint does not require auth',
          autocomplete: 'new-password',
        })),
      el('div', { class: 'flex items-start gap-2' },
        probeBtn('image', () => ({
          url: state.FLUX_API_URL,
          api_key: state.FLUX_API_KEY,
        }), box), box),
      el('p', { class: 'text-[11px] text-gray-500 pt-2' },
        'Optional: prefill local rendering knobs (only used when API URL is empty).'),
      el('div', { class: 'grid grid-cols-1 sm:grid-cols-2 gap-2', role: 'group', 'aria-label': 'Local rendering preset' },
        ...PRESETS.map(({ key, name, blurb }) => el('button', {
          type: 'button',
          'aria-pressed': ariaPressed(state.preset === key),
          'data-choice': `preset:${key}`,
          class: `border rounded-lg p-3 text-left space-y-1 transition ${state.preset === key
            ? 'border-indigo-500 bg-indigo-950/40'
            : 'border-gray-800 bg-gray-900/40 hover:border-gray-600'}`,
          onclick: () => {
            state.FLUX_API_URL = '';
            pickPreset(key);
          },
        },
          el('div', { class: 'text-sm font-bold text-white' }, name),
          el('div', { class: 'text-[11px] text-gray-400 leading-snug' }, blurb)))),
    ];

    if (state.preset) {
      children.push(
        el('div', { class: 'grid grid-cols-1 sm:grid-cols-2 gap-3' },
          el('div', {}, field(label('Local model', 'FLUX_MODEL_ID'),
            boundInput('FLUX_MODEL_ID', { placeholder: 'stabilityai/sd-turbo' }))),
          el('div', {}, field(label('Device', 'FLUX_DEVICE'),
            boundInput('FLUX_DEVICE', { placeholder: 'cuda' })))),
        el('div', { class: 'grid grid-cols-1 sm:grid-cols-2 gap-3' },
          el('div', {}, field(label('Steps', 'FLUX_INFERENCE_STEPS'),
            boundInput('FLUX_INFERENCE_STEPS', { type: 'number' }))),
          el('div', {}, field(label('Min free VRAM (GB)', 'FLUX_MIN_FREE_VRAM_GB'),
            boundInput('FLUX_MIN_FREE_VRAM_GB', { type: 'number' })))));
    }

    return card({
      title: 'Image generation',
      subtitle: 'Any OpenAI-compatible image endpoint. Leave the URL empty to render on this machine instead.',
      children,
    });
  }

  function stepConsent() {
    const box = el('input', { type: 'checkbox', class: 'w-6 h-6 accent-indigo-500 mt-0.5' });
    box.addEventListener('change', () => { state.consent = box.checked; syncFooter(); });
    return card({
      title: 'Consent to capture',
      subtitle: 'Setup does not switch listening on: a device that is connected now is already being heard.',
      children: [
        el('div', { class: 'border-2 border-amber-700 bg-amber-950/30 rounded-xl p-4 space-y-3' },
          el('p', { class: 'text-sm text-amber-200 font-bold' }, '\u{1F508} This device listens to the room.'),
          el('p', { class: 'text-sm text-gray-300 leading-relaxed' },
            'While a device is connected, speech is detected continuously, held in memory and transcribed on this server: in a batch every few minutes, and about every 10 seconds to listen for a secret phrase. Everyone who can be heard in this space should know that. The audio and the raw transcript are not saved.'),
          el('p', { class: 'text-sm text-gray-300 leading-relaxed' },
            'The transcript is scrambled and sent to the LLM you configured, which may be a hosted service. The lines it writes from it are stored on this server and sent to the LLM again to write each comic.'),
          el('p', { class: 'text-sm text-gray-300 leading-relaxed' },
            'Scrambling does not make anyone anonymous. By default only some of the words are swapped, so names and facts can survive.'),
          el('p', { class: 'text-sm text-gray-300 leading-relaxed' },
            'Sneaky mode only delays when a finished comic is shown, and a secret phrase only makes the display refresh right away. Neither one turns listening on or off.')),
        // The one label that wraps its control: the whole box is the target.
        el('label', { class: 'flex items-start gap-3 p-4 border border-gray-700 rounded-lg cursor-pointer hover:border-indigo-600' },
          box,
          el('span', { class: 'text-sm text-gray-200' },
            'I confirm that everyone who can be heard here has been told a Comack appliance is operating, and I agree to room capture whenever a device is connected.')),
      ],
    });
  }

  function stepFinish() {
    return card({
      title: 'Ready to save',
      subtitle: 'Comack will apply the configuration below. Fields marked "restart required" take effect after the server restarts; everything else applies immediately.',
      children: [el('div', { id: 'onboarding-summary', class: 'space-y-2' })],
    });
  }

  function nonEmptyOverridesRow() {
    return Object.entries({ ...scrubPresetValues(state.presetValues), ...nonEmptyImageOverrides(state) })
      .map(([k, v]) => `${k}=${v}`).join(', ');
  }

  function keyStatus(value) {
    const text = trimmed(value);
    if (!text) return '(empty)';
    return isMasked(text) ? '(saved)' : '(set)';
  }

  function summary() {
    const row = (k, v) => el('div', { class: 'flex items-center justify-between gap-3 border border-gray-800 rounded-lg px-3 py-2 bg-gray-900/40' },
      el('span', { class: 'text-xs mono text-indigo-300' }, k),
      el('span', { class: 'text-xs mono text-gray-300 truncate max-w-[60%] text-right' }, String(v ?? '')));
    const presetRow = state.preset
      ? [row(`preset: ${state.preset}`, nonEmptyOverridesRow() || '(image fields only)')]
      : [];
    return [
      row('Story API URL', trimmed(state.LLM_URL) || '(empty — mining off)'),
      row('Story model', trimmed(state.LLM_MODEL) || '(empty)'),
      row('Story API key', keyStatus(state.LLM_API_KEY)),
      row('Image API URL', trimmed(state.FLUX_API_URL) || '(empty — local render)'),
      row('Image model', trimmed(state.FLUX_API_MODEL) || '(empty)'),
      row('Image API key', keyStatus(state.FLUX_API_KEY)),
      row('WHISPER_MODEL_SIZE', state.WHISPER_MODEL_SIZE),
      ...presetRow,
      row('capture consent', state.consent ? 'confirmed' : 'NOT confirmed'),
    ];
  }

  // ── flow control ──────────────────────────────────────────────────────
  function syncFooter() {
    backBtn.disabled = step === 0;
    backBtn.classList.toggle('opacity-40', step === 0);
    const last = step === STEPS.length - 1;
    nextBtn.textContent = last ? 'Done' : step === STEPS.length - 2 ? 'Save & apply' : 'Next';
    const consentBlock = !last && step >= STEPS.length - 2 && !state.consent;
    nextBtn.disabled = consentBlock;
    nextBtn.classList.toggle('opacity-40', consentBlock);
  }

  function next() {
    if (step === STEPS.length - 1) { onComplete(); return; }
    if (step === STEPS.length - 2) { finish(); return; }
    step += 1;
    render();
  }

  /**
   * Where focus belongs after a render. A new step: its heading, so keyboard
   * and screen-reader users land at the top of it. The same step redrawn (a
   * choice button was pressed): the button that replaced the pressed one,
   * which would otherwise drop focus to <body>.
   */
  function restoreFocus(stepChanged, choice) {
    const target = stepChanged
      ? body.querySelector('[data-step-heading]')
      : choice && [...body.querySelectorAll('[data-choice]')].find((b) => b.dataset.choice === choice);
    if (stepChanged) body.scrollTop = 0;
    target?.focus();
  }

  function showFinishError(e) {
    const err = e instanceof ApiError ? e.errorLines().join(' \u2014 ') : String(e);
    finishError.textContent = `\u274C Could not save: ${err}`;
    finishError.classList.remove('hidden');
  }

  async function finish() {
    nextBtn.disabled = true;
    nextBtn.textContent = 'Saving\u2026';
    try {
      const body = await apiJson('/api/config', { method: 'PATCH', json: buildFinishUpdates(state) });
      step += 1;
      render();
      const summaryBox = document.getElementById('onboarding-summary');
      summaryBox.replaceChildren(
        el('p', { class: 'text-sm text-emerald-400' }, '\u2705 Configuration applied.'),
        ...Object.entries(body.results).map(([name, status]) => el('div', { class: 'flex items-center justify-between gap-3 border border-gray-800 rounded-lg px-3 py-2 bg-gray-900/40' },
          el('span', { class: 'text-xs mono text-indigo-300' }, name),
          el('span', { class: `text-xs mono ${status === 'applied' ? 'text-emerald-400' : 'text-amber-400'}` },
            status === 'applied' ? 'applied' : 'restart required'))),
        ...body.notes.map((n) => el('p', { class: 'text-xs text-amber-300' }, n)));
    } catch (e) {
      nextBtn.disabled = false;
      nextBtn.textContent = 'Save & apply';
      showFinishError(e);
    }
  }

  let renderedStep = null;

  function render() {
    const choice = document.activeElement?.dataset?.choice;
    finishError.classList.add('hidden');
    dots.setAttribute('role', 'img');
    dots.setAttribute('aria-label', `Step ${step + 1} of ${STEPS.length}: ${STEPS[step]}`);
    dots.replaceChildren(...STEPS.map((name, i) => el('div', {
      class: `h-1.5 rounded-full transition-all ${i === step ? 'w-6 bg-indigo-500' : i < step ? 'w-1.5 bg-indigo-800' : 'w-1.5 bg-gray-700'}`,
      title: name,
    })));
    const stepNode = [stepWelcome, stepLlm, stepWhisper, stepImages, stepConsent, stepFinish][step]();
    body.replaceChildren(stepNode);
    if (step === STEPS.length - 1) {
      document.getElementById('onboarding-summary')?.replaceChildren(...summary());
    }
    syncFooter();
    restoreFocus(renderedStep !== null && renderedStep !== step, choice);
    renderedStep = step;
  }

  // Presets feed the Images step; fetched lazily so offline flows still work.
  // GET /api/config/presets returns a list of {name, values} — normalize to a map.
  apiJson('/api/config/presets')
    .then((body) => {
      presetsCache = Object.fromEntries((body.presets ?? []).map((p) => [p.name, p.values ?? {}]));
    })
    .catch(() => { presetsCache = {}; });

  render();
}
