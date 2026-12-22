#!/usr/bin/env python3
"""Persistent CDP client (Python side) for cdp-daemon.mjs.

One Node process holds WebSocket sessions to Chromium targets; Python sends
JSON-line requests and reads JSON-line replies. No reconnect per action.
Endpoint overridable via CDP_BASE env or constructor arg, e.g.
  CdpClient("http://127.0.0.1:9222")   # daily Chromium relaunched with debug port
  CdpClient("http://127.0.0.1:9223")   # isolated automation Chromium
"""
import json, os, subprocess, time

CDP_DAEMON = "/home/ken/Projects/fastagent/cdp-daemon.mjs"

class CdpClient:
    def __init__(self, base=None):
        self.base = base or os.environ.get("CDP_BASE", "http://127.0.0.1:9223")
        self._logf = open("/tmp/cdp-daemon.log", "ab")
        env = dict(os.environ, CDP_BASE=self.base)
        self.p = subprocess.Popen(
            ["node", CDP_DAEMON], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self._logf, text=True, bufsize=1, env=env)
        self._next_id = 1
        r = self.call("ping")
        if not r.get("cdp_base"):
            raise RuntimeError(f"cdp daemon ping failed: {r}")

    def call(self, cmd, args=None, timeout_note=""):
        rid = self._next_id; self._next_id += 1
        req = {"id": rid, "cmd": cmd, "args": args or {}}
        t0 = time.time()
        self.p.stdin.write(json.dumps(req) + "\n"); self.p.stdin.flush()
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError(f"cdp daemon died during {cmd}; see /tmp/cdp-daemon.log rc={self.p.poll()}")
        try:
            resp = json.loads(line)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"cdp daemon garbled reply to {cmd}: {line[:200]!r}") from e
        if resp.get("id") != rid:
            raise RuntimeError(f"cdp reply id mismatch: want {rid} got {resp.get('id')} raw={line[:200]!r}")
        if not resp.get("ok"):
            raise RuntimeError(f"cdp {cmd} failed: {resp.get('error')}")
        resp["_wall_ms"] = round((time.time() - t0) * 1000)
        return resp["result"]

    # --- convenience wrappers ---
    def ping(self): return self.call("ping")
    def targets(self, media=True): return self.call("targets", {"media": media})["targets"]
    def new_tab(self, url="about:blank"): return self.call("new_tab", {"url": url})
    def goto(self, url, **kw): return self.call("goto", {"url": url, **kw})
    def wait_selector(self, selector, **kw): return self.call("wait_selector", {"selector": selector, **kw})
    def click_text(self, text, **kw): return self.call("click_text", {"text": text, **kw})
    def click_selector(self, selector, **kw): return self.call("click_selector", {"selector": selector, **kw})
    def links(self, selector="a", limit=30): return self.call("links", {"selector": selector, "limit": limit})["links"]
    def text(self, max_chars=8000, selector=None, **kw):
        args = {"max_chars": max_chars, **kw}
        if selector: args["selector"] = selector
        return self.call("text", args)["text"]
    def eval(self, expression, **kw): return self.call("eval", {"expression": expression, **kw}).get("value")
    def media_state(self, all_=False, **kw):
        return self.call("media_state", {"all": all_, **kw})
    def media_pause(self, all_=False, **kw): return self.call("media_pause", {"all": all_, **kw})
    def media_play(self, all_=False, **kw): return self.call("media_play", {"all": all_, **kw})
    def pause_all_media(self, **kw): return self.call("pause_all_media", kw)
    def screenshot(self, path, **kw): return self.call("screenshot", {"path": path, **kw})
    def close_target(self, **kw): return self.call("close", kw)
    def activate(self, **kw): return self.call("activate", kw)

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=3)
        except Exception:
            self.p.kill()
        try: self._logf.close()
        except Exception: pass
