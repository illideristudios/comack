/**
 * Accessibility helpers shared by every view:
 *   trapFocus()       modal focus management (move in, keep in, Escape, restore)
 *   createAnnouncer() a visually hidden live region for screen-reader messages
 *   associateLabels() ties bare <label>s to the control they sit next to
 * Everything takes its document/root as an argument so it runs under
 * `node --test` without a browser.
 */
import { uid } from './dom.js';

const FOCUSABLE = 'a[href], button, input, select, textarea, summary, [tabindex]';
const NAMEABLE = 'input, select, textarea';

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

// ── labels ─────────────────────────────────────────────────────────────────

function isNamed(control, claimedIds) {
  return control.hasAttribute('aria-label') || control.hasAttribute('aria-labelledby')
    || (control.id && claimedIds.has(control.id)) || !!control.closest('label');
}

/** A label belongs to a control in its own row: same parent or grandparent. */
function isNear(label, control) {
  const parent = label.parentElement;
  return [parent, parent?.parentElement].some((scope) => scope?.contains(control));
}

/**
 * Views build a <label> and put its control next to it without `for`, which
 * leaves the control nameless to assistive tech. This pairs each such label
 * with the next control after it (when that control is in the same row and
 * has no name yet). Idempotent. Returns how many pairs it made.
 */
export function associateLabels(root) {
  const nodes = [...root.querySelectorAll(`label, ${NAMEABLE}`)];
  const claimedIds = new Set(nodes.map((node) => node.getAttribute('for')).filter(Boolean));
  let pending = null;
  let paired = 0;
  for (const node of nodes) {
    if (node.tagName === 'LABEL') {
      pending = node.hasAttribute('for') ? null : node;
      continue;
    }
    const label = pending;
    pending = null;
    if (!label || node.type === 'hidden' || isNamed(node, claimedIds) || !isNear(label, node)) continue;
    if (!node.id) node.id = uid('field');
    label.setAttribute('for', node.id);
    claimedIds.add(node.id);
    paired += 1;
  }
  return paired;
}

/** associateLabels now and again whenever `root` re-renders. Returns stop(). */
export function keepLabelled(root, Observer = globalThis.MutationObserver) {
  associateLabels(root);
  const observer = new Observer(() => associateLabels(root));
  observer.observe(root, { childList: true, subtree: true });
  return () => observer.disconnect();
}
