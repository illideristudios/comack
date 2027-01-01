/**
 * Reader navigation, free of the DOM: which issues exist, where an index may
 * land, and what a key press means. reader.js renders from these.
 */
export const visibleArcs = (arcs, deviceFilter) => (
  deviceFilter ? arcs.filter((a) => a.device_id === deviceFilter) : arcs);

/** Every issue of the given arcs, in shelf order, each linked to its arc. */
export const buildIssues = (arcs) => arcs.flatMap((arc) => arc.comics.map((c) => ({ ...c, arc })));

/** `k` pulled into [0, length); -1 when there is nothing to show. */
export function clampIndex(k, length) {
  if (!length) return -1;
  return Math.max(0, Math.min(length - 1, Number.isFinite(k) ? k : 0));
}

export const indexOfIssue = (issues, issueNumber) => issues.findIndex((c) => c.issue_number === issueNumber);

/** Index of the first issue of the arc `d` steps away, or -1 when there is none. */
export function arcStep(arcs, issues, at, d) {
  const here = arcs.indexOf(issues[at]?.arc);
  const target = here < 0 ? undefined : arcs[here + d];
  return target ? issues.findIndex((c) => c.arc === target) : -1;
}

export function parseIssueHash(hash) {
  const n = parseInt(String(hash ?? '').replace(/^#/, ''), 10);
  return Number.isFinite(n) ? n : undefined;
}

const KEY_MOVES = {
  ArrowLeft: (at) => at - 1,
  ArrowRight: (at) => at + 1,
  Home: () => 0,
  End: (_at, length) => length - 1,
};
const FORM_TAGS = new Set(['SELECT', 'INPUT', 'TEXTAREA']);

/** The issue index a key press should open, or null when the reader must ignore it. */
export function keyTarget(event, at, length, { lightboxOpen = false } = {}) {
  const move = KEY_MOVES[event.key];
  if (!move || !length || lightboxOpen) return null;
  if (event.altKey || event.metaKey || event.ctrlKey) return null;   // Alt+Left is browser Back
  if (FORM_TAGS.has(event.target?.tagName)) return null;
  return clampIndex(move(at, length), length);
}

/**
 * The raw panel-art PNGs worth requesting for a comic. The server saves one
 * only for panels a model drew, and today's payloads do not say which, so
 * every panel is probed and the missing ones 404 (callers drop them quietly).
 * A comic that carries `panel_images` (the 1-based numbers of its saved
 * panels) is asked for exactly those.
 */
export function panelSources(comic) {
  const indexes = Array.isArray(comic.panel_images)
    ? comic.panel_images
    : Array.from({ length: comic.panel_count || 0 }, (_, i) => i + 1);
  return indexes.map((index) => ({ index, src: `/api/comics/${comic.issue_number}/panel${index}.png` }));
}
