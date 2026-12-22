#!/usr/bin/env python3
"""Step 2.5 daemon: unified client over fastctl (Hyprland socket + send_shortcut typing,
legacy), fastctl2 PointerServer (persistent virtual pointer), and fastd
(persistent virtual keyboard + clipboard + damage screencopy).

Plan steps (executed locally in one run, with snapshot/restore):
  move/path/click/dblclick/drag/scroll/focus/key/type/assert_active/sleep   (fastctl2 inherited set)
  vk_type   {text, expect_class?}     virtual-keyboard typing via fastd
  vk_key    {name, mods?}             e.g. name=Return, mods="ctrl,shift"
  hold      {ms}                      virtual-key press-hold tuner
  clipwrite {text}
  clipassert{contains, timeout?}      polls daemon clipboard cache until match
  shot      {x,y,w,h,path}            damage-tracked screencopy crop (PNG)
  browser_* {...}                     CDP steps via cdp-daemon (persistent):
    browser_goto/browser_new_tab/browser_activate/browser_close_tab
    browser_wait_selector/browser_wait_text
    browser_click_selector/browser_click_text   (trusted input at DOM centre)
    browser_fullscreen                          (trusted click on the player's fullscreen button)
    browser_links/browser_text/browser_eval
    browser_media_state/browser_media_pause/browser_pause_all_media/browser_media_play
    browser_assert_media {paused:bool, all?:bool}
    browser_screenshot/browser_reload/browser_targets/browser_call {cmd,args}
  atspi_* {...}                       AT-SPI semantic steps for native GTK/Qt windows:
    atspi_list
    atspi_tree      {app, interesting?}
    atspi_click     {app, role?, name_contains?, index?}
    atspi_action    {app, action, role?, name_contains?}   (named GAction, e.g. win.zoom-in-center)
    atspi_select    {app, role?, name_contains?}           (Selection.select_child — notebook tabs)
    atspi_focus     {app, role?, name_contains?, index?}   (best-effort; some adaptors reject grab_focus)
    atspi_set_value {app, value, role?, name_contains?, index?}
    atspi_text      {app, role?, name_contains?, index?}
"""
import base64, json, subprocess, sys, time
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
import fastctl as F
from cdp_client import CdpClient
from fastctl2 import PointerServer

FASTD = "/home/ken/Projects/fastagent/fastd"

class FastdClient:
    def __init__(self):
        self.p = subprocess.Popen([FASTD], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, bufsize=1)
    def cmd(self, line):
        t0 = time.time()
        self.p.stdin.write(line + "\n"); self.p.stdin.flush()
        ack = self.p.stdout.readline().strip()
        return ack, time.time() - t0
    def close(self):
        try:
            self.p.stdin.write("quit\n"); self.p.stdin.flush(); self.p.wait(timeout=3)
        except Exception:
            self.p.kill()
    # --- typed helpers ---
    @staticmethod
    def escape_text(s: str) -> str:
        return s.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t")
    def type_vk(self, text: str):
        return self.cmd("type " + self.escape_text(text))
    def key_vk(self, name: str, mods: str = ""):
        return self.cmd(f"key {name} {mods}".strip())
    def set_hold(self, ms: int):
        return self.cmd(f"hold {int(ms)}")
    def clipread(self) -> str:
        ack, _ = self.cmd("clipread")
        if not ack.startswith("clip "):
            raise RuntimeError(f"clipread ack {ack!r}")
        b64 = ack.split(" ", 1)[1]
        return "" if b64 == "-" else base64.b64decode(b64).decode(errors="replace")
    def clipwrite(self, text: str):
        return self.cmd("clipwrite " + base64.b64encode(text.encode()).decode())
    def shot(self, x, y, w, h, path):
        ack, dt = self.cmd(f"shot {int(x)} {int(y)} {int(w)} {int(h)} {path}")
        if not ack.startswith("ok shot"):
            raise RuntimeError(f"shot failed: {ack!r}")
        parts = ack.split()
        return {"cap_ms": int(parts[2]), "enc_ms": int(parts[3]), "wall_ms": round(dt * 1000)}

class Daemon3:
    def __init__(self):
        self.ptr = PointerServer()
        self.fd = FastdClient()
        self.cdp = None  # lazy: only spawned when a browser_* step runs
        self.atspi = None  # lazy: in-process AT-SPI client, created on first atspi_* step
        ack, _ = self.fd.cmd("ping")
        if ack != "ok pong":
            raise RuntimeError(f"fastd ping failed: {ack!r}")
    def close(self):
        self.ptr.close(); self.fd.close()
        if self.cdp is not None:
            self.cdp.close(); self.cdp = None
    def get_cdp(self):
        if self.cdp is None:
            self.cdp = CdpClient()
        return self.cdp
    def get_atspi(self):
        if self.atspi is None:
            from atspi_client import AtspiClient  # lazy: gi/AT-SPI may be absent on some hosts
            self.atspi = AtspiClient()
        return self.atspi
    def _atspi_step(self, step):
        do = step["do"]; c = self.get_atspi()
        app = step.get("app", "")
        kw = {k: step[k] for k in ("role", "name_contains") if k in step}
        idx = step.get("index", 0)
        if do == "atspi_list": return {"apps": c.apps()}
        if do == "atspi_tree": return c.tree(app, interesting=bool(step.get("interesting")))
        if do == "atspi_click": return c.click(app, index=idx, timeout_ms=step.get("timeout_ms", 10000), **kw)
        if do == "atspi_action": return c.do_action(app, step["action"], timeout_ms=step.get("timeout_ms", 10000), **kw)
        if do == "atspi_select": return c.select(app, timeout_ms=step.get("timeout_ms", 10000), **kw)
        if do == "atspi_focus": return c.focus(app, index=idx, timeout_ms=step.get("timeout_ms", 10000), **kw)
        if do == "atspi_set_value": return c.set_value(app, step["value"], index=idx, timeout_ms=step.get("timeout_ms", 10000), **kw)
        if do == "atspi_text": return c.get_text(app, index=idx, timeout_ms=step.get("timeout_ms", 10000), **kw)
        raise ValueError(f"unknown atspi step {do!r}")
    def _browser_step(self, step):
        do = step["do"]; cdp = self.get_cdp()
        tgt = {k: step[k] for k in ("target_id", "url_contains", "title_contains") if k in step}
        opt = lambda *ks: {k: step[k] for k in ks if k in step}
        if do == "browser_goto":
            return cdp.call("goto", {"url": step["url"], **tgt, **opt("wait_ms")})
        if do == "browser_new_tab":
            return cdp.call("new_tab", {"url": step.get("url", "about:blank"), **opt("wait_ms")})
        if do == "browser_activate":
            return cdp.call("activate", tgt)
        if do == "browser_close_tab":
            return cdp.call("close", tgt)
        if do == "browser_wait_selector":
            return cdp.call("wait_selector", {"selector": step["selector"], **tgt, **opt("timeout_ms", "poll_ms")})
        if do == "browser_wait_text":
            return cdp.call("wait_text", {"text": step["text"], **tgt, **opt("timeout_ms", "poll_ms")})
        if do == "browser_click_selector":
            return cdp.call("click_selector", {"selector": step["selector"], **tgt, **opt("index", "button", "click_count", "timeout_ms", "poll_ms")})
        if do == "browser_fullscreen":
            return cdp.call("fullscreen", tgt)
        if do == "browser_click_text":
            return cdp.call("click_text", {"text": step["text"], **tgt, **opt("selector", "exact", "exclude", "button", "click_count", "timeout_ms", "poll_ms")})
        if do == "browser_links":
            return {"links": cdp.links(step.get("selector", "a"), step.get("limit", 30))}
        if do == "browser_text":
            t = cdp.text(step.get("max_chars", 8000), selector=step.get("selector"), **tgt)
            return {"chars": len(t), "text": t} if step.get("full") else {"chars": len(t), "head": t[:300]}
        if do == "browser_eval":
            v = cdp.eval(step["expression"], **tgt)
            return {"value": v if step.get("full") else str(v)[:300]}
        if do == "browser_media_state":
            return cdp.media_state(all_=bool(step.get("all")), **tgt)
        if do == "browser_media_pause":
            return cdp.media_pause(all_=bool(step.get("all")), **tgt)
        if do == "browser_pause_all_media":
            return cdp.pause_all_media(**tgt)
        if do == "browser_media_play":
            return cdp.call("media_play", {"all": bool(step.get("all")), **tgt})
        if do == "browser_assert_media":
            want = bool(step["paused"])
            state = cdp.media_state(all_=bool(step.get("all")), **tgt)
            medias = []; sessions = []
            if step.get("all") or "targets" in state:
                for t in state.get("targets", []):
                    medias += t.get("media") or []
                    if t.get("mediaSession"):
                        sessions.append(t["mediaSession"])
            else:
                medias = state.get("media") or []
                if state.get("mediaSession"):
                    sessions.append(state["mediaSession"])
            if not medias:
                # No <video>/<audio> elements (e.g. WebAudio players): fall back to MediaSession.
                states = [s.get("playbackState") for s in sessions if s.get("playbackState")]
                if not states:
                    raise AssertionError(f"browser_assert_media: no media elements and no MediaSession (state={str(state)[:300]})")
                want_state = "none" if want else "playing"
                bad_s = [s for s in states if s != want_state]
                if bad_s:
                    raise AssertionError(f"browser_assert_media: MediaSession states {states} != expected {want_state}")
                return {"asserted_paused_via": "mediaSession", "states": states}
            bad = [m for m in medias if bool(m.get("paused")) != want]
            if bad:
                raise AssertionError(f"browser_assert_media: expected paused={want}, offenders={bad[:3]}")
            return {"asserted_paused": want, "media_count": len(medias)}
        if do == "browser_screenshot":
            return cdp.screenshot(step["path"], **tgt)
        if do == "browser_reload":
            return cdp.call("reload", {**tgt, **opt("ignore_cache")})
        if do == "browser_targets":
            return {"targets": cdp.targets(media=bool(step.get("media", True)))}
        if do == "browser_call":
            return cdp.call(step["cmd"], step.get("args", {}))
        raise ValueError(f"unknown browser step {do!r}")
    def clients(self):
        return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))
    def resolve_window(self, step):
        """Resolve a window by class/title_contains/title_exact from live clients list."""
        matches = []
        for c in self.clients():
            if step.get("class") and c["class"] != step["class"]:
                continue
            if step.get("title") and c["title"] != step["title"]:
                continue
            if step.get("title_contains") and step["title_contains"] not in c["title"]:
                continue
            matches.append(c)
        if not matches:
            raise AssertionError(f"resolve_window: no match for {step}")
        if len(matches) > 1 and not step.get("title"):
            titles = [m["title"] for m in matches]
            raise AssertionError(f"resolve_window: ambiguous {step} -> {titles}")
        return matches[0]
    def focus_class(self, cls):
        F.ev(f'for _,w in ipairs(hl.get_windows({{class="{cls}"}})) do hl.dispatch(hl.dsp.focus({{ window = w }})) end')
        time.sleep(0.25)
    def run(self, plan, restore=True, label="plan", streaming=False):
        # Browser-only plans must never touch desktop cursor/focus (user may be present).
        # Streaming plans snapshot lazily on the first non-browser step.
        plan_is_stream = streaming or not isinstance(plan, (list, tuple))
        needs_desktop = None if plan_is_stream else any(not str(s.get("do", "")).startswith("browser_") for s in plan)
        snap_cursor = None; snap_active = (None, None, None); snapped = False
        t_start = time.time(); t_perf = time.perf_counter(); first_at = None; count = 0
        def ensure_snapshot():
            nonlocal snap_cursor, snap_active, snapped, needs_desktop
            if snapped: return
            snap_cursor = F.cursorpos(); snap_active = F.active(); snapped = True; needs_desktop = True
        def restore_state():
            if snap_cursor is not None:
                try: F.move(*snap_cursor)
                except Exception: pass
            try:
                if snap_active[0]: F.focus(snap_active[0], snap_active[1])
            except Exception: pass
        if not plan_is_stream and needs_desktop:
            ensure_snapshot()
        if plan_is_stream:
            print(f"[{label}] streaming start (desktop snapshot lazy on first non-browser step)", flush=True)
        else:
            print(f"[{label}] start cursor={snap_cursor} active={snap_active[:2]} steps={len(plan)} desktop={needs_desktop}", flush=True)
        try:
            for i, step in enumerate(plan):
                t0 = time.time()
                detail = ""
                do = step.get("do")
                if not (isinstance(do, str) and do.startswith("browser_")):
                    ensure_snapshot()
                if first_at is None:
                    first_at = time.perf_counter()
                if isinstance(do, str) and do.startswith("browser_"):
                    res = self._browser_step(step)
                    # "full": true asks for the whole result (page text, eval value), not a 300-char preview.
                    detail = " " + (json.dumps(res, default=str, ensure_ascii=False) if step.get("full") else json.dumps(res, default=str)[:300])
                elif isinstance(do, str) and do.startswith("atspi_"):
                    res = self._atspi_step(step)
                    detail = " " + json.dumps(res, default=str)[:300]
                elif do == "move": self.ptr.move(step["x"], step["y"])
                elif do == "path": F.path([tuple(p) for p in step["points"]], interval=step.get("interval", 0.008))
                elif do == "click": self.ptr.click(step["x"], step["y"], step.get("button", "left"))
                elif do == "dblclick": self.ptr.dblclick(step["x"], step["y"])
                elif do == "drag": self.ptr.drag(step["x1"], step["y1"], step["x2"], step["y2"])
                elif do == "scroll": self.ptr.scroll(step["x"], step["y"], step.get("delta", 120))
                elif do == "focus":
                    if "title" in step: F.focus(step["class"], step["title"])
                    else: self.focus_class(step["class"])
                elif do == "focus_contains":
                    w = self.resolve_window({"title_contains": step["text"], **({"class": step["class"]} if step.get("class") else {})})
                    F.focus(w["class"], w["title"])
                elif do == "click_window_centre":
                    w = self.resolve_window(step)
                    cx = w["at"][0] + w["size"][0] // 2; cy = w["at"][1] + w["size"][1] // 2
                    self.ptr.click(cx, cy, step.get("button", "left"))
                elif do == "move_window_centre":
                    w = self.resolve_window(step)
                    self.ptr.move(w["at"][0] + w["size"][0] // 2, w["at"][1] + w["size"][1] // 2)
                elif do == "shot_window":
                    w = self.resolve_window(step)
                    info = self.fd.shot(w["at"][0], w["at"][1], w["size"][0], w["size"][1], step["path"])
                    print(f"[{label}]   shot_window {info} rect={w['at']}{w['size']}", flush=True)
                elif do == "key": F.key(step.get("mods", ""), step["key"])
                elif do == "type":
                    a = F.active(); exp = step.get("expect_class")
                    if exp and a[0] != exp:
                        raise AssertionError(f"step {i}: type refused, active={a[:2]} expected {exp}")
                    F.type_text(step["text"])
                elif do == "vk_type":
                    a = F.active(); exp = step.get("expect_class")
                    if exp and a[0] != exp:
                        raise AssertionError(f"step {i}: vk_type refused, active={a[:2]} expected {exp}")
                    ack, _ = self.fd.type_vk(step["text"])
                    if not ack.startswith("ok type"):
                        raise RuntimeError(f"step {i}: vk_type ack {ack!r}")
                elif do == "vk_key":
                    ack, _ = self.fd.key_vk(step["name"], step.get("mods", ""))
                    if not ack.startswith("ok"):
                        raise RuntimeError(f"step {i}: vk_key ack {ack!r}")
                elif do == "hold":
                    self.fd.set_hold(step["ms"])
                elif do == "clipwrite":
                    self.fd.clipwrite(step["text"])
                elif do == "clipassert":
                    needle = step["contains"]; timeout = step.get("timeout", 3.0)
                    deadline = time.time() + timeout; got = ""
                    while time.time() < deadline:
                        got = self.fd.clipread()
                        if needle in got: break
                        time.sleep(0.15)
                    else:
                        raise AssertionError(f"step {i}: clipassert {needle!r} not in clipboard {got[:80]!r}")
                elif do == "shot":
                    info = self.fd.shot(step["x"], step["y"], step["w"], step["h"], step["path"])
                    print(f"[{label}]   shot {info}", flush=True)
                elif do == "assert_active":
                    a = F.active()
                    if a[0] != step["class"]:
                        raise AssertionError(f"step {i}: assert_active {a[:2]} != {step['class']}")
                elif do == "sleep": time.sleep(step.get("s", 0.3))
                else: raise ValueError(f"unknown step {do!r}")
                print(f"[{label}] [{i}] {do} ok ({time.time()-t0:.2f}s){detail}", flush=True)
                count += 1
        except Exception:
            print(f"[{label}] FAILED" + (" - restoring snapshot" if (restore and snapped) else " (no desktop restore: browser-only plan/stream or restore=False)"), flush=True)
            if restore: restore_state()
            raise
        if restore and snapped: restore_state()
        _tail = f"restored cursor={F.cursorpos()} active={F.active()[:2]}" if (restore and snapped) else "desktop untouched (browser-only plan/stream)" if not needs_desktop else "snapshot NOT restored (restore=False)"
        print(f"[{label}] done in {time.time()-t_start:.2f}s {_tail}", flush=True)
        return {"steps": count, "ttfa_s": (first_at - t_perf) if first_at is not None else None,
                "total_s": time.time() - t_start, "streaming": plan_is_stream}

    def run_stream(self, step_iter, restore=True, label="stream"):
        """Execute steps as they arrive from an iterator (e.g. NDJSON planner stream)."""
        return self.run(step_iter, restore=restore, label=label, streaming=True)
