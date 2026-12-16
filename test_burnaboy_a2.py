#!/usr/bin/env python3
"""BurnaBoy phase A2: groq planner with corrected state (no playing YAMOTO window exists)."""
import json, re, subprocess, sys, time, urllib.request, urllib.error
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
from fastctl import cursorpos
from fastctl3 import Daemon3

def clients():
    return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))

cl = clients()
for c in cl:
    print("window:", c["class"], "|", c["title"][:70], "| at", c["at"], "size", c["size"])
state = {"cursor": list(cursorpos()), "screen": [1920, 1200],
         "windows": [{"class": c["class"], "title": c["title"], "at": c["at"], "size": c["size"]} for c in cl]}
playing = [c for c in cl if c["class"] == "chromium" and ("YouTube" in c["title"] or "VIDEO" in c["title"].upper())]
print("playing youtube windows in state:", [(c["title"][:50]) for c in playing])

agent_md = open("/home/ken/.config/opencode/agents/fastagent-planner.md").read()
system = agent_md.split("---", 2)[2].strip()
gkey = open("/home/ken/Projects/homelab/groq_api_key.txt").read().strip().split()[0]
model = "qwen/qwen3.8-27b"
for line in open("/home/ken/Projects/homelab/.env.secrets.backup"):
    if line.startswith("GROQ_MODEL="):
        model = line.strip().split("=", 1)[1]
user = (
    "Goal: No tab is currently playing music (verify from the state: there is no YouTube video window, "
    "so do NOT try to pause anything). Focus the Chromium window titled 'Activity | OpenRouter - Chromium'. "
    "Open a new tab with key Ctrl+T. Focus the address bar with key Ctrl+L. "
    "Type exactly this and press Enter: https://www.youtube.com/results?search_query=burnaboy+low\n"
    "Wait 4 seconds. Screenshot the Chromium search-results window to /tmp/burnaboy-results.png. "
    "Finish focused on that Chromium search window.\n"
    f"State: {json.dumps(state)}"
)
payload = {"model": model, "temperature": 0, "max_tokens": 800,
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
    print(f"PLANNER HTTP {e.code}: {e.read().decode()[:300]!r}"); sys.exit(1)
dt = time.time() - t0
text = resp["choices"][0]["message"]["content"]
print(f"groq planner ({model}) reply in {dt:.2f}s usage={resp.get('usage')}")
print("plan:", text[:1000].replace("\n", " "))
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
print(f"plan validated ({len(plan)} steps) - executing...")
d = Daemon3()
try:
    d.run(plan, restore=True, label="burnaboy-A2")
    print("PHASE A2 DONE")
finally:
    d.close()
cl = clients()
for c in cl:
    if c["class"] == "chromium":
        print("chromium now:", c["title"][:90], c["at"], c["size"])
