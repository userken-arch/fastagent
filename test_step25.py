#!/usr/bin/env python3
import json, os, subprocess, sys, time, urllib.request, urllib.error, re
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
from fastctl import ev, active, focus, cursorpos
from fastctl3 import Daemon3

def clients():
    return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))

d = Daemon3()
print("daemon up: fastd ping ok, pointer server ok")
orig_cursor = cursorpos()
oc = next(c for c in clients() if c["class"] == "foot" and c["title"].startswith("OC"))

# ---------- 1. vk typing bench (hold 6 vs hold 1), tee-verified ----------
open("/tmp/fastd-vk-bench.txt", "w").close()
before = {c["address"] for c in clients()}
ev('hl.dispatch(hl.dsp.exec_cmd("foot -e tee /tmp/fastd-vk-bench.txt"))')
nf = None
for _ in range(30):
    time.sleep(0.3)
    news = [c for c in clients() if c["class"] == "foot" and c["address"] not in before]
    if news: nf = news[0]; break
assert nf, "no bench foot"
focus("foot", nf["title"]); time.sleep(0.4)
assert active()[2] == nf["address"], "bench foot not focused, aborting typing"
print("bench foot focused:", active()[:2])

d.fd.set_hold(6)
t0 = time.time(); ack, _ = d.fd.type_vk("hold6-ok 12345\n"); dt6 = time.time() - t0
time.sleep(0.5)
c1 = open("/tmp/fastd-vk-bench.txt").read()
print(f"hold6: ack={ack!r} wall={dt6*1000:.0f}ms tee_ok={'hold6-ok 12345' in c1}")

d.fd.set_hold(1)
assert active()[2] == nf["address"], "bench foot lost focus before hold1 bench"
t0 = time.time(); ack, _ = d.fd.type_vk("x" * 200 + "\n"); dt1 = time.time() - t0
time.sleep(0.6)
lines = open("/tmp/fastd-vk-bench.txt").read().splitlines()
x_ok = len(lines) >= 2 and lines[1] == "x" * 200
print(f"hold1: ack={ack!r} wall={dt1*1000:.0f}ms rate={200/dt1:.0f} chars/s exact200x={x_ok}")
d.fd.set_hold(6)

# cleanup bench foot via window.kill (title=="foot")
ev('for _,w in ipairs(hl.get_windows({class="foot", title="foot"})) do hl.dispatch(hl.dsp.window.kill({ window = w })) end')
time.sleep(0.8)
print("foot windows after bench cleanup:", [(c["title"]) for c in clients() if c["class"] == "foot"])

# ---------- 2. shot + clip via daemon plan ----------
d.run([
    {"do": "clipwrite", "text": "step25-clip-ok"},
    {"do": "clipassert", "contains": "step25-clip-ok", "timeout": 3},
    {"do": "shot", "x": 0, "y": 0, "w": 1920, "h": 1200, "path": "/tmp/step25-full.png"},
    {"do": "shot", "x": 200, "y": 200, "w": 400, "h": 300, "path": "/tmp/step25-crop.png"},
], label="step25-media")

# ---------- 3. planner demo: one LLM turn -> JSON plan -> daemon executes ----------
key = open(os.path.expanduser("~/.config/fastagent/anthropic_key")).read().strip()
cl = clients()
oc = next(c for c in cl if c["class"] == "foot" and c["title"].startswith("OC"))
state = {
    "cursor": list(cursorpos()),
    "windows": [{"class": c["class"], "title": c["title"], "at": c["at"], "size": c["size"]} for c in cl],
}
system = (
    "You are the planner for a local GUI automation daemon on a Hyprland/Wayland desktop. "
    "Reply with ONLY a JSON array of step objects, no prose, no markdown fences. "
    "Supported steps (fields): "
    '{"do":"focus","class":"<class>","title":"<exact title, optional>"} '
    '{"do":"move","x":<int>,"y":<int>} '
    '{"do":"path","points":[[x,y],...]} '
    '{"do":"click","x":<int>,"y":<int>,"button":"left|right|middle"} '
    '{"do":"shot","x":<int>,"y":<int>,"w":<int>,"h":<int>,"path":"<abs path>"} '
    '{"do":"assert_active","class":"<class>"} '
    '{"do":"sleep","s":<seconds>} '
    '{"do":"vk_type","text":"<text>","expect_class":"<class>"} '
    "Coordinates are global screen pixels. Window centre = at + size/2 per axis. "
    "vk_type steps MUST include expect_class. Keep the plan under 10 steps."
)
user = (
    "Goal: Focus the foot terminal whose title starts with 'OC'. Move the mouse to the centre of that window. "
    "Take a cropped screenshot of that exact window rectangle to /tmp/fastagent-shot.png. "
    "Move the mouse to (960, 600). Finish with that foot terminal focused.\n"
    f"State: {json.dumps(state)}"
)
payload = {"model": "claude-haiku-5-5", "max_tokens": 700, "temperature": 0,
           "system": system, "messages": [{"role": "user", "content": user}]}
req = urllib.request.Request(
    "https://opencode.ai/inference/anthropic/v1/messages", data=json.dumps(payload).encode(),
    headers={"Authorization": f"Bearer {key}", "anthropic-version": "2023-06-01",
             "Content-Type": "application/json",
             "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"},
    method="POST")
t0 = time.time()
try:
    with urllib.request.urlopen(req, timeout=60) as r:
        resp = json.loads(r.read().decode())
    print(f"planner API ok in {time.time()-t0:.1f}s usage={resp.get('usage')}")
    text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    usage = resp.get("usage", {})
    cost = (usage.get("input_tokens", 0) * 0.10 + usage.get("output_tokens", 0) * 0.50) / 1_000_000
    print(f"planner est cost: ${cost:.5f} (haiku $0.10/$0.50 per MTok)")
    m = re.search(r"\[.*\]", text, re.S)
    plan = json.loads(m.group(0)) if m else None
    print("planner raw plan:", text[:600].replace("\n", " "))
    assert isinstance(plan, list) and plan, "no JSON plan parsed"
    d.run(plan, restore=True, label="planner-demo")
    print("PLANNER DEMO: PASS")
except Exception as e:
    print(f"PLANNER DEMO: FAIL/SKIPPED - {e}")

d.close()
print("final clients:", [(c["class"], c["title"][:40]) for c in clients()])
print("active at end:", active()[:2], "cursor:", cursorpos())
