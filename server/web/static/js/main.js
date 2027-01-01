/**
 * Dashboard entry point: wires the token challenge, view switcher, WebSocket,
 * dashboard/archive/settings views, and the first-run onboarding wizard.
 *
 * Imports carry no ?v= tag: the import map in index.html stamps every module
 * URL with the page's one version (see tests/test_static_html.py).
 */
import { announce, keepLabelled, trapFocus } from './a11y.js';
import { apiJson } from './api.js';
import { wireTokenChallenge } from './token-prompt.js';
import { connect, onConnectionStatus } from './ws.js';
import { initDashboard, setConnectionBadge } from './views/dashboard.js';
import { initArchive } from './views/archive.js';
import { initSettings } from './views/settings.js';
import { initDevicesCard } from './views/devices.js';
import { initOnboarding } from './views/onboarding.js';

wireTokenChallenge();

const $ = (id) => document.getElementById(id);
const sections = {
  dashboard: $('view-dashboard'),
  archive: $('view-archive'),
  settings: $('view-settings'),
};
const tabs = [...document.querySelectorAll('[data-view]')];
let archiveRef = null;

function showView(name) {
  for (const [key, section] of Object.entries(sections)) {
    section.classList.toggle('hidden', key !== name);
  }
  // The current view is marked with aria-current; css/app.css styles it.
  for (const tab of tabs) {
    if (tab.dataset.view === name) tab.setAttribute('aria-current', 'page');
    else tab.removeAttribute('aria-current');
  }
  if (name === 'archive') archiveRef?.refresh();
}

for (const tab of tabs) {
  tab.addEventListener('click', () => showView(tab.dataset.view));
}

// Identity comes from the server (hostname, bound port, display model) — the
// header never hardcodes device labels.
async function renderIdentity() {
  try {
    const { identity } = await apiJson('/api/status');
    $('identityLine').textContent = `${identity.hostname}:${identity.port} \u2022 ${identity.display}`;
  } catch { /* a wrong label is worse than no label */ }
}

async function boot() {
  let config;
  try {
    config = await apiJson('/api/config');
  } catch (e) {
    if (e?.status === 401) return;  // token challenge is up; the page reloads after it is saved
    $('identityLine').textContent = 'dashboard offline';
    announce('Dashboard offline: the server did not answer.', { assertive: true });
    return;
  }

  try {
    initDashboard();
    archiveRef = initArchive($('view-archive'));
    initSettings($('view-settings'), config);
    initDevicesCard($('view-settings'));
    keepLabelled($('view-settings'));   // settings rows build bare <label>s
    onConnectionStatus(setConnectionBadge);
    connect();
    renderIdentity();
    showView('dashboard');
  } catch (e) {
    // A broken view must not fail silently: log it and say so in the header.
    console.error('dashboard boot failed:', e);
    $('identityLine').textContent = 'dashboard error (see console)';
  }

  if (!config.values.ONBOARDED) {
    initOnboarding(config, { onComplete: () => window.location.reload() });
    presentAsDialog($('onboarding-root'), 'Comack setup');
  }
}

/**
 * The wizard renders a full-screen overlay into `root`. Present it as the
 * modal it is: named dialog, focus kept inside, page behind it inert, labels
 * tied to their inputs on every step. It ends with a page reload, so nothing
 * is released.
 */
function presentAsDialog(root, label) {
  const shell = root.firstElementChild;
  if (!shell) return;
  shell.setAttribute('role', 'dialog');
  shell.setAttribute('aria-modal', 'true');
  shell.setAttribute('aria-label', label);
  shell.tabIndex = -1;
  keepLabelled(shell);
  trapFocus(shell);
}

boot();
