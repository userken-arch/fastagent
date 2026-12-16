#!/usr/bin/env python3
"""Planner demo v2: warm OpenCode server API (persistent session, Ember low variant)
+ semantic window steps executed by Daemon3. Measures planner latency end-to-end."""
import base64, json, sys, time, urllib.request, urllib.error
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
        return e.code, e.read().decode()[:300], time.time() - t0

def clients():
    return Daemon3clients()

def Daemon3clients():
    import subprocess
    return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))

cl = clients()
state = {"cursor": list(cursorpos()), "screen": [1920, 1200],
         "windows": [{"class": c["class"], "title": c["title"], "at": c["at"], "size": c["size"]} for c in cl]}

t_all = time.time()
st, body, dt = req("POST", "/api/session", {"title": "fastagent-planner",
    "model": {"id": "muse-ember-1.1-free", "providerID": "opencode", "variant": "low"}})
sid = body["data"]["id"]
print(f"session created {sid} in {dt*1000:.0f}ms")

prompt_text = (
    "You are a planner for a local GUI daemon. Reply with ONLY a JSON array of steps, no prose, no fences, no tool calls.\n"
    "Steps: "
    '{"do":"focus_contains","text":"<title substring>"} '
    '{"do":"click_window_centre","class":"<class>","title_contains":"<substr>"} '
    '{"do":"shot_window","class":"<class>","title_contains":"<substr>","path":"/tmp/<name>.png"} '
    '{"do":"focus","class":"<class>","title":"<exact title>"} '
    '{"do":"move","x":<int>,"y":<int>} '
    '{"do":"click","x":<int>,"y":<int>} '
    '{"do":"assert_active","class":"<class>"} '
    '{"do":"sleep","s":<seconds>} '
    '{"do":"vk_type","text":"<text>","expect_class":"<class>"} '
    '{"do":"clipwrite","text":"<text>"} {"do":"clipassert","contains":"<text>"} '
    '{"do":"drag","x1":<int>,"y1":<int>,"x2":<int>,"y2":<int>} {"do":"scroll","x":<int>,"y":<int>,"delta":<int>} '
    '{"do":"key","mods":"CTRL","key":"<name>"} '
    "Prefer semantic window steps (focus_contains/click_window_centre/shot_window); the daemon resolves geometry. "
    "Keep the plan under 10 steps.\n\n"
    "Goal: Focus the foot terminal whose title starts with 'OC'. Click the centre of that window. "
    "Screenshot that exact window to /tmp/fastagent-shot.png. Move the mouse to (960, 600). "
    "Finish with that foot terminal focused.\n\n"
    f"State: {json.dumps(state)}"
)
t0 = time.time()
st, body, dt = req("POST", f"/api/session/{sid}/prompt", {"text": prompt_text})
print(f"prompt posted: {st} in {dt*1000:.0f}ms")
reply = None; msg = None; first_token_ms = None
deadline = time.time() + 90
while time.time() < deadline:
    st, body, _ = req("GET", f"/api/session/{sid}/message")
    if st == 200 and isinstance(body, dict):
        for m in body.get("data", []):
            if isinstance(m, dict) and m.get("type") == "assistant" and (m.get("time") or {}).get("completed"):
                reply = "".join(p.get("text", "") for p in m.get("content", []) if isinstance(p, dict) and p.get("type") == "text")
                msg = m
                break
        if reply is not None:
            break
    time.sleep(0.2)
total = time.time() - t0
if msg:
    tm = msg.get("time") or {}
    if tm.get("firstToken") and tm.get("created"):
        first_token_ms = tm["firstToken"] - tm["created"]
print(f"planner reply in {total:.2f}s (firstToken +{first_token_ms}ms) tokens={msg.get('tokens') if msg else None} cost={msg.get('cost') if msg else None}")
print("plan text:", (reply or "")[:700].replace("\n", " "))
import re
m = re.search(r"\[.*\]", reply or "", re.S)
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
print(f"plan validated ({len(plan)} steps), total planner latency {time.time()-t_all:.2f}s incl session create")
d = Daemon3()
try:
    d.run(plan, restore=True, label="planner-api-semantic")
    print("PLANNER DEMO2: PASS")
finally:
    d.close()
print("session kept for reuse:", sid)
