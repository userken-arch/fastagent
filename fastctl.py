#!/usr/bin/env python3
"""fastctl - fast GUI control for Hyprland via its IPC socket.

One execution can: move the mouse along a smooth path, type into the
focused window, send key combos, focus windows by class/title.
No per-action hyprctl process spawn: requests go straight to
$XDG_RUNTIME_DIR/hypr/<sig>/.socket.sock.
"""
import glob, json, math, os, socket, subprocess, sys, time

SOCK = sorted(glob.glob(os.path.expandvars("$XDG_RUNTIME_DIR/hypr/*/.socket.sock")))[0]

def cmd(req: str, timeout=5.0) -> str:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(SOCK)
        s.sendall(req.encode())
        out = b""
        while True:
            try:
                chunk = s.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                break
            out += chunk
            if len(chunk) < 65536:
                break
    return out.decode(errors="replace").strip()

def ev(lua: str) -> str:
    r = cmd(f"eval {lua}")
    if r.startswith("error"):
        raise RuntimeError(f"eval failed ({lua[:80]}...): {r}")
    return r

def cursorpos():
    r = cmd("cursorpos")
    x, y = r.split(",")
    return int(x), int(y)

def move(x, y):
    ev(f"hl.dispatch(hl.dsp.cursor.move({{ x = {int(x)}, y = {int(y)} }}))")

def active():
    out = subprocess.check_output(["hyprctl", "-j", "activewindow"], text=True)
    d = json.loads(out)
    return d.get("class", ""), d.get("title", ""), d.get("address", "")

def focus(cls: str, title: str):
    ev(f'for _,w in ipairs(hl.get_windows({{class="{cls}", title="{title}"}})) do '
       f'hl.dispatch(hl.dsp.focus({{ window = w }})) end')
    time.sleep(0.15)

# char -> (mods, base key name). Hyprland wants BASE key + SHIFT, not shifted keysyms.
CHARMAP = {}
for c in "abcdefghijklmnopqrstuvwxyz": CHARMAP[c] = ("", c)
for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ": CHARMAP[c] = ("SHIFT", c.lower())
for c in "0123456789": CHARMAP[c] = ("", c)
CHARMAP.update({
    " ": ("", "space"), "\n": ("", "Return"), "\t": ("", "Tab"),
    ".": ("", "period"), ",": ("", "comma"), ";": ("", "semicolon"),
    ":": ("SHIFT", "semicolon"), "'": ("", "apostrophe"), '"': ("SHIFT", "apostrophe"),
    "-": ("", "minus"), "_": ("SHIFT", "minus"), "=": ("", "equal"), "+": ("SHIFT", "equal"),
    "/": ("", "slash"), "?": ("SHIFT", "slash"), "\\": ("", "backslash"), "|": ("SHIFT", "backslash"),
    "[": ("", "bracketleft"), "]": ("", "bracketright"),
    "{": ("SHIFT", "bracketleft"), "}": ("SHIFT", "bracketright"),
    "`": ("", "grave"), "~": ("SHIFT", "grave"),
    "!": ("SHIFT", "1"), "@": ("SHIFT", "2"), "#": ("SHIFT", "3"), "$": ("SHIFT", "4"),
    "%": ("SHIFT", "5"), "^": ("SHIFT", "6"), "&": ("SHIFT", "7"), "*": ("SHIFT", "8"),
    "(": ("SHIFT", "9"), ")": ("SHIFT", "0"), "<": ("SHIFT", "comma"), ">": ("SHIFT", "period"),
})

def type_text(text: str):
    items = []
    for ch in text:
        if ch not in CHARMAP:
            raise ValueError(f"no mapping for {ch!r}")
        m, k = CHARMAP[ch]
        items.append('{mods="%s",key="%s"}' % (m, k))
    ev("for _,k in ipairs({" + ",".join(items) + "}) do hl.dispatch(hl.dsp.send_shortcut(k)) end")

def key(mods: str, k: str):
    ev(f'hl.dispatch(hl.dsp.send_shortcut({{ mods="{mods}", key="{k}" }}))')

VINPUT = "/home/ken/Projects/fastagent/vinput2"

def click(x, y, button="left"):
    """Real button press+release via zwlr_virtual_pointer (no sudo/uinput)."""
    r = subprocess.run([VINPUT, "click", str(int(x)), str(int(y)), button],
                       capture_output=True, text=True)
    if r.returncode != 0 or "error" in r.stderr:
        raise RuntimeError(f"vinput click failed: {r.stderr.strip()}")

def dblclick(x, y):
    r = subprocess.run([VINPUT, "dblclick", str(int(x)), str(int(y))],
                       capture_output=True, text=True)
    if r.returncode != 0 or "error" in r.stderr:
        raise RuntimeError(f"vinput dblclick failed: {r.stderr.strip()}")

def drag(x1, y1, x2, y2):
    r = subprocess.run([VINPUT, "drag", str(int(x1)), str(int(y1)), str(int(x2)), str(int(y2))],
                       capture_output=True, text=True)
    if r.returncode != 0 or "error" in r.stderr:
        raise RuntimeError(f"vinput drag failed: {r.stderr.strip()}")

def scroll(x, y, delta=120):
    r = subprocess.run([VINPUT, "scroll", str(int(x)), str(int(y)), str(int(delta))],
                       capture_output=True, text=True)
    if r.returncode != 0 or "error" in r.stderr:
        raise RuntimeError(f"vinput scroll failed: {r.stderr.strip()}")

def path(points, step_px=14, interval=0.008):
    """Smooth mouse path through absolute points; deterministic timing."""
    x0, y0 = cursorpos()
    pts = [(x0, y0)] + list(points)
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        dist = math.hypot(bx - ax, by - ay)
        n = max(1, int(dist / step_px))
        for i in range(1, n + 1):
            t0 = time.time()
            move(ax + (bx - ax) * i / n, ay + (by - ay) * i / n)
            dt = interval - (time.time() - t0)
            if dt > 0:
                time.sleep(dt)

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "demo"
    if mode == "bench":
        # 200 socket moves, no sleep: raw throughput
        orig = cursorpos()
        t0 = time.time()
        for i in range(200):
            move(400 + i * 3, 300)
        dt = time.time() - t0
        move(*orig)
        print(f"socket moves: 200 in {dt:.3f}s = {200/dt:.0f}/s ({dt/200*1000:.2f} ms each)")
        # typing throughput: 200 chars in ONE eval would go to focused window -
        # only safe into scratch; caller must focus scratch first. Skip here.
    elif mode == "demo":
        orig = cursorpos()
        print(f"demo start, cursor at {orig}, active={active()}")
        t0 = time.time()
        path([(960, 250), (1500, 250), (1500, 850), (420, 850), (420, 250), (960, 400)], interval=0.008)
        focus("foot", "foot")  # scratch tee terminal
        cls, title, _ = active()
        print(f"focused scratch? class={cls} title={title}")
        assert cls == "foot" and title == "foot", "refusing to type: scratch foot not focused"
        type_text("fastctl demo OK - one execution, no screenshots\n")
        path([orig], interval=0.008)
        print(f"demo done in {time.time()-t0:.2f}s, cursor restored to {cursorpos()}")
    else:
        print("usage: fastctl.py [bench|demo]")
