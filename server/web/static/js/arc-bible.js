/**
 * Parse and render an arc's series bible (tone, art style, cast) for curious
 * readers. metadata_json is stored as a JSON string on the wire.
 * Styled by css/app.css (.arc-bible*), which both the Tailwind dashboard and
 * the plain reader page load.
 */
import { el } from './dom.js';

export function parseArcMeta(arc) {
  if (!arc) return {};
  const raw = arc.metadata_json;
  if (raw && typeof raw === 'object') return raw;
  try { return JSON.parse(raw || '{}'); } catch { return {}; }
}

/** Field rows for the bible — skips empties. */
export function bibleEntries(arc) {
  if (!arc) return [];
  const meta = parseArcMeta(arc);
  const cast = Array.isArray(meta.cast)
    ? meta.cast.map((c) => String(c).trim()).filter(Boolean)
    : [];
  const rows = [
    ['Genre', arc.genre],
    ['Tone', meta.tone],
    ['Art style', meta.art_style],
    ['Setting / premise', arc.premise],
  ];
  const out = rows
    .filter(([, v]) => v && String(v).trim())
    .map(([label, value]) => ({ label, value: String(value).trim() }));
  if (cast.length) out.push({ label: 'Cast', value: cast });
  return out;
}

/**
 * Collapsible series-bible block. Pass `open` to restore state across refreshes.
 */
export function arcBibleDetails(arc, { open = false, summary = 'Series bible' } = {}) {
  const entries = bibleEntries(arc);
  if (!entries.length) return null;
  const d = el('details', { 'data-arc-bible': String(arc.id ?? ''), class: 'arc-bible' });
  d.open = open;
  d.append(el('summary', {}, summary));
  const body = el('div', { class: 'arc-bible-body' });
  for (const { label, value } of entries) {
    const block = el('div', {});
    block.append(el('div', { class: 'arc-bible-label' }, label));
    if (Array.isArray(value)) {
      block.append(el('ul', { class: 'arc-bible-value' }, value.map((member) => el('li', {}, member))));
    } else {
      block.append(el('p', { class: 'arc-bible-value' }, value));
    }
    body.append(block);
  }
  d.append(body);
  return d;
}
