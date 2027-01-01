/**
 * Event-feed WebSocket (/ws/events) with pub-sub and auto-reconnect.
 * Browsers cannot set headers on a WebSocket, so the optional WEB_TOKEN rides
 * in ?token= — the only place the server accepts the query form.
 * Reconnects back off (2.5 s doubling to 30 s, jittered) and pause entirely
 * while the tab is hidden, so a forgotten tab does not hammer a down server.
 * Returning to the tab, or the browser coming back online, starts the delay
 * over and reconnects at once.
 */
import { getToken } from './auth.js';
import { createBackoff } from './poller.js';

const OPEN = 1;               // WebSocket.OPEN
const listeners = new Map();  // event name -> Set<fn>
const statusHandlers = new Set();
const backoff = createBackoff();
let socket = null;
let retryTimer = null;
let watchingVisibility = false;

export function onEvent(name, fn) {
  if (!listeners.has(name)) listeners.set(name, new Set());
  listeners.get(name).add(fn);
  return () => listeners.get(name)?.delete(fn);
}

/** fn('connected' | 'disconnected'); any number of handlers. Returns an unsubscribe. */
export function onConnectionStatus(fn) {
  statusHandlers.add(fn);
  return () => statusHandlers.delete(fn);
}

/** Send a command (e.g. {cmd: 'PING'}) if the socket is open; false when it is not. */
export function send(message) {
  if (socket?.readyState !== OPEN) return false;
  socket.send(JSON.stringify(message));
  return true;
}

function dispatch(data) {
  listeners.get(data.event)?.forEach((fn) => fn(data));
}

function announce(state) {
  statusHandlers.forEach((fn) => fn(state));
}

function cancelRetry() {
  clearTimeout(retryTimer);
  retryTimer = null;
}

function scheduleReconnect() {
  if (document.hidden) return;   // onVisibility reconnects when the tab returns
  cancelRetry();
  retryTimer = setTimeout(connect, backoff.next());
}

/**
 * The tab is back or the network is: failures from before say nothing about
 * now, so the next delay starts over and a missing socket is retried at once.
 */
function resume() {
  backoff.reset();
  if (!document.hidden && !socket) connect();
}

function onVisibility() {
  if (document.hidden) cancelRetry();
  else resume();
}

function eventsUrl() {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const token = getToken();
  return `${proto}//${window.location.host}/ws/events` +
    (token ? `?token=${encodeURIComponent(token)}` : '');
}

export function connect() {
  cancelRetry();
  if (!watchingVisibility) {
    watchingVisibility = true;
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('online', resume);
  }

  const ws = new WebSocket(eventsUrl());
  socket = ws;

  ws.onopen = () => {
    backoff.reset();
    announce('connected');
  };
  ws.onmessage = (event) => {
    try { dispatch(JSON.parse(event.data)); } catch (e) { console.error('Bad event payload:', e); }
  };
  ws.onclose = () => {
    if (socket === ws) socket = null;
    announce('disconnected');
    scheduleReconnect();
  };
  ws.onerror = () => ws.close();
  return ws;
}
