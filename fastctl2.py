#!/usr/bin/env python3
"""fastctl2 / Step 1 daemon core.

Persistent virtual-pointer server (vinput2 serve) + Hyprland socket client
(reused from fastctl) + batch program executor with snapshot/restore.

A *plan* is a list of step dicts, executed locally in one run with local
asserts/waits - no LLM round-trip per action:
  {"do":"move","x":..,"y":..}        {"do":"path","points":[[x,y],...],"interval":0.008}
  {"do":"click","x":..,"y":..,"button":"left|right|middle"}
  {"do":"dblclick","x":..,"y":..}    {"do":"drag","x1":..,"y1":..,"x2":..,"y2":..}
  {"do":"scroll","x":..,"y":..,"delta":720}
  {"do":"focus","class":"chromium"}  {"do":"focus","class":"foot","title":"..."}
  {"do":"key","mods":"CTRL","key":"t"}
  {"do":"type","text":"...","expect_class":"foot"}   (asserts focus first)
  {"do":"assert_active","class":"chromium"}
  {"do":"sleep","s":0.5}
On failure: snapshot (cursor + active window) is restored, exception propagates.
"""
import json, subprocess, sys, time
sys.path.insert(0, "/home/ken/Projects/fastagent")
import fastctl as F  # ev, active, focus, type_text, key, cursorpos, path, clients helpers

VINPUT = "/home/ken/Projects/fastagent/vinput2"

class PointerServer:
    def __init__(self):
        self.p = subprocess.Popen([VINPUT, "serve"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, bufsize=1)
    def _cmd(self, line):
        self.p.stdin.write(line + "\n"); self.p.stdin.flush()
        ack = self.p.stdout.readline().strip()
        if ack != "ok":
            raise RuntimeError(f"vinput-serve: {line!r} -> {ack!r}")
    def move(self, x, y): self._cmd(f"move {int(x)} {int(y)}")
    def click(self, x, y, button="left"): self._cmd(f"click {int(x)} {int(y)} {button}")
    def dblclick(self, x, y): self._cmd(f"dblclick {int(x)} {int(y)}")
    def drag(self, x1, y1, x2, y2): self._cmd(f"drag {int(x1)} {int(y1)} {int(x2)} {int(y2)}")
    def scroll(self, x, y, delta=120): self._cmd(f"scroll {int(x)} {int(y)} {int(delta)}")
    def close(self):
        try:
            self.p.stdin.write("quit\n"); self.p.stdin.flush(); self.p.wait(timeout=3)
        except Exception:
            self.p.kill()

class Daemon:
    def __init__(self):
        self.ptr = PointerServer()
    def close(self):
        self.ptr.close()
    def clients(self):
        return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))
    def focus_class(self, cls):
        F.ev(f'for _,w in ipairs(hl.get_windows({{class="{cls}"}})) do hl.dispatch(hl.dsp.focus({{ window = w }})) end')
        time.sleep(0.25)
    def run(self, plan, restore=True):
        snap_cursor = F.cursorpos()
        snap_active = F.active()  # (class, title, addr)
        log = []
        t_start = time.time()
        def restore_state():
            try:
                F.move(*snap_cursor)
            except Exception:
                pass
            try:
                if snap_active[0]:
                    F.focus(snap_active[0], snap_active[1])
            except Exception:
                pass
        try:
            for i, step in enumerate(plan):
                t0 = time.time()
                do = step.get("do")
                if do == "move":
                    self.ptr.move(step["x"], step["y"])
                elif do == "path":
                    F.path([tuple(p) for p in step["points"]], interval=step.get("interval", 0.008))
                elif do == "click":
                    self.ptr.click(step["x"], step["y"], step.get("button", "left"))
                elif do == "dblclick":
                    self.ptr.dblclick(step["x"], step["y"])
                elif do == "drag":
                    self.ptr.drag(step["x1"], step["y1"], step["x2"], step["y2"])
                elif do == "scroll":
                    self.ptr.scroll(step["x"], step["y"], step.get("delta", 120))
                elif do == "focus":
                    if "title" in step:
                        F.focus(step["class"], step["title"])
                    else:
                        self.focus_class(step["class"])
                elif do == "key":
                    F.key(step.get("mods", ""), step["key"])
                elif do == "type":
                    a = F.active()
                    exp = step.get("expect_class")
                    if exp and a[0] != exp:
                        raise AssertionError(f"step {i}: type refused, active={a[:2]} expected class {exp}")
                    F.type_text(step["text"])
                elif do == "assert_active":
                    a = F.active()
                    if a[0] != step["class"]:
                        raise AssertionError(f"step {i}: assert_active {a[:2]} != class {step['class']}")
                elif do == "sleep":
                    time.sleep(step.get("s", 0.3))
                else:
                    raise ValueError(f"unknown step {do!r}")
                dt = time.time() - t0
                log.append(f"[{i}] {do} ok ({dt:.2f}s)")
                print(log[-1], flush=True)
        except Exception as e:
            print(f"PLAN FAILED: {e} - restoring snapshot", flush=True)
            if restore:
                restore_state()
            raise
        if restore:
            restore_state()
        print(f"plan done in {time.time()-t_start:.2f}s, restored cursor={F.cursorpos()} active={F.active()[:2]}", flush=True)
        return log

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "demo"
    d = Daemon()
    try:
        if mode == "bench":
            orig = F.cursorpos()
            t0 = time.time()
            for i in range(200):
                d.ptr.move(400 + i * 3, 300)
            dt = time.time() - t0
            print(f"serve moves: 200 in {dt:.3f}s = {200/dt:.0f}/s ({dt/200*1000:.2f} ms each)")
            # 10 clicks at app point (1437,600 = this session's terminal) - harmless focus/cursor placement
            t0 = time.time()
            for _ in range(10):
                d.ptr.click(1437, 600)
            dt = time.time() - t0
            print(f"serve clicks: 10 in {dt:.3f}s = {dt/10*1000:.1f} ms each (incl. 45ms press hold)")
            F.move(*orig)
            print("cursor restored:", F.cursorpos())
        elif mode == "demo":
            cl = d.clients()
            chrom = next(c for c in cl if c["class"] == "chromium")
            oc = next(c for c in cl if c["class"] == "foot")
            cx = chrom["at"][0] + chrom["size"][0] // 2
            cy = chrom["at"][1] + chrom["size"][1] // 2
            print(f"demo: chromium centre {cx},{cy}; oc={oc['title']!r}")
            d.run([
                {"do": "focus", "class": "chromium"},
                {"do": "path", "points": [[cx, cy]]},
                {"do": "click", "x": cx, "y": cy},
                {"do": "assert_active", "class": "chromium"},
                {"do": "sleep", "s": 0.7},
                {"do": "click", "x": cx, "y": cy},
                {"do": "focus", "class": "foot", "title": oc["title"]},
            ])
        else:
            print("usage: fastctl2.py [bench|demo]")
    finally:
        d.close()
