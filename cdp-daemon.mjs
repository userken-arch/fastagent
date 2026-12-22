// cdp-daemon.mjs — persistent Chrome DevTools Protocol client for fastagent.
//
// Transport: JSON lines on stdin/stdout.
//   request:  {"id":1,"cmd":"goto","args":{"url":"https://..."}}
//   response: {"id":1,"ok":true,"result":{...},"ms":12}
// Endpoint: CDP_BASE env (default http://127.0.0.1:9223).
//
// Unlike pixel control, all targeting is DOM/layout based:
//  - wait_selector polls the live DOM (no blind sleeps)
//  - click_text/click_selector scroll the exact element into view, read its
//    bounding box, then dispatch TRUSTED Input mouse events at its centre
//  - media_state/media_pause enumerate <video>/<audio> in every tab, so a
//    background playing tab is visible and pausable (the window-title blind spot)
import { createInterface } from "node:readline";
import { writeFileSync } from "node:fs";

const BASE = (process.env.CDP_BASE || "http://127.0.0.1:9223").replace(/\/$/, "");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const now = () => Date.now();

const sessions = new Map(); // targetId -> session
let currentId = null;

function log(...a) { console.error("[cdp-daemon]", ...a); }

async function listTargets() {
  const res = await fetch(`${BASE}/json/list`);
  if (!res.ok) throw new Error(`CDP list failed HTTP ${res.status}`);
  const all = await res.json();
  return all.filter((t) => t.type === "page");
}

async function createTarget(url = "about:blank") {
  const res = await fetch(`${BASE}/json/new?url=${encodeURIComponent(url)}`, { method: "PUT" });
  if (!res.ok) throw new Error(`create target failed HTTP ${res.status}: ${(await res.text()).slice(0, 200)}`);
  return res.json();
}

function matches(target, sel = {}) {
  if (sel.target_id) return target.id === sel.target_id;
  if (sel.url_contains && !target.url.includes(sel.url_contains)) return false;
  if (sel.title_contains && !target.title.includes(sel.title_contains)) return false;
  return true;
}

async function resolveTarget(sel = {}) {
  const targets = await listTargets();
  if (!targets.length) {
    const t = await createTarget(sel.url || "about:blank");
    currentId = t.id;
    return t;
  }
  let pick = null;
  if (sel.target_id || sel.url_contains || sel.title_contains) {
    pick = targets.find((t) => matches(t, sel)) || null;
    if (!pick) {
      const desc = JSON.stringify(sel);
      throw new Error(`no CDP target matches ${desc}; available: ${targets.map((t) => `${t.title.slice(0, 40)} <${t.url.slice(0, 60)}>`).join(" ; ")}`);
    }
  } else if (currentId && targets.some((t) => t.id === currentId)) {
    pick = targets.find((t) => t.id === currentId);
  } else {
    pick = targets[0];
  }
  currentId = pick.id;
  return pick;
}

async function attach(target) {
  const existing = sessions.get(target.id);
  if (existing && existing.ws.readyState === WebSocket.OPEN) return existing;
  if (existing) sessions.delete(target.id);
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = (e) => rej(new Error("ws open failed: " + (e.message || "error"))); });
  const session = {
    id: target.id, ws, nextId: 1, pending: new Map(), enabled: false,
    title: target.title, url: target.url,
  };
  ws.onmessage = (ev) => {
    let m;
    try { m = JSON.parse(ev.data); } catch { return; }
    if (m.id && session.pending.has(m.id)) {
      const p = session.pending.get(m.id);
      session.pending.delete(m.id);
      if (m.error) p.rej(new Error(`${p.method}: ${JSON.stringify(m.error)}`));
      else p.res(m.result);
    } else if (m.method === "Page.fileChooserOpened") {
      // Intercepted (see ensureDomains): no native "Open Files" window appears on the person's
      // screen. Remember which input asked, so set_files can fill it.
      session.chooser = { backendNodeId: m.params.backendNodeId, mode: m.params.mode, at: now() };
    }
  };
  ws.onclose = () => { sessions.delete(target.id); };
  ws.onerror = () => { sessions.delete(target.id); };
  sessions.set(target.id, session);
  return session;
}

function send(session, method, params = {}) {
  const id = session.nextId++;
  return new Promise((res, rej) => {
    session.pending.set(id, { res, rej, method });
    try {
      session.ws.send(JSON.stringify({ id, method, params }));
    } catch (e) {
      session.pending.delete(id);
      rej(e);
    }
  });
}

async function ensureDomains(session) {
  if (session.enabled) return;
  await send(session, "Page.enable").catch(() => {});
  await send(session, "Runtime.enable").catch(() => {});
  await send(session, "DOM.enable").catch(() => {});
  // A click of ours that opens a file picker must not pop a native dialog on the person's screen
  // (it did, on LinkedIn's Media button). Only this connection intercepts: when the daemon exits,
  // the tab's own uploads work normally again.
  await send(session, "Page.setInterceptFileChooserDialog", { enabled: true }).catch(() => {});
  session.enabled = true;
}

async function evaluate(session, expression) {
  await ensureDomains(session);
  const r = await send(session, "Runtime.evaluate", {
    expression, returnByValue: true, awaitPromise: true,
    userGesture: true, // counts as a user action: requestFullscreen(), play() etc. are allowed
  });
  if (r.exceptionDetails) {
    const msg = r.exceptionDetails.exception?.description || r.exceptionDetails.text || "evaluate failed";
    throw new Error(`evaluate: ${String(msg).slice(0, 400)}`);
  }
  return r.result.value;
}

async function getSession(sel = {}) {
  const target = await resolveTarget(sel);
  const session = await attach(target);
  // refresh advertised url/title from HTTP list
  session.url = target.url; session.title = target.title;
  return { session, target };
}

async function waitForValue(session, expr, timeoutMs = 30000, pollMs = 100) {
  const deadline = now() + timeoutMs;
  let last = null;
  while (now() < deadline) {
    last = await evaluate(session, expr);
    if (last) return last;
    await sleep(pollMs);
  }
  return last;
}

const MEDIA_EXPR = `JSON.stringify([...document.querySelectorAll('video,audio')].map((m,i)=>({
  index:i, tag:m.tagName.toLowerCase(), paused:m.paused, ended:m.ended, muted:m.muted,
  volume:m.volume, currentTime:m.currentTime, duration:m.duration,
  src:(m.currentSrc||m.src||'').slice(0,160), readyState:m.readyState
})))`;

async function mediaOf(session) {
  try {
    const v = await evaluate(session, MEDIA_EXPR);
    return v ? JSON.parse(v) : [];
  } catch { return []; }
}

async function mediaSessionOf(session) {
  try {
    const v = await evaluate(session, `JSON.stringify({
      playbackState: navigator.mediaSession ? navigator.mediaSession.playbackState : null,
      title: navigator.mediaSession?.metadata?.title || null,
      artist: navigator.mediaSession?.metadata?.artist || null,
      album: navigator.mediaSession?.metadata?.album || null
    })`);
    return v ? JSON.parse(v) : null;
  } catch { return null; }
}

async function trustedClickAt(session, x, y, button = "left", clickCount = 1) {
  await send(session, "Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
  await send(session, "Input.dispatchMouseEvent", { type: "mousePressed", x, y, button, clickCount });
  await sleep(35);
  await send(session, "Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button, clickCount });
}

async function findAndCentre(session, finderExpr) {
  // finderExpr is a JS expression evaluating to an Element (or null).
  const expr = `(() => { const el = (${finderExpr});
    if (!el) return null;
    el.scrollIntoView({block:'center', inline:'center'});
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return null;
    return JSON.stringify({x:r.x + r.width/2, y:r.y + r.height/2, width:r.width, height:r.height,
      text:(el.innerText||el.textContent||'').trim().slice(0,160),
      href: el.href || el.getAttribute('href') || '', tag: el.tagName.toLowerCase()});
  })()`;
  const v = await evaluate(session, expr);
  return v ? JSON.parse(v) : null;
}

const commands = {
  async ping() {
    const ver = await (await fetch(`${BASE}/json/version`)).json().catch(() => ({}));
    const targets = await listTargets().catch(() => []);
    return { cdp_base: BASE, browser: ver.Browser || null, protocol: ver["Protocol-Version"] || null, pages: targets.length };
  },

  async targets(args = {}) {
    const list = await listTargets();
    const out = [];
    for (const t of list) {
      let media = null, mediaSession = null;
      if (args.media !== false) {
        try { const s = await attach(t); media = await mediaOf(s); mediaSession = await mediaSessionOf(s); } catch {}
      }
      out.push({ id: t.id, title: t.title, url: t.url.slice(0, 240), current: t.id === currentId, media, mediaSession });
    }
    return { targets: out };
  },

  async new_tab(args = {}) {
    const t = await createTarget(args.url || "about:blank");
    currentId = t.id;
    const url = args.url || "";
    if (url) await commands.goto({ url, target_id: t.id, wait_ms: args.wait_ms });
    return { id: t.id, title: t.title, url: t.url };
  },

  async activate(args = {}) {
    const t = await resolveTarget(args);
    const res = await fetch(`${BASE}/json/activate/${t.id}`);
    currentId = t.id;
    return { id: t.id, title: t.title, url: t.url, http: res.status };
  },

  async close(args = {}) {
    const t = await resolveTarget(args);
    const s = sessions.get(t.id);
    if (s) { try { s.ws.close(); } catch {} sessions.delete(t.id); }
    const res = await fetch(`${BASE}/json/close/${t.id}`);
    if (currentId === t.id) currentId = null;
    return { id: t.id, http: res.status };
  },

  async goto(args = {}) {
    // Only pre-navigation selectors may pick the tab; title_contains (if given)
    // describes the desired post-navigation title, never a tab filter here.
    const sel = {};
    if (args.target_id) sel.target_id = args.target_id;
    if (args.url_contains) sel.url_contains = args.url_contains;
    const { session } = await getSession(sel);
    await ensureDomains(session);
    const nav = await send(session, "Page.navigate", { url: args.url });
    if (nav.errorText) throw new Error(`navigation failed: ${nav.errorText}`);
    const waitMs = args.wait_ms ?? 15000;
    if (waitMs > 0) {
      await waitForValue(session, `document.readyState === 'complete' || document.readyState === 'interactive'`, waitMs, 100).catch(() => null);
    }
    const [url, title] = await Promise.all([
      evaluate(session, `location.href`).catch(() => session.url),
      evaluate(session, `document.title`).catch(() => session.title),
    ]);
    return { target_id: session.id, url, title, frameId: nav.frameId };
  },

  async eval(args = {}) {
    const { session } = await getSession(args);
    return { value: await evaluate(session, args.expression) };
  },

  async wait_selector(args = {}) {
    const { session } = await getSession(args);
    const sel = JSON.stringify(args.selector);
    const found = await waitForValue(session, `document.querySelector(${sel}) !== null`, args.timeout_ms ?? 30000, args.poll_ms ?? 100);
    if (!found) throw new Error(`timeout waiting for selector ${args.selector}`);
    const info = await evaluate(session, `(() => { const el=document.querySelector(${sel}); const r=el.getBoundingClientRect();
      return JSON.stringify({tag:el.tagName.toLowerCase(), text:(el.innerText||el.textContent||'').trim().slice(0,160), rect:[r.x,r.y,r.width,r.height]}); })()`);
    return { selector: args.selector, ...(info ? JSON.parse(info) : {}) };
  },

  async wait_text(args = {}) {
    const { session } = await getSession(args);
    const needle = JSON.stringify(args.text || "");
    const expr = `(() => { const n=${needle}.toLowerCase();
      return [...document.querySelectorAll('*')].some(el => el.children.length===0 && (el.textContent||'').toLowerCase().includes(n)); })()`;
    const found = await waitForValue(session, expr, args.timeout_ms ?? 30000, args.poll_ms ?? 100);
    if (!found) throw new Error(`timeout waiting for text ${args.text}`);
    return { text: args.text };
  },

  async click_selector(args = {}) {
    const { session } = await getSession(args);
    const sel = JSON.stringify(args.selector || "*");
    const idx = args.index ?? 0;
    const finder = `(() => { const els=[...document.querySelectorAll(${sel})]
      .filter(el => { const r=el.getBoundingClientRect(); const s=getComputedStyle(el);
        return r.width>0 && r.height>0 && s.display!=='none' && s.visibility!=='hidden'; });
      return els[${idx < 0 ? `els.length + (${idx})` : idx}] || null; })()`;
    // wait until the element exists & is visible
    let centre = null;
    const deadline = now() + (args.timeout_ms ?? 30000);
    while (now() < deadline && !centre) {
      centre = await findAndCentre(session, finder);
      if (!centre) await sleep(args.poll_ms ?? 100);
    }
    if (!centre) throw new Error(`click_selector: no visible element for ${args.selector} index ${idx}`);
    await trustedClickAt(session, centre.x, centre.y, args.button || "left", args.click_count ?? 1);
    return { selector: args.selector, index: idx, ...centre };
  },

  // Fullscreen the page's video player with TRUSTED input (sites like YouTube exit a
  // fullscreen they did not start themselves). Falls back to requestFullscreen().
  async fullscreen(args = {}) {
    const { session } = await getSession(args);
    const isFs = () => evaluate(session, "!!document.fullscreenElement");
    if (await isFs()) return { fullscreen: true, method: "already" };
    const buttons = [".ytp-fullscreen-button", "button[aria-label*='full screen' i]", "button[aria-label*='fullscreen' i]",
                     "button[title*='full screen' i]", "button[title*='fullscreen' i]", "[data-testid*='fullscreen' i]"];
    for (const sel of buttons) {
      const centre = await findAndCentre(session, `document.querySelector(${JSON.stringify(sel)})`);
      if (!centre) continue;
      await trustedClickAt(session, centre.x, centre.y);
      for (let i = 0; i < 10 && !(await isFs()); i++) await sleep(100);
      if (await isFs()) return { fullscreen: true, method: "button", selector: sel };
    }
    await evaluate(session, `(async () => {
      const vids = [...document.querySelectorAll('video')].sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight);
      const el = vids[0] ? (vids[0].closest('[class*=player i], [id*=player i]') || vids[0]) : document.documentElement;
      await el.requestFullscreen();
    })()`);
    await sleep(400);
    const ok = await isFs();
    if (!ok) throw new Error("fullscreen: page did not enter fullscreen");
    return { fullscreen: true, method: "requestFullscreen" };
  },

  // ---- agent perception: numbered list of what is on the page and can be used ----
  async snapshot(args = {}) {
    const { session, target } = await getSession(args);
    const max = Math.min(args.max ?? 40, 150);
    // What a person would see first: main-content elements on screen, then just below, and
    // site chrome (header/nav/sidebars) last, except text inputs (search boxes) which always count.
    const v = await evaluate(session, `(() => {
      const H = innerHeight, W = innerWidth;
      const shown = (el, r) => { const s = getComputedStyle(el);
        return r.width > 2 && r.height > 2 && r.right > 0 && r.left < W && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0'; };
      const sel = 'a[href], button, input:not([type=hidden]), textarea, select, [role=button], [role=link], [role=tab], [role=menuitem], [role=option], [role=checkbox], [role=switch], [contenteditable=true]';
      const chromeSel = 'header, nav, footer, aside, [role=banner], [role=navigation], [role=contentinfo], [role=complementary], #masthead, ytd-masthead, #guide, tp-yt-app-drawer, ytd-mini-guide-renderer';
      document.querySelectorAll('[data-orbit-id]').forEach((e) => e.removeAttribute('data-orbit-id'));
      const items = []; const seen = new Set(); const byHref = new Map();
      for (const el of document.querySelectorAll(sel)) {
        const r = el.getBoundingClientRect(); if (!shown(el, r)) continue;
        if (r.top > H * 3 || r.bottom < -H) continue;
        let label = (el.getAttribute('aria-label') || el.innerText || el.value || el.placeholder || el.title || el.getAttribute('alt') || '').replace(/\\s+/g, ' ').trim();
        const kind = el.matches('input, textarea, [contenteditable=true]') ? 'input' : el.matches('select') ? 'select' : el.matches('a[href]') ? 'link' : 'button';
        if (!label && kind !== 'input') continue;
        label = label.slice(0, 100);
        const key = kind + '|' + label; if (seen.has(key) && kind !== 'input') continue; seen.add(key);
        const chrome = !!el.closest(chromeSel);
        // one entry per destination: a thumbnail ("3:12") and its title link go to the same place
        const href = kind === 'link' ? el.href.replace(/[&?](pp|si|t)=[^&]*/g, '') : '';
        if (href && byHref.has(href)) { const prev = byHref.get(href); if (label.length > prev.label.length) { prev.label = label; prev.el = el; } continue; }
        const onScreen = r.bottom > 0 && r.top < H;
        const rank = kind === 'input' && chrome ? -1 : chrome ? 3 : onScreen ? 0 : r.top >= H ? 1 : 2;
        const it = { el, kind, label, rank, top: r.top, onScreen }; items.push(it); if (href) byHref.set(href, it);
      }
      items.sort((a, b) => a.rank - b.rank || Math.abs(a.top) - Math.abs(b.top));
      const out = items.slice(0, ${max}).map((it, i) => {
        it.el.setAttribute('data-orbit-id', String(i + 1));
        const where = it.onScreen ? '' : it.top >= H ? ' (below, scroll down)' : ' (above)';
        return '[' + (i + 1) + '] ' + it.kind + ' "' + it.label + '"' + (it.rank === 3 ? ' (menu)' : '') + where;
      });
      const media = [...document.querySelectorAll('video, audio')].filter((m) => m.duration || m.currentTime)
        .map((m) => m.tagName.toLowerCase() + (m.paused ? ' paused' : ' playing') + ' at ' + Math.round(m.currentTime) + 's');
      const main = document.querySelector('main, [role=main], #content, #primary') || document.body;
      const text = (main.innerText || '').replace(/\\s+/g, ' ').slice(0, 600);
      return JSON.stringify({ title: document.title, url: location.href, fullscreen: !!document.fullscreenElement, media, elements: out,
        more: Math.max(0, items.length - ${max}), text, scrolled: Math.round(scrollY), height: document.documentElement.scrollHeight });
    })()`);
    return { target_id: target.id, ...JSON.parse(v) };
  },

  async click_id(args = {}) {
    const { session } = await getSession(args);
    const centre = await findAndCentre(session, `document.querySelector('[data-orbit-id="${Number(args.id)}"]')`);
    if (!centre) throw new Error(`click_id: element [${args.id}] is gone; take a new snapshot`);
    await trustedClickAt(session, centre.x, centre.y, args.button || "left", args.click_count ?? 1);
    return { clicked: Number(args.id), ...centre };
  },

  async type_id(args = {}) {
    const { session } = await getSession(args);
    if (args.id != null) {
      const centre = await findAndCentre(session, `document.querySelector('[data-orbit-id="${Number(args.id)}"]')`);
      if (!centre) throw new Error(`type_id: element [${args.id}] is gone; take a new snapshot`);
      await trustedClickAt(session, centre.x, centre.y);
      // Select what is there so the typed text replaces it. Inputs and textareas have select();
      // rich editors (contenteditable, as on LinkedIn) need a selection range over their contents.
      if (args.clear !== false) await evaluate(session, `(() => { const el = document.querySelector('[data-orbit-id="${Number(args.id)}"]'); if (!el) return false;
        if ('value' in el) { el.select?.(); return true; }
        const ed = el.isContentEditable ? el : el.querySelector('[contenteditable=true]');
        if (ed) { ed.focus(); const r = document.createRange(); r.selectNodeContents(ed); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r); }
        return true; })()`);
    }
    await send(session, "Input.insertText", { text: String(args.text ?? "") });
    if (args.submit) await commands.press({ ...args, key: "Enter" });
    return { typed: String(args.text ?? "").length, submitted: !!args.submit };
  },

  // Attach local files to an <input type=file> (pages can't fill these from script; CDP can).
  // args: files (absolute paths), selector (default: the last file input on the page).
  async set_files(args = {}) {
    const { session } = await getSession(args);
    await ensureDomains(session);
    const files = (args.files || []).map(String);
    if (!files.length || files.some(f => !f.startsWith("/"))) throw new Error("set_files: give absolute file paths");
    // Prefer the input whose picker our last click opened (intercepted, so no dialog was shown).
    const ch = session.chooser;
    if (!args.selector && ch && now() - ch.at < 60000) {
      session.chooser = null;
      await send(session, "DOM.setFileInputFiles", { files, backendNodeId: ch.backendNodeId });
      return { attached: files, via: "intercepted file chooser" };
    }
    const sel = JSON.stringify(args.selector || "input[type=file]");
    const r = await send(session, "Runtime.evaluate", { expression: `[...document.querySelectorAll(${sel})].pop() || null` });
    if (!r.result?.objectId) throw new Error(`set_files: no element matches ${sel}`);
    await send(session, "DOM.setFileInputFiles", { files, objectId: r.result.objectId });
    return { attached: files, via: "selector" };
  },

  // Choose an option in a <select> by its visible text. Uses the native value setter plus input/change
  // events, so React-controlled selects (LinkedIn) see the change.
  async select_id(args = {}) {
    const { session } = await getSession(args);
    const v = await evaluate(session, `(() => { const el = document.querySelector('[data-orbit-id="${Number(args.id)}"]');
      if (!el || el.tagName !== 'SELECT') return JSON.stringify({ error: 'element [${Number(args.id)}] is not a select' });
      const want = ${JSON.stringify(String(args.option ?? ""))};
      const opt = [...el.options].find(o => o.text.trim() === want);
      if (!opt) return JSON.stringify({ error: 'no option ' + want, options: [...el.options].map(o => o.text.trim()) });
      Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, opt.value);
      el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true }));
      return JSON.stringify({ selected: opt.text.trim(), value: el.value }); })()`);
    const r = JSON.parse(v);
    if (r.error) throw new Error(`select_id: ${r.error}${r.options ? ' (have: ' + r.options.join(', ') + ')' : ''}`);
    return r;
  },

  async press(args = {}) {
    const { session } = await getSession(args);
    const KEYS = { Enter: [13, "\r"], Escape: [27, ""], Tab: [9, ""], Backspace: [8, ""], Space: [32, " "], ArrowDown: [40, ""], ArrowUp: [38, ""],
                   ArrowLeft: [37, ""], ArrowRight: [39, ""], PageDown: [34, ""], PageUp: [33, ""], Home: [36, ""], End: [35, ""] };
    const key = String(args.key || "Enter");
    const [code, text] = KEYS[key] || [key.toUpperCase().charCodeAt(0), key.length === 1 ? key : ""];
    // Optional modifiers, e.g. {"key": "Enter", "mods": "shift"}: CDP bitmask Alt=1, Ctrl=2, Meta=4, Shift=8.
    const MODS = { alt: 1, ctrl: 2, control: 2, meta: 4, cmd: 4, shift: 8 };
    const modifiers = String(args.mods || "").toLowerCase().split(/[+, ]+/).filter(Boolean).reduce((m, k) => m | (MODS[k] || 0), 0);
    const base = { key: key === "Space" ? " " : key, windowsVirtualKeyCode: code, nativeVirtualKeyCode: code, modifiers };
    await send(session, "Input.dispatchKeyEvent", { type: text ? "keyDown" : "rawKeyDown", ...base, text: text || undefined });
    await send(session, "Input.dispatchKeyEvent", { type: "keyUp", ...base });
    return { pressed: key };
  },

  async click_text(args = {}) {
    const { session } = await getSession(args);
    const text = String(args.text || "");
    const selector = args.selector || "*";
    const exact = !!args.exact;
    const exclude = args.exclude ? String(args.exclude) : "";
    const finder = `(() => {
      const needle = ${JSON.stringify(text)}.toLowerCase();
      const ex = ${JSON.stringify(exclude)} ? new RegExp(${JSON.stringify(exclude)}, 'i') : null;
      const cands = [...document.querySelectorAll(${JSON.stringify(selector)})].filter(el => {
        const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
        if (r.width === 0 || r.height === 0 || s.display === 'none' || s.visibility === 'hidden') return false;
        const t = (el.innerText || el.textContent || '').trim();
        if (!t) return false;
        if (ex && ex.test(t)) return false;
        return ${exact ? "t.toLowerCase() === needle" : "t.toLowerCase().includes(needle)"};
      });
      if (!cands.length) return null;
      cands.sort((a, b) => {
        const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
        return (ra.width * ra.height) - (rb.width * rb.height);
      });
      return cands[0];
    })()`;
    let centre = null;
    const deadline = now() + (args.timeout_ms ?? 30000);
    while (now() < deadline && !centre) {
      centre = await findAndCentre(session, finder);
      if (!centre) await sleep(args.poll_ms ?? 100);
    }
    if (!centre) throw new Error(`click_text: no visible element containing ${JSON.stringify(text)}`);
    await trustedClickAt(session, centre.x, centre.y, args.button || "left", args.click_count ?? 1);
    return { text, selector, ...centre };
  },

  async links(args = {}) {
    const { session } = await getSession(args);
    const sel = JSON.stringify(args.selector || "a");
    const limit = args.limit ?? 30;
    const v = await evaluate(session, `JSON.stringify([...document.querySelectorAll(${sel})].slice(0, ${limit}).map(a => ({
      href: a.href || '', title: (a.getAttribute('title') || a.innerText || a.textContent || '').trim().slice(0,160)
    })).filter(x => x.href))`);
    return { links: v ? JSON.parse(v) : [] };
  },

  async text(args = {}) {
    const { session } = await getSession(args);
    const sel = JSON.stringify(args.selector || "body");
    const max = args.max_chars ?? 8000;
    const v = await evaluate(session, `(() => { const el=document.querySelector(${sel}); if (!el) return '';
      let t = (el.innerText || '').trim();
      if (!t) t = (el.textContent || '').trim().replace(/\\s+/g, ' ');
      if (!t) t = [...el.querySelectorAll('button,[aria-label],[title]')]
        .map(x => (x.getAttribute('aria-label') || x.getAttribute('title') || x.textContent || '').trim())
        .filter(Boolean).join(' | ');
      return t.slice(0, ${max}); })()`);
    return { text: v || "" };
  },

  async media_state(args = {}) {
    if (args.all) {
      const list = await listTargets();
      const out = [];
      for (const t of list) {
        try { const s = await attach(t); out.push({ target_id: t.id, title: t.title, url: t.url.slice(0, 200), media: await mediaOf(s), mediaSession: await mediaSessionOf(s) }); }
        catch (e) { out.push({ target_id: t.id, title: t.title, url: t.url.slice(0, 200), error: String(e).slice(0, 200) }); }
      }
      return { targets: out };
    }
    const { session } = await getSession(args);
    return { target_id: session.id, media: await mediaOf(session), mediaSession: await mediaSessionOf(session) };
  },

  async media_pause(args = {}) {
    const action = args.play ? "play" : args.mute !== undefined ? "mute" : "pause";
    const all = !!args.all;
    const apply = async (session) => {
      const before = await mediaOf(session);
      const expr = action === "pause"
        ? `JSON.stringify([...document.querySelectorAll('video,audio')].map(m => { const was=m.paused; m.pause(); return {wasPaused:was, paused:m.paused}; }))`
        : action === "play"
        ? `Promise.all([...document.querySelectorAll('video,audio')].map(async m => { try { await m.play(); } catch(e) {} return {paused:m.paused}; })).then(x=>JSON.stringify(x))`
        : `JSON.stringify([...document.querySelectorAll('video,audio')].map(m => { m.muted = ${args.mute ? "true" : "false"}; return {muted:m.muted}; }))`;
      const v = await evaluate(session, expr);
      return { before, results: v ? JSON.parse(v) : [], after: null };
    };
    if (all) {
      const list = await listTargets();
      const out = [];
      for (const t of list) {
        try {
          const s = await attach(t);
          const r = await apply(s);
          r.after = await mediaOf(s);
          out.push({ target_id: t.id, title: t.title, url: t.url.slice(0, 200), ...r });
        } catch (e) { out.push({ target_id: t.id, title: t.title, error: String(e).slice(0, 200) }); }
      }
      return { action, targets: out };
    }
    const { session } = await getSession(args);
    const r = await apply(session);
    r.after = await mediaOf(session);
    return { action, target_id: session.id, ...r };
  },

  async media_play(args = {}) {
    const timeoutMs = args.timeout_ms ?? 15000;
    const runForSession = async (session) => {
      const before = await mediaOf(session);
      const deadline = now() + timeoutMs;
      let attempts = 0;
      let after = before;
      while (now() < deadline) {
        after = await mediaOf(session);
        const playable = after.filter((m) => !m.ended);
        if (!playable.length || playable.every((m) => !m.paused)) break;
        attempts++;
        await evaluate(session, `Promise.all([...document.querySelectorAll('video,audio')].map(async m => { try { await m.play(); } catch (e) {} })).then(() => true)`)
          .catch(() => false);
        await sleep(250);
      }
      after = await mediaOf(session);
      return { before, attempts, after };
    };
    if (args.all) {
      const list = await listTargets();
      const out = [];
      for (const t of list) {
        try { const s = await attach(t); out.push({ target_id: t.id, title: t.title, url: t.url.slice(0, 200), ...(await runForSession(s)) }); }
        catch (e) { out.push({ target_id: t.id, title: t.title, error: String(e).slice(0, 200) }); }
      }
      return { action: "play", targets: out };
    }
    const { session } = await getSession(args);
    return { action: "play", target_id: session.id, ...(await runForSession(session)) };
  },
  async pause_all_media(args = {}) { return commands.media_pause({ ...args, all: true }); },

  async screenshot(args = {}) {
    const { session } = await getSession(args);
    const shot = await send(session, "Page.captureScreenshot", { format: "png", fromSurface: true });
    if (!args.path) throw new Error("screenshot requires args.path");
    writeFileSync(args.path, Buffer.from(shot.data, "base64"));
    return { path: args.path, bytes: Math.round(shot.data.length * 3 / 4) };
  },

  async reload(args = {}) {
    const { session } = await getSession(args);
    await send(session, "Page.reload", { ignoreCache: !!args.ignore_cache });
    return { target_id: session.id };
  },
};

const rl = createInterface({ input: process.stdin, terminal: false });
let queue = Promise.resolve();
rl.on("line", (line) => {
  if (!line.trim()) return;
  queue = queue.then(async () => {
    let reqObj = null;
    const t0 = now();
    try {
      reqObj = JSON.parse(line);
      const fn = commands[reqObj.cmd];
      if (!fn) throw new Error(`unknown cmd ${reqObj.cmd}`);
      const result = await fn(reqObj.args || {});
      process.stdout.write(JSON.stringify({ id: reqObj.id, ok: true, result, ms: now() - t0 }) + "\n");
    } catch (e) {
      process.stdout.write(JSON.stringify({ id: reqObj?.id ?? null, ok: false, error: String(e?.stack || e).slice(0, 1200), ms: now() - t0 }) + "\n");
      log("error:", e?.message || e);
    }
  });
});
rl.on("close", async () => { await queue; process.exit(0); });
log(`ready, CDP_BASE=${BASE}`);
