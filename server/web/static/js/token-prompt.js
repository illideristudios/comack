/**
 * The 401 challenge UI: a single modal that asks for the WEB_TOKEN, stores it,
 * and reloads the page so every view re-fetches with the header attached.
 * Wired into api.js via onUnauthorized at boot (see main.js and reader.js).
 *
 * Styled by css/app.css (.modal-*), not Tailwind: the reader page shows this
 * prompt too and does not load Tailwind. There is no way to dismiss it: the
 * page cannot work without the token, so Escape is not handled.
 */
import { trapFocus } from './a11y.js';
import { el, labelFor, uid } from './dom.js';
import { getToken, setToken, onUnauthorized } from './auth.js';

function buildPrompt(onSubmit) {
  const titleId = uid('token-title');
  const helpId = uid('token-help');
  const input = el('input', {
    type: 'password', value: getToken(), placeholder: 'WEB_TOKEN value',
    class: 'field-input', autocomplete: 'current-password', spellcheck: 'false',
    'aria-describedby': helpId,
  });
  const form = el('form', { class: 'modal-card', novalidate: true },
    el('h2', { id: titleId, class: 'modal-title' }, 'Access token required'),
    el('p', { id: helpId, class: 'modal-text' },
      'This Comack server is protected by WEB_TOKEN. Paste the token from the server\u2019s .env to continue.'),
    el('div', { class: 'modal-field' },
      labelFor(input, 'Access token', { class: 'modal-label' }),
      input),
    el('button', { type: 'submit', class: 'btn-primary' }, 'Save & continue'));
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    onSubmit(input.value);
  });
  const overlay = el('div', {
    class: 'modal-backdrop', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId,
  }, form);
  return { overlay, input };
}

export function wireTokenChallenge() {
  let overlay = null;

  onUnauthorized(() => {
    if (overlay) return;  // already asking

    const prompt = buildPrompt((value) => {
      if (!value.trim()) return;
      setToken(value);
      window.location.reload();  // re-fetch everything with the header attached
    });
    overlay = prompt.overlay;
    document.body.append(overlay);
    trapFocus(overlay, { initialFocus: prompt.input });
  });
}
