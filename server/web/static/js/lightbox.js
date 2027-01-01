/**
 * Full-viewport image lightbox. Replaces target=_blank panel links so looking
 * at art stays on the same page. A modal dialog: focus moves to Close, stays
 * inside, Escape or a click on the backdrop closes, and focus returns to the
 * thumbnail that opened it. Layout lives in css/app.css (.lightbox).
 */
import { trapFocus } from './a11y.js';
import { el } from './dom.js';

let root = null;
let img = null;
let closeBtn = null;
let releaseFocus = null;

function ensure() {
  if (root) return;
  img = el('img', { alt: '' });
  closeBtn = el('button', { type: 'button', class: 'lightbox-close', 'aria-label': 'Close image preview' }, '×');
  closeBtn.addEventListener('click', (e) => { e.stopPropagation(); closeLightbox(); });
  // reader.js detects an open lightbox by this role + label and display:flex.
  root = el('div', {
    class: 'lightbox',
    role: 'dialog',
    'aria-modal': 'true',
    'aria-label': 'Image preview',
    style: 'display:none',
  }, closeBtn, img);
  root.addEventListener('click', closeLightbox);
  img.addEventListener('click', (e) => e.stopPropagation());
  document.body.append(root);
}

export function openLightbox(src, alt = '') {
  if (!src) return;
  ensure();
  img.src = src;
  img.alt = alt;
  root.style.display = 'flex';
  document.body.style.overflow = 'hidden';
  releaseFocus ??= trapFocus(root, { initialFocus: closeBtn, onEscape: closeLightbox });
}

export function closeLightbox() {
  if (!root) return;
  root.style.display = 'none';
  img.removeAttribute('src');
  document.body.style.overflow = '';
  releaseFocus?.();
  releaseFocus = null;
}

/** Click (or Enter/Space) on `node` opens `src` in the lightbox. Safe to call again. */
export function bindLightbox(node, src, alt = '') {
  if (!node) return;
  node._lightboxSrc = src;
  node._lightboxAlt = alt;
  if (node.dataset.lightboxBound === '1') return;
  node.dataset.lightboxBound = '1';
  node.style.cursor = 'zoom-in';
  if (!node.getAttribute('role') && node.tagName !== 'A' && node.tagName !== 'BUTTON') {
    node.setAttribute('role', 'button');
    node.tabIndex = 0;
  }
  const open = (e) => {
    e.preventDefault();
    e.stopPropagation();
    const next = node._lightboxSrc;
    const label = node._lightboxAlt ?? '';
    openLightbox(typeof next === 'function' ? next() : next, label);
  };
  node.addEventListener('click', open);
  node.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') open(e);
  });
}
