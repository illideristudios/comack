/**
 * Non-blocking notices for button actions, bottom-right. Information clears
 * itself; an error stays until dismissed, because the action behind it can
 * take minutes ("New comic") and nobody may be looking when it fails.
 */
import { el } from './dom.js';

export const INFO_DWELL_MS = 8000;

const KINDS = {
  error: 'bg-red-950/95 border-red-800 text-red-200',
  info: 'bg-[var(--ink-3)] border-[var(--line)] text-[var(--paper)]',
};

function dismissButton(text, notice) {
  return el('button', {
    type: 'button',
    'aria-label': `Dismiss: ${text}`,
    class: 'notice-dismiss shrink-0 rounded-md border border-red-800 px-2 py-1 text-xs font-semibold hover:bg-red-900',
    onclick: () => notice().remove(),
  }, 'Dismiss');
}

function errorNotice(text) {
  const notice = el('div', {
    role: 'alert',
    class: `flex items-start gap-3 text-sm px-3 py-2 rounded-lg border shadow-lg ${KINDS.error}`,
  }, el('span', { class: 'flex-1 min-w-0' }, text), dismissButton(text, () => notice));
  return notice;
}

function infoNotice(text) {
  const notice = el('div', { class: `text-sm px-3 py-2 rounded-lg border shadow-lg ${KINDS.info}` }, text);
  setTimeout(() => notice.remove(), INFO_DWELL_MS);
  return notice;
}

/** Returns notify(text, kind = 'error'); the live region is made on first use. */
export function createNotifier() {
  let region = null;
  return function notify(text, kind = 'error') {
    if (!region) {
      region = el('div', {
        class: 'fixed bottom-4 right-4 left-4 sm:left-auto z-50 flex flex-col gap-2 sm:max-w-sm',
        role: 'status', 'aria-live': 'polite',
      });
      document.body.append(region);
    }
    region.append(kind === 'error' ? errorNotice(text) : infoNotice(text));
  };
}
