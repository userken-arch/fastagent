#!/usr/bin/env python3
"""Planner demo v6: Groq (qwen/qwen3.8-27b) via chat completions, key read in-process
from homelab file (never printed). System prompt = fastagent-planner agent body."""
import json, re, subprocess, sys, time, urllib.request, urllib.error
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
from fastctl import cursorpos
from fastctl3 import Daemon3

def clients():
    return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))

gkey = open("/home/ken/Projects/homelab/openrouter_api_key.txt").read().strip().split()[0]
agent_md = open("/home/ken/.config/opencode/agents/fastagent-planner.md").read()
system = agent_md.split("---", 2)[2].strip()
model = "qwen/qwen3.8-27b"
for line in open("/home/ken/Projects/homelab/.env.secrets.backup"):
    if line.startswith("GROQ_MODEL="):
        model = line.strip().split("=", 1)[1]

cl = clients()
state = {"cursor": list(cursorpos()), "screen": [1920, 1200],
         "windows": [{"class": c["class"], "title": c["title"], "at": c["at"], "size": c["size"]} for c in cl]}
user = (
    "Goal: Focus the foot terminal whose title starts with 'OC'. Click the centre of that window. "
    "Screenshot that exact window to /tmp/fastagent-shot.png. Move the mouse to (960, 600). "
    "Finish with that foot terminal focused.\n"
    f"State: {json.dumps(state)}"
)
payload = {"model": model, "temperature": 0, "max_tokens": 500,
           "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
req = urllib.request.Request("https://api.groq.com/openai/v1/chat/completions",
    data=json.dumps(payload).encode(),
    headers={"Authorization": f"Bearer {gkey}", "Content-Type": "application/json", "User-Agent": UA}, method="POST")
t0 = time.time()
try:
    with urllib.request.urlopen(req, timeout=90) as r:
        resp = json.loads(r.read().decode())
except urllib.error.HTTPError as e:
    print(f"PLANNER GROQ: HTTP {e.code} {e.read().decode()[:400]!r}"); sys.exit(1)
dt = time.time() - t0
text = resp["choices"][0]["message"]["content"]
print(f"groq planner ({model}) reply in {dt:.2f}s usage={resp.get('usage')}")
print("plan text:", text[:700].replace("\n", " "))
m = re.search(r"\[.*\]", text, re.S)
assert m, "no JSON plan"
plan = json.loads(m.group(0))
ALLOWED = {"focus", "focus_contains", "click_window_centre", "move_window_centre", "shot_window",
           "move", "path", "click", "dblclick", "drag", "scroll", "shot", "assert_active",
           "sleep", "vk_type", "vk_key", "key", "type", "hold", "clipwrite", "clipassert"}
for s in plan:
    assert isinstance(s, dict) and s.get("do") in ALLOWED, f"bad step {s!r}"
    if s.get("do") in ("shot", "shot_window"):
        assert str(s.get("path", "")).startswith("/tmp/"), f"bad shot path {s!r}"
    if s.get("do") == "vk_type":
        assert s.get("expect_class"), f"vk_type missing expect_class {s!r}"
print(f"plan validated ({len(plan)} steps)")
d = Daemon3()
try:
    d.run(plan, restore=True, label="planner-groq")
    print("PLANNER DEMO6 (GROQ): PASS")
finally:
    d.close()
print("final clients:", [(c["class"], c["title"][:40]) for c in clients()])
