#!/usr/bin/env python3
"""Planner demo v3: minimal custom agent (fastagent-planner) via warm OpenCode server API.
Short user prompt (schema lives in agent system prompt), semantic steps, timed end-to-end."""
import base64, json, re, subprocess, sys, time, urllib.request, urllib.error
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
from fastctl import cursorpos
from fastctl3 import Daemon3

pw = json.load(open("/home/ken/.local/state/opencode/service.json"))["password"]
BASE = "http://127.0.0.1:49374"
H = {"Content-Type": "application/json",
     "Authorization": "Basic " + base64.b64encode(f"opencode:{pw}".encode()).decode()}

def req(method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    r = urllib.request.Request(BASE + path, data=data, headers=H, method=method)
    t0 = time.time()
    try:
        with urllib.request.urlopen(r, timeout=90) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}"), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:400], time.time() - t0

def clients():
    return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))

# create session on custom agent (retry after reload if not discovered yet)
t_all = time.time()
sid = None
for attempt in range(3):
    st, body, dt = req("POST", "/api/session", {"title": "fastagent-planner", "agent": "fastagent-planner"})
    print(f"create attempt {attempt}: {st} {dt*1000:.0f}ms {str(body)[:160]!r}")
    if st == 200 and isinstance(body, dict):
        sid = body["data"]["id"]; break
    subprocess.run(["opencode", "reload"], capture_output=True, timeout=30)
    time.sleep(1)
assert sid, "could not create planner session"
print("planner session:", sid)
json.dump({"session_id": sid}, open("/tmp/fastagent-planner-session.json", "w"))

cl = clients()
state = {"cursor": list(cursorpos()), "screen": [1920, 1200],
         "windows": [{"class": c["class"], "title": c["title"], "at": c["at"], "size": c["size"]} for c in cl]}
user = (
    "Goal: Focus the foot terminal whose title starts with 'OC'. Click the centre of that window. "
    "Screenshot that exact window to /tmp/fastagent-shot.png. Move the mouse to (960, 600). "
    "Finish with that foot terminal focused.\n"
    f"State: {json.dumps(state)}"
)
t0 = time.time()
post_ms = int(t0 * 1000)
st, body, dt = req("POST", f"/api/session/{sid}/prompt", {"text": user})
print(f"prompt posted: {st} in {dt*1000:.0f}ms")
reply = None; msg = None
while time.time() - t0 < 90:
    st, body, _ = req("GET", f"/api/session/{sid}/message")
    if st == 200 and isinstance(body, dict):
        for m in body.get("data", []):
            if isinstance(m, dict) and m.get("type") == "assistant" and (m.get("time") or {}).get("completed") \
               and (m.get("time") or {}).get("created", 0) >= post_ms - 2000:
                reply = "".join(p.get("text", "") for p in m.get("content", []) if isinstance(p, dict) and p.get("type") == "text")
                msg = m
                break
        if reply is not None:
            break
    time.sleep(0.15)
total = time.time() - t0
tm = (msg or {}).get("time") or {}
ft = tm.get("firstToken", tm.get("created", 0)) - tm.get("created", 0) if tm else None
print(f"planner reply in {total:.2f}s (firstToken +{ft}ms) model={msg.get('model') if msg else None}")
print(f"tokens={msg.get('tokens') if msg else None} cost={msg.get('cost') if msg else None}")
print("plan text:", (reply or "")[:700].replace("\n", " "))
m = re.search(r"\[.*\]", reply or "", re.S)
assert m, "no JSON plan in reply"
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
print(f"plan validated ({len(plan)} steps) total latency incl create {time.time()-t_all:.2f}s")
d = Daemon3()
try:
    d.run(plan, restore=True, label="planner-agent-v3")
    print("PLANNER DEMO3: PASS")
finally:
    d.close()
print("final clients:", [(c["class"], c["title"][:40]) for c in clients()])
