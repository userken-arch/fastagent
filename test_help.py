#!/usr/bin/env python3
"""A/B help test: ONE Groq planner turn -> validated plan -> Daemon3 executes a real
multi-step terminal task unattended. Verify by report file + screenshot + clipboard."""
import json, re, subprocess, sys, time, urllib.request, urllib.error
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
from fastctl import ev, active, focus, cursorpos
from fastctl3 import Daemon3

def clients():
    return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))

d = Daemon3()
print("daemon up")
# save clipboard to restore afterwards
initial_clip = ""
for _ in range(5):
    initial_clip = d.fd.clipread()
    if initial_clip:
        break
    time.sleep(0.2)
print(f"clipboard saved (len={len(initial_clip)})")

# open scratch bash terminal (outer script does setup; planner+daemon do the task)
before = {c["address"] for c in clients()}
ev('hl.dispatch(hl.dsp.exec_cmd("foot"))')
nf = None
for _ in range(30):
    time.sleep(0.3)
    news = [c for c in clients() if c["class"] == "foot" and c["address"] not in before]
    if news: nf = news[0]; break
assert nf, "no scratch foot opened"
print("scratch foot:", nf["address"], nf["title"], nf["at"], nf["size"])

cl = clients()
state = {"cursor": list(cursorpos()), "screen": [1920, 1200],
         "windows": [{"class": c["class"], "title": c["title"], "at": c["at"], "size": c["size"]} for c in cl]}
agent_md = open("/home/ken/.config/opencode/agents/fastagent-planner.md").read()
system = agent_md.split("---", 2)[2].strip()
gkey = open("/home/ken/Projects/homelab/groq_api_key.txt").read().strip().split()[0]
model = "qwen/qwen3.8-27b"
for line in open("/home/ken/Projects/homelab/.env.secrets.backup"):
    if line.startswith("GROQ_MODEL="):
        model = line.strip().split("=", 1)[1]
user = (
    "Goal: Focus the foot terminal whose title contains 'static-dev'. "
    "Type this command exactly and press Enter: { uname -n; free -h | head -2; df -h / | tail -1; } > /tmp/fastagent-report.txt; echo WROTE-REPORT\n"
    "Wait 1 second. Screenshot that terminal window to /tmp/fastagent-report.png. "
    "Write 'fastagent-report-ok' to the clipboard and assert the clipboard contains 'fastagent-report-ok'. "
    "Then type 'exit' followed by Enter in that same terminal to close it. "
    "Finish by focusing the foot terminal whose title starts with 'OC'.\n"
    f"State: {json.dumps(state)}"
)
payload = {"model": model, "temperature": 0, "max_tokens": 700,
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
print("plan:", text[:900].replace("\n", " "))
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
print(f"plan validated ({len(plan)} steps) - executing via daemon...")
t1 = time.time()
try:
    d.run(plan, restore=True, label="help-test")
    print(f"EXECUTION PASS in {time.time()-t1:.2f}s")
finally:
    pass
# clipboard check + restore original
clip_now = d.fd.clipread()
print(f"clipboard after plan: {clip_now[:80]!r}")
d.fd.clipwrite(initial_clip)
print("clipboard restored to saved value")
d.close()
print("final clients:", [(c["class"], c["title"][:40]) for c in clients()])
print(f"TOTAL planner+execution wall (planner {dt:.2f}s + exec {time.time()-t1:.2f}s)")
