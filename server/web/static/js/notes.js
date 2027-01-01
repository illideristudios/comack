/**
 * Room-notes list model: newest first, capped so a wall-mounted dashboard
 * never grows without bound. Pure — the dashboard renders from the array.
 */
export const NOTES_MAX = 50;

/** `notes` with `item` in front, trimmed to `max`. A note already listed is kept once. */
export function pushNote(notes, item, max = NOTES_MAX) {
  if (item.id != null && notes.some((n) => n.id === item.id)) return notes;
  return [item, ...notes].slice(0, max);
}

/** Merge server rows (oldest first) with the notes already listed, newest (highest id) first. */
export function seedNotes(rows, live = [], max = NOTES_MAX) {
  const oldestFirst = Array.isArray(rows) ? rows : [];
  const seeded = oldestFirst.reduce((notes, row) => pushNote(notes, row, Infinity), []);
  const fresh = live.filter((n) => !seeded.some((s) => s.id === n.id));
  return [...fresh, ...seeded].sort((a, b) => b.id - a.id).slice(0, max);
}

export const noteCountLabel = (n) => (n === 1 ? '1 note' : `${n} notes`);
