// CDP spike: isolated headless Chromium on :9223 — DOM-driven YouTube search task.
import { writeFileSync } from "node:fs";

const BASE = "http://127.0.0.1:9223";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const t0 = Date.now();
const lap = (label) => console.log(`[cdp +${Date.now() - t0}ms] ${label}`);

async function getPageWs() {
  for (let i = 0; i < 40; i++) {
    try {
      const res = await fetch(`${BASE}/json/list`);
      const targets = await res.json();
      const page = targets.find((t) => t.type === "page");
      if (page) return page.webSocketDebuggerUrl;
    } catch {}
    await sleep(250);
  }
  throw new Error("no CDP page target");
}

const wsUrl = await getPageWs();
lap(`attached to page target`);
const ws = new WebSocket(wsUrl);
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });

let nextId = 1;
const pending = new Map();
ws.onmessage = (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) {
    const { res, rej } = pending.get(m.id);
    pending.delete(m.id);
    if (m.error) rej(new Error(JSON.stringify(m.error)));
    else res(m.result);
  }
};
function send(method, params = {}) {
  const id = nextId++;
  return new Promise((res, rej) => {
    pending.set(id, { res, rej });
    ws.send(JSON.stringify({ id, method, params }));
  });
}
async function evaluate(expression) {
  const r = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error("evaluate failed: " + JSON.stringify(r.exceptionDetails).slice(0, 300));
  return r.result.value;
}

await send("Page.enable");
await send("Runtime.enable");
await send("DOM.enable");
lap("domains enabled");

await send("Page.navigate", { url: "https://www.youtube.com/results?search_query=burnaboy+low" });
lap("navigated to youtube search");

// wait for results in DOM (poll, no blind sleep)
let results = null;
for (let i = 0; i < 240; i++) {
  const v = await evaluate(`JSON.stringify([...document.querySelectorAll('a#video-title')].slice(0,6).map(a=>({href:a.href,title:(a.getAttribute('title')||a.textContent||'').trim()})))`);
  const arr = JSON.parse(v || "[]");
  if (arr.length > 0) { results = arr; break; }
  await sleep(250);
}
if (!results) throw new Error("no results found in DOM");
lap(`results ready (${results.length}): ${results.map(r => r.title).join(" | ").slice(0, 160)}`);

const target = results.find((r) => /on the low/i.test(r.title) && !/lyrics|mix/i.test(r.title)) || results[0];
lap(`chosen: ${target.title}`);

// scroll into view + get exact centre from DOM layout
const rect = await evaluate(`(() => { const a=[...document.querySelectorAll('a#video-title')].find(x=>x.href===${JSON.stringify(target.href)});
  a.scrollIntoView({block:'center'}); const r=a.getBoundingClientRect(); return [r.x+r.width/2, r.y+r.height/2]; })()`);
const [cx, cy] = rect;
lap(`result centre at ${Math.round(cx)},${Math.round(cy)} - trusted CDP click`);

// trusted mouse events at DOM coords (isTrusted events, unlike element.click())
await send("Input.dispatchMouseEvent", { type: "mousePressed", x: cx, y: cy, button: "left", clickCount: 1 });
await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: cx, y: cy, button: "left", clickCount: 1 });
lap("clicked result");

// wait for video element + title
let vstate = null;
for (let i = 0; i < 40; i++) {
  const v = await evaluate(`(() => { const v=document.querySelector('video'); return v ? JSON.stringify({paused:v.paused,t:v.currentTime,d:v.duration,title:document.title}) : null; })()`);
  if (v) { vstate = JSON.parse(v); if (!vstate.paused) break; }
  await sleep(300);
}
lap(`video state: ${JSON.stringify(vstate)}`);

// pause via JS media API
await evaluate(`document.querySelector('video')?.pause()`);
await sleep(300);
const after = JSON.parse(await evaluate(`(() => { const v=document.querySelector('video'); return JSON.stringify({paused:v.paused,t:v.currentTime}); })()`));
lap(`after JS pause(): ${JSON.stringify(after)} paused=${after.paused === true}`);

// screenshot proof
const shot = await send("Page.captureScreenshot", { format: "png" });
writeFileSync("/tmp/cdp-burnaboy.png", Buffer.from(shot.data, "base64"));
lap("screenshot saved /tmp/cdp-burnaboy.png");
console.log(JSON.stringify({ ok: true, chosen: target.title, href: target.href, before: vstate, afterPause: after, totalMs: Date.now() - t0 }));
ws.close();
process.exit(0);
