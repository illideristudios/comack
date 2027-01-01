/**
 * Reader page: arcs and issues with hash deep-linking (/reader#12). Navigation
 * rules live in reader-model.js; this module renders and wires the DOM.
 * Arcs carry their owning device, so the header's device select scopes the
 * bookshelf to one room; the select hides itself for single-device libraries.
 */
import { apiJson, ApiError } from '../api.js';
import { arcBibleDetails } from '../arc-bible.js';
import { bindLightbox } from '../lightbox.js';
import {
  arcStep, buildIssues, clampIndex, indexOfIssue, keyTarget, panelSources, parseIssueHash, visibleArcs,
} from '../reader-model.js';
import { wireTokenChallenge } from '../token-prompt.js';

const $ = (id) => document.getElementById(id);
let arcs = [], issues = [], at = 0, color = false;
let deviceNames = {};      // device id -> user-visible name (from /api/devices)
let deviceFilter = null;   // device id or null = all devices

const scopedArcs = () => visibleArcs(arcs, deviceFilter);

function show(k) {
  const index = clampIndex(k, issues.length);
  if (index < 0) return;   // nothing loaded (yet): buttons and keys are no-ops
  at = index;
  const c = issues[at], arc = c.arc;
  const scoped = scopedArcs();
  const base = `/api/comics/${c.issue_number}`;
  const page = $('page');
  page.onerror = color ? () => { page.onerror = null; page.src = `${base}/png`; page.className = 'eink'; } : null;
  page.src = color ? `${base}/color.png` : `${base}/png`;   // issues before originals were kept fall back to e-ink
  page.className = color ? '' : 'eink';
  page.alt = c.title;
  $('viewEink').className = color ? '' : 'on';
  $('viewColor').className = color ? 'on' : '';
  $('viewEink').setAttribute('aria-pressed', String(!color));
  $('viewColor').setAttribute('aria-pressed', String(color));
  $('panels').replaceChildren(...panelSources(c).map(({ index, src }) => {
    const img = Object.assign(document.createElement('img'), {
      src, alt: `Panel ${index}, raw`, loading: 'lazy',
    });
    img.onerror = () => img.remove();   // procedural panels and older issues have no raw art: drop the probe quietly
    bindLightbox(img, src, `Panel ${index}`);
    return img;
  }));
  bindLightbox($('page'), () => $('page').src, c.title);
  $('arcTitle').textContent = arc.title;
  $('arcMeta').textContent = `${arc.genre} \u00b7 ${arc.status.toLowerCase()} \u00b7 ${deviceNames[arc.device_id] ?? arc.device_id ?? ''}`;
  const bibleHost = $('arcBible');
  const wasOpen = !!bibleHost.querySelector('details[open]');
  const bible = arcBibleDetails(arc, { open: wasOpen, summary: 'Full series bible — tone, art, cast, premise' });
  bibleHost.replaceChildren(...(bible ? [bible] : []));
  $('issueLabel').replaceChildren(
    Object.assign(document.createElement('b'), { textContent: `#${String(c.series_issue).padStart(3, '0')} ${c.title}` }),
    document.createElement('br'),
    `${c.layout_type} \u00b7 ${new Date(c.created_at * 1000).toLocaleString()}${c.status === 'STEALTH_HOLD' ? ' \u00b7 held' : ''}`);
  $('arcSelect').value = arc.id;
  $('prev').disabled = at === 0;
  $('next').disabled = at === issues.length - 1;
  $('prevArc').disabled = arc === scoped[0];
  $('nextArc').disabled = arc === scoped[scoped.length - 1];
  $('chips').replaceChildren(...arc.comics.map((ac) => {
    const b = document.createElement('button');
    b.textContent = `#${ac.series_issue}`;
    b.title = ac.title;
    b.className = ac.issue_number === c.issue_number ? 'on' : '';
    b.onclick = () => showIssue(ac.issue_number);
    return b;
  }));
  history.replaceState(null, '', `#${c.issue_number}`);
}

/** Open a specific issue if it is on the shelf; an unknown number changes nothing. */
function showIssue(issueNumber) {
  const k = indexOfIssue(issues, issueNumber);
  if (k >= 0) show(k);
}

// Jump to the first issue of an arc
const toArc = (arc) => { if (arc) show(issues.findIndex((c) => c.arc === arc)); };
const stepArc = (d) => {
  const k = arcStep(scopedArcs(), issues, at, d);
  if (k >= 0) show(k);
};

// ── page states: loading, empty, failed (all in #empty) or the reader ──────
function showMessage(...children) {
  $('empty').replaceChildren(...children);
  $('empty').hidden = false;
  $('reader').hidden = true;
}

function showError(e) {
  const reason = e instanceof ApiError
    ? (e.status === 401 ? 'This server needs its access token.' : e.errorLines().join(' \u2014 '))
    : 'The server did not answer.';
  const retry = Object.assign(document.createElement('button'), { textContent: 'Retry' });
  retry.onclick = boot;
  showMessage(
    Object.assign(document.createElement('p'), { textContent: `Could not load the comics. ${reason}` }),
    retry);
}

// Rebuild the bookshelf for the chosen device (or all), then open its last
// issue — or the deep-linked one when it survives the filter.
function applyDeviceFilter(wantIssue) {
  issues = buildIssues(scopedArcs());
  $('arcSelect').replaceChildren(...scopedArcs().map((a) => new Option(`${a.title} (${a.comics.length})`, a.id)));
  if (!issues.length) { showMessage('No issues yet.'); return; }
  $('empty').hidden = true;
  $('reader').hidden = false;
  const k = indexOfIssue(issues, wantIssue);
  show(k >= 0 ? k : issues.length - 1);
}

function populateDeviceSelect() {
  const ids = [...new Set(arcs.map((a) => a.device_id))];
  const select = $('deviceSelect');
  if (ids.length <= 1) { select.hidden = true; return; }   // one room: a filter would be noise
  select.hidden = false;
  select.replaceChildren(
    new Option(`All devices (${arcs.length})`, ''),
    ...ids.map((id) => new Option(`${deviceNames[id] ?? id} (${arcs.filter((a) => a.device_id === id).length})`, id)));
  select.value = deviceFilter ?? '';
}

export async function initReader() {
  const [allArcs, registry] = await Promise.all([
    apiJson('/api/arcs'),
    apiJson('/api/devices').catch(() => ({ devices: [] })),   // the filter needs names; labels fall back to ids
  ]);
  deviceNames = Object.fromEntries((registry.devices ?? []).map((d) => [d.id, d.name]));
  arcs = allArcs.filter((a) => a.comics.length);
  populateDeviceSelect();
  applyDeviceFilter(parseIssueHash(location.hash));
}

/** Load with a visible loading state; a failure says so and offers Retry. */
async function boot() {
  showMessage('Loading\u2026');
  try {
    await initReader();
  } catch (e) {
    console.error('reader failed to load:', e);
    showError(e);
  }
}

const lightboxOpen = () => document.querySelector('[role="dialog"][aria-label="Image preview"]')?.style.display === 'flex';

wireTokenChallenge();   // a 401 asks for the WEB_TOKEN instead of leaving a blank page
$('viewEink').onclick = () => { color = false; show(at); };
$('viewColor').onclick = () => { color = true; show(at); };
$('prev').onclick = () => show(at - 1);
$('next').onclick = () => show(at + 1);
$('prevArc').onclick = () => stepArc(-1);
$('nextArc').onclick = () => stepArc(1);
$('deviceSelect').onchange = (e) => {
  deviceFilter = e.target.value || null;
  applyDeviceFilter();
};
$('arcSelect').onchange = (e) => toArc(arcs.find((a) => String(a.id) === e.target.value));
document.addEventListener('keydown', (e) => {
  const k = keyTarget(e, at, issues.length, { lightboxOpen: lightboxOpen() });
  if (k !== null) show(k);
});
// Editing the hash or using Back/Forward opens that issue (show() itself uses
// replaceState, which does not fire hashchange).
window.addEventListener('hashchange', () => showIssue(parseIssueHash(location.hash)));
boot();
