#!/usr/bin/env python3
"""Planner demo v4: minimal agent (fastagent-planner, DeepSeek Flash Free) via warm
OpenCode server API. Fixed reply matcher (new assistant id + completed + non-empty text).
Executes the semantic plan through Daemon3."""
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

t_all = time.time()
st, body, dt = req("POST", "/api/session", {"title": "fastagent-planner"})
sid = body["data"]["id"]
print(f"session {sid} created {dt*1000:.0f}ms agent={body['data'].get('agent')}")
st, body, dt = req("POST", f"/api/session/{sid}/model",
                   {"model": {"id": "deepseek-v4.1-flash-free", "providerID": "opencode"}})
print(f"model set deepseek-free: {st} {dt*1000:.0f}ms")
st, body, dt = req("POST", f"/api/session/{sid}/agent", {"agent": "fastagent-planner"})
print(f"agent set fastagent-planner: {st} {dt*1000:.0f}ms {str(body)[:150]!r}")

cl = clients()
state = {"cursor": list(cursorpos()), "screen": [1920, 1200],
         "windows": [{"class": c["class"], "title": c["title"], "at": c["at"], "size": c["size"]} for c in cl]}
# snapshot existing assistant ids so poller only matches the NEW reply
st, body, _ = req("GET", f"/api/session/{sid}/message")
before_ids = {m.get("id") for m in body.get("data", []) if isinstance(m, dict)}

user = (
    "Goal: Focus the foot terminal whose title starts with 'OC'. Click the centre of that window. "
    "Screenshot that exact window to /tmp/fastagent-shot.png. Move the mouse to (960, 600). "
    "Finish with that foot terminal focused.\n"
    f"State: {json.dumps(state)}"
)
t0 = time.time()
st, body, dt = req("POST", f"/api/session/{sid}/prompt", {"text": user})
print(f"prompt posted: {st} in {dt*1000:.0f}ms")
reply = None; msg = None; err_info = None
while time.time() - t0 < 90:
    st, body, _ = req("GET", f"/api/session/{sid}/message")
    if st == 200 and isinstance(body, dict):
        for m in body.get("data", []):
            if not isinstance(m, dict) or m.get("type") != "assistant" or m.get("id") in before_ids:
                continue
            if m.get("error"):
                err_info = m.get("error"); break
            if not (m.get("time") or {}).get("completed"):
                continue
            txt = "".join(p.get("text", "") for p in m.get("content", []) if isinstance(p, dict) and p.get("type") == "text")
            if txt.strip():
                reply = txt; msg = m; break
        if reply is not None or err_info:
            break
    time.sleep(0.15)
total = time.time() - t0
if err_info:
    print(f"PLANNER ERROR after {total:.2f}s: {err_info}")
    sys.exit(1)
tm = (msg or {}).get("time") or {}
ft = tm.get("firstToken", tm.get("created", 0)) - tm.get("created", 0) if tm else None
print(f"planner reply in {total:.2f}s (firstToken +{ft}ms) model={msg.get('model') if msg else None}")
print(f"tokens={msg.get('tokens') if msg else None} cost={msg.get('cost') if msg else None}")
print("plan text:", (reply or "")[:700].replace("\n", " "))
mm = re.search(r"\[.*\]", reply or "", re.S)
assert mm, "no JSON plan in reply"
plan = json.loads(mm.group(0))
ALLOWED = {"focus", "focus_contains", "click_window_centre", "move_window_centre", "shot_window",
           "move", "path", "click", "dblclick", "drag", "scroll", "shot", "assert_active",
           "sleep", "vk_type", "vk_key", "key", "type", "hold", "clipwrite", "clipassert"}
for s in plan:
    assert isinstance(s, dict) and s.get("do") in ALLOWED, f"bad step {s!r}"
    if s.get("do") in ("shot", "shot_window"):
        assert str(s.get("path", "")).startswith("/tmp/"), f"bad shot path {s!r}"
    if s.get("do") == "vk_type":
        assert s.get("expect_class"), f"vk_type missing expect_class {s!r}"
print(f"plan validated ({len(plan)} steps), planner latency incl create {time.time()-t_all:.2f}s")
json.dump({"session_id": sid, "model": "opencode/deepseek-v4.1-flash-free"},
          open("/tmp/fastagent-planner-session.json", "w"))
d = Daemon3()
try:
    d.run(plan, restore=True, label="planner-deepseek")
    print("PLANNER DEMO4: PASS")
finally:
    d.close()
print("final clients:", [(c["class"], c["title"][:40]) for c in clients()])
