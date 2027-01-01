/**
 * Tiny DOM helpers shared by every view. No framework: `el()` builds nodes,
 * `labelFor()` names a form control, `fmt*` render timestamps from epoch
 * seconds.
 */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2).toLowerCase(), value);
    else node.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(child));
  }
  return node;
}

let lastUid = 0;

/** A document-unique id, for wiring label[for] / aria-* references. */
export function uid(prefix = 'id') {
  lastUid += 1;
  return `${prefix}-${lastUid}`;
}

/** A <label> programmatically tied to `control` (which gets an id if it has none). */
export function labelFor(control, text, attrs = {}) {
  if (!control.id) control.id = uid('field');
  return el('label', { ...attrs, for: control.id }, text);
}

export const fmtTime = (epochSeconds) => new Date(epochSeconds * 1000).toLocaleTimeString();
export const fmtDateTime = (epochSeconds) => new Date(epochSeconds * 1000).toLocaleString();
