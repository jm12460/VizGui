/* Load vizgui/remote.html's real script into a Node vm with a small fake DOM,
   a manual clock and a mocked fetch(). Nothing here opens a socket: every
   request is answered (or refused) by the fake server below.

   const h = require('./phone_harness.js').load({token: 'abc'});
   h.server.mode = 'down'; await h.advance(4500); h.$('conn').classList.contains('on')
*/
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const HTML = fs.readFileSync(path.join(__dirname, '..', 'vizgui', 'remote.html'), 'utf8');
const SCRIPT = HTML.slice(HTML.lastIndexOf('<script>') + 8, HTML.lastIndexOf('</script>'));

class ClassList {
  constructor(names) { this.s = new Set((names || '').split(/\s+/).filter(Boolean)); }
  add(n) { this.s.add(n); }
  remove(n) { this.s.delete(n); }
  contains(n) { return this.s.has(n); }
  toggle(n, force) {
    const on = force === undefined ? !this.s.has(n) : !!force;
    if (on) this.s.add(n); else this.s.delete(n);
    return on;
  }
}

class El {
  constructor(tag, id, cls) {
    this.tagName = (tag || 'div').toLowerCase(); this.id = id || '';
    this.classList = new ClassList(cls); this.style = {}; this.dataset = {};
    this.attrs = {}; this.listeners = {}; this.children = []; this.options = [];
    this._text = ''; this.value = ''; this.disabled = false; this.hidden = false;
  }
  get className() { return [...this.classList.s].join(' '); }
  set className(v) { this.classList = new ClassList(v); }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  set textContent(v) { this._text = String(v); this.children = []; }
  appendChild(c) {
    const kids = c.isFragment ? c.children : [c];
    for (const k of kids) { this.children.push(k); if (k.tagName === 'option') this.options.push(k); }
    return c;
  }
  prepend(c) { this.children.unshift(c); }
  replaceChildren(...cs) { this.children = []; this.options = []; this._text = ''; cs.forEach(c => this.appendChild(c)); }
  remove() {}
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  click() { (this.listeners.click || []).forEach(f => f()); }
  fire(t, e) { (this.listeners[t] || []).forEach(f => f(Object.assign({ preventDefault() {} }, e))); }
  setPointerCapture() {}
  getBoundingClientRect() { return { left: 0, top: 0, width: 100, height: 32 }; }
  querySelector() { return null; }
  scrollIntoView() {} load() {} focus() {}
}

function respond(status, body) {
  return { status, ok: status >= 200 && status < 300,
           json: async () => { if (body === undefined) throw new SyntaxError('no json'); return body; },
           blob: async () => null };
}

const STATUS = {
  ok: true, target_index: 0, targets: [{ i: 0, name: 'Living Room TV' }],
  now: { title: 'Episode 2', pos: 60, dur: 600, state: 'PLAYING' },
  sources: [{ i: 0, name: 'Videos' }], tv_keys: true, volume: true, auto_next: true,
};

function load(opts) {
  opts = opts || {};
  const els = {};
  const tagRe = /<(\w+)\b([^>]*?)\bid="([^"]+)"([^>]*)>/g;
  let m;
  while ((m = tagRe.exec(HTML))) {
    const attrs = m[2] + ' ' + m[4];
    const cls = (attrs.match(/\bclass="([^"]*)"/) || [])[1];
    els[m[3]] = new El(m[1], m[3], cls);
  }
  // <option>s of static selects (the library sort box reads them at start-up)
  for (const [id, el] of Object.entries(els)) {
    if (el.tagName !== 'select') continue;
    const body = HTML.slice(HTML.indexOf(`id="${id}"`), HTML.indexOf('</select>', HTML.indexOf(`id="${id}"`)));
    for (const o of body.matchAll(/<option value="([^"]*)">/g)) {
      const opt = new El('option'); opt.value = o[1]; el.options.push(opt);
    }
  }

  const EPOCH = 1.7e12;
  let now = 0, nextId = 0;
  const timers = new Map();
  const intervals = [];
  const setTimeout_ = (fn, ms) => { timers.set(++nextId, { at: now + (ms || 0), fn }); return nextId; };
  const clearTimeout_ = id => { timers.delete(id); };
  const flush = async () => { for (let i = 0; i < 30; i++) await new Promise(r => setImmediate(r)); };
  async function advance(ms) {
    const end = now + ms;
    for (;;) {
      await flush();
      let due = null;
      for (const [id, t] of timers) if (t.at <= end && (!due || t.at < due[1].at)) due = [id, t];
      if (!due) break;
      timers.delete(due[0]); now = due[1].at; due[1].fn();
    }
    now = end; await flush();
  }

  const server = { mode: opts.mode || 'ok', status: opts.status || STATUS, routes: {} };
  const calls = [], holds = [];
  function fetch_(url, o) {
    o = o || {};
    const p = String(url).split('?')[0];
    calls.push({ url: String(url), path: p, opts: o, at: now });
    // h.hold(text): this reply waits until the test sends it (or it's aborted)
    const held = holds.find(x => !x.used && String(url).includes(x.text));
    if (held) {
      held.used = true;
      return new Promise((resolve, reject) => {
        held.send = (body, status) => { resolve(respond(status || 200, body)); return flush(); };
        held.fail = () => { reject(new TypeError('Failed to fetch')); return flush(); };
        if (o.signal) o.signal.addEventListener('abort', () => { held.aborted = true; reject(new Error('aborted')); });
      });
    }
    if (server.routes[p]) {
      const r = server.routes[p](o, server.mode, String(url));
      if (r) return Promise.resolve(respond(r.status || 200, r.body));
    }
    switch (server.mode) {
      case 'down': return Promise.reject(new TypeError('Failed to fetch'));
      case 'hang': return new Promise((_, reject) => {
        if (o.signal) o.signal.addEventListener('abort', () => reject(new Error('aborted')));
      });
      case 'unauth': return Promise.resolve(respond(401, { ok: false, error: 'unauthorized' }));
      case 'restarting': return Promise.resolve(respond(503, { ok: false, error: 'The server is restarting. Try again in a moment.' }));
    }
    if (p === '/api/status') return Promise.resolve(respond(200, server.status));
    if (p === '/api/library') return Promise.resolve(respond(200, { ok: true, shows: [], movies: [], continue: [], sources: server.status.sources }));
    if (p === '/api/browse') return Promise.resolve(respond(200, { ok: true, up: null, entries: [] }));
    if (p === '/api/history') return Promise.resolve(respond(200, { ok: true, items: [] }));
    if (p === '/api/cmd') return Promise.resolve(respond(200, { ok: true }));
    return Promise.resolve(respond(404, { ok: false }));
  }

  const store = new Map();
  if (opts.token) store.set('viztoken', opts.token);
  for (const [k, v] of Object.entries(opts.store || {})) store.set(k, v);
  const docListeners = {};
  const document = {
    hidden: false, activeElement: null,
    getElementById: id => els[id] || (els[id] = new El('div', id)),
    createElement: tag => new El(tag),
    createTextNode: t => { const e = new El('#text'); e._text = String(t); return e; },
    createDocumentFragment: () => { const f = new El('#fragment'); f.isFragment = true; return f; },
    addEventListener: (t, f) => { (docListeners[t] = docListeners[t] || []).push(f); },
  };
  const ctx = {
    document, console, AbortController, setImmediate,
    setTimeout: setTimeout_, clearTimeout: clearTimeout_,
    Date: class extends Date { static now() { return EPOCH + now; } },     // the same clock
    setInterval: (fn, ms) => { intervals.push(ms); return 0; }, clearInterval: () => {},
    fetch: fetch_,
    localStorage: { getItem: k => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: k => store.delete(k) },
    location: { hash: opts.hash || '', pathname: '/' },
    history: { replaceState() { ctx.location.hash = ''; } },
    IntersectionObserver: class { observe() {} unobserve() {} },
    URL: { createObjectURL: () => 'blob:fake' },
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(SCRIPT, ctx, { filename: 'remote.html' });

  return {
    ctx, server, calls, intervals, store, advance, flush,
    hold(text) { const x = { text, used: false }; holds.push(x); return x; },
    sent: kind => calls.filter(c => c.path === '/api/cmd').map(c => JSON.parse(c.opts.body)).filter(b => !kind || b.kind === kind),
    $: id => document.getElementById(id),
    run: code => vm.runInContext(code, ctx),
    statusPolls: () => calls.filter(c => c.path === '/api/status').length,
    setHidden(hidden) { document.hidden = hidden; (docListeners.visibilitychange || []).forEach(f => f()); },
    shown: id => document.getElementById(id).classList.contains('on'),
  };
}

module.exports = { load, HTML };
