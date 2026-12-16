#!/usr/bin/env python3
"""Planner demo: free-model (Muse Ember 1.1 Free via `opencode run`) emits a JSON plan,
daemon validates + executes it locally. No paid API, no credits needed."""
import json, re, subprocess, sys, time
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
from fastctl import cursorpos
from fastctl3 import Daemon3

def clients():
    return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))

cl = clients()
state = {
    "cursor": list(cursorpos()),
    "screen": [1920, 1200],
    "windows": [{"class": c["class"], "title": c["title"], "at": c["at"], "size": c["size"]} for c in cl],
}
prompt = (
    "You are the planner for a local GUI automation daemon on a Hyprland/Wayland desktop. "
    "Reply with ONLY a JSON array of step objects. No prose, no markdown fences, and do not call any tools.\n"
    "Supported steps:\n"
    '{"do":"focus","class":"<class>","title":"<exact title, optional>"} '
    '{"do":"move","x":<int>,"y":<int>} '
    '{"do":"path","points":[[x,y],...]} '
    '{"do":"click","x":<int>,"y":<int>,"button":"left|right|middle"} '
    '{"do":"shot","x":<int>,"y":<int>,"w":<int>,"h":<int>,"path":"<abs path under /tmp/>"} '
    '{"do":"assert_active","class":"<class>"} '
    '{"do":"sleep","s":<seconds>} '
    '{"do":"vk_type","text":"<text>","expect_class":"<class>"} '
    '{"do":"clipwrite","text":"<text>"} '
    '{"do":"clipassert","contains":"<text>"} '
    '{"do":"drag","x1":<int>,"y1":<int>,"x2":<int>,"y2":<int>} '
    '{"do":"scroll","x":<int>,"y":<int>,"delta":<int>} '
    '{"do":"key","mods":"<e.g. CTRL>","key":"<name>"} '
    '{"do":"hold","ms":<int>}\n'
    "Coordinates are global screen pixels. Window centre = at + size/2 per axis. "
    "vk_type steps MUST include expect_class. Keep the plan under 10 steps.\n\n"
    "Goal: Focus the foot terminal whose title starts with 'OC'. Move the mouse to the centre of that window. "
    "Take a cropped screenshot of that exact window rectangle to /tmp/fastagent-shot.png. "
    "Move the mouse to (960, 600). Finish with that foot terminal focused.\n\n"
    f"State: {json.dumps(state)}"
)
print("state:", json.dumps(state)[:300], "...")
t0 = time.time()
proc = subprocess.run(
    ["opencode", "run", "--archived", "--model", "opencode/muse-ember-1.1-free",
     "--format", "json", prompt],
    capture_output=True, text=True, timeout=240, cwd="/home/ken/Projects/fastagent")
dt = time.time() - t0
texts, usage = [], {}
for line in proc.stdout.splitlines():
    try:
        ev = json.loads(line)
    except Exception:
        continue
    part = ev.get("part") or {}
    if ev.get("type") == "text" and part.get("type") == "text":
        texts.append(part.get("text", ""))
    if ev.get("type") == "step_finish" and "tokens" in part:
        usage = part.get("tokens", {})
print(f"planner call: {dt:.1f}s rc={proc.returncode} usage={usage} cost=$0 (free)")
text = "".join(texts)
print("planner text:", text[:800].replace("\n", " "))
m = re.search(r"\[.*\]", text, re.S)
if not m:
    print("PLANNER DEMO: FAIL - no JSON array in reply"); sys.exit(1)
plan = json.loads(m.group(0))
print(f"parsed plan ({len(plan)} steps):", json.dumps(plan)[:500])
ALLOWED = {"focus", "move", "path", "click", "dblclick", "drag", "scroll", "shot",
           "assert_active", "sleep", "vk_type", "vk_key", "key", "type", "hold",
           "clipwrite", "clipassert"}
for s in plan:
    assert isinstance(s, dict) and s.get("do") in ALLOWED, f"bad step {s!r}"
    if s.get("do") == "shot":
        assert str(s.get("path", "")).startswith("/tmp/"), f"shot path not under /tmp: {s!r}"
    if s.get("do") == "vk_type":
        assert s.get("expect_class"), f"vk_type missing expect_class: {s!r}"
print("plan validated against allowlist")
d = Daemon3()
try:
    d.run(plan, restore=True, label="planner-ember")
    print("PLANNER DEMO: PASS")
finally:
    d.close()
print("final clients:", [(c["class"], c["title"][:40]) for c in clients()])
