/**
 * Accessibility helpers shared by every view:
 *   trapFocus()       modal focus management (move in, keep in, Escape, restore)
 *   createAnnouncer() a visually hidden live region for screen-reader messages
 *   ariaPressed(), progressAttrs(), announceChanges()  state a sighted user
 *                     reads off colour or a bar, said in ARIA
 *   keepChoiceFocus() focus survives a view redrawing the button that has it
 * Everything takes its document/root as an argument so it runs under
 * `node --test` without a browser.
 */
const FOCUSABLE = 'a[href], button, input, select, textarea, summary, [tabindex]';

function isReachable(node, container) {
  if (node.disabled || node.type === 'hidden' || node.getAttribute('tabindex') === '-1') return false;
  for (let n = node; n && n !== container; n = n.parentElement) {
    if (n.hidden || n.inert) return false;
  }
  return true;
}

/** Keyboard-reachable elements inside `container`, in document order. */
export function focusableIn(container) {
  return [...container.querySelectorAll(FOCUSABLE)].filter((node) => isReachable(node, container));
}

/**
 * Where a Tab press must send focus to stay inside `container`, or null when
 * the browser's own move already stays inside.
 */
export function wrapTarget(container, items, current, backwards) {
  if (!items.length) return container;
  const first = items[0];
  const last = items[items.length - 1];
  if (!container.contains(current)) return backwards ? last : first;
  if (!backwards && current === last) return first;
  if (backwards && current === first) return last;
  return null;
}

/**
 * Makes every body-level sibling of the dialog inert; returns the undo. Live
 * regions are left alone: inert content is not announced.
 */
function silenceBackground(container, doc) {
  const silenced = [...doc.body.children].filter((node) => (
    !node.contains(container) && !node.inert && !node.hasAttribute('aria-live')));
  for (const node of silenced) node.inert = true;
  return () => { for (const node of silenced) node.inert = false; };
}

const trapStacks = new WeakMap();   // document -> open traps, topmost last

function stackFor(doc) {
  if (!trapStacks.has(doc)) trapStacks.set(doc, []);
  return trapStacks.get(doc);
}

/**
 * Turns `container` into a modal for the keyboard: focus moves in, Tab cycles
 * inside, the rest of the page is inert, and Escape calls `onEscape` (omit it
 * for a dialog that must be answered). Returns `release()`, which undoes all
 * of that and puts focus back where it was. Traps stack: only the topmost
 * one reacts to keys.
 */
export function trapFocus(container, { onEscape, initialFocus, doc = document } = {}) {
  const stack = stackFor(doc);
  const opener = doc.activeElement;
  const trap = {};

  const onKeydown = (event) => {
    if (stack[stack.length - 1] !== trap) return;
    if (event.key === 'Escape' && onEscape) {
      event.preventDefault();
      event.stopPropagation();
      onEscape(event);
    } else if (event.key === 'Tab') {
      const target = wrapTarget(container, focusableIn(container), doc.activeElement, event.shiftKey);
      if (!target) return;
      event.preventDefault();
      target.focus();
    }
  };

  const restoreBackground = silenceBackground(container, doc);
  stack.push(trap);
  doc.addEventListener('keydown', onKeydown, true);
  (initialFocus ?? focusableIn(container)[0] ?? container).focus();

  return function release() {
    const at = stack.indexOf(trap);
    if (at < 0) return;   // already released
    stack.splice(at, 1);
    doc.removeEventListener('keydown', onKeydown, true);
    restoreBackground();
    if (opener?.isConnected) opener.focus();
  };
}

/**
 * Screen-reader announcements for changes that are only visual otherwise
 * (a button that turns into "copied"). One polite and one assertive region,
 * created on first use.
 */
export function createAnnouncer(doc = document) {
  const regions = {};

  function region(kind) {
    if (!regions[kind]) {
      const node = doc.createElement('div');
      node.className = 'sr-only';
      node.setAttribute('aria-live', kind);
      node.setAttribute('role', kind === 'assertive' ? 'alert' : 'status');
      doc.body.append(node);
      regions[kind] = node;
    }
    return regions[kind];
  }

  return {
    announce(text, { assertive = false } = {}) {
      region(assertive ? 'assertive' : 'polite').textContent = text;
    },
  };
}

let pageAnnouncer = null;

/** Announce on the page's shared live regions. */
export function announce(text, options) {
  pageAnnouncer ??= createAnnouncer();
  pageAnnouncer.announce(text, options);
}

// ── state semantics ────────────────────────────────────────────────────────

/** aria-pressed for a toggle or choice button. Both states are spelled out:
 * el() drops a `false` attribute, and a missing aria-pressed is not "off". */
export const ariaPressed = (on) => (on ? 'true' : 'false');

const wholePercent = (pct) => String(Math.round(Math.min(100, Math.max(0, Number(pct) || 0))));

/** Attributes that make a bar a named 0-100 progressbar. */
export function progressAttrs(pct, label) {
  return {
    role: 'progressbar',
    'aria-label': label,
    'aria-valuemin': '0',
    'aria-valuemax': '100',
    'aria-valuenow': wholePercent(pct),
  };
}

/** Move a progressbar; `text` is what a screen reader says for the value. */
export function setProgress(bar, pct, text) {
  bar.setAttribute('aria-valuenow', wholePercent(pct));
  if (text) bar.setAttribute('aria-valuetext', text);
}

/**
 * Wraps `say` so a state that is re-reported on every status tick is spoken
 * only when it changes. The first reading is the page loading, not news.
 */
export function announceChanges(say = announce) {
  let last;
  return (text) => {
    const changed = last !== undefined && text !== last;
    last = text;
    if (changed) say(text);
  };
}

/**
 * A view that rebuilds its choice buttons on every press would drop focus to
 * <body>, and the keyboard user would start over from the top of the page.
 * Run the redraw through this: the button that replaces the focused one (same
 * data-choice) takes the focus back. Focus elsewhere is left alone.
 */
export function keepChoiceFocus(root, redraw, doc = root.ownerDocument) {
  const active = doc.activeElement;
  const choice = active && root.contains(active) ? active.getAttribute('data-choice') : null;
  redraw();
  if (choice === null) return;
  [...root.querySelectorAll('[data-choice]')]
    .find((button) => button.getAttribute('data-choice') === choice)?.focus();
}
