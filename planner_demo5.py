#!/usr/bin/env python3
"""Planner demo v5: fallback-chain planner transport.
 A) warm OpenCode server API, fastagent-planner agent, model mine/gemini-3.5-flash-lite
 B) `opencode run --agent fastagent-planner` CLI (DeepSeek Flash Free per agent config)
Whichever replies first with a valid plan gets validated + executed by Daemon3."""
import base64, json, re, subprocess, sys, time, urllib.request, urllib.error
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
from fastctl import cursorpos
from fastctl3 import Daemon3

def clients():
    return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))

cl = clients()
state = {"cursor": list(cursorpos()), "screen": [1920, 1200],
         "windows": [{"class": c["class"], "title": c["title"], "at": c["at"], "size": c["size"]} for c in cl]}
GOAL = (
    "Goal: Focus the foot terminal whose title starts with 'OC'. Click the centre of that window. "
    "Screenshot that exact window to /tmp/fastagent-shot.png. Move the mouse to (960, 600). "
    "Finish with that foot terminal focused.\n"
    f"State: {json.dumps(state)}"
)

# ---------- transport A: warm API + mine/gemini ----------
def try_api():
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
    t_all = time.time()
    st, body, dt = req("POST", "/api/session", {"title": "fastagent-planner"})
    sid = body["data"]["id"]
    req("POST", f"/api/session/{sid}/agent", {"agent": "fastagent-planner"})
    st, body, dt = req("POST", f"/api/session/{sid}/model",
                       {"model": {"id": "gemini-3.5-flash-lite", "providerID": "mine"}})
    print(f"[api] session {sid} model-set mine/gemini: {st}")
    st, body, _ = req("GET", f"/api/session/{sid}/message")
    before = {m.get("id") for m in body.get("data", []) if isinstance(m, dict)}
    t0 = time.time()
    st, body, dt = req("POST", f"/api/session/{sid}/prompt", {"text": GOAL})
    print(f"[api] prompt posted {st} in {dt*1000:.0f}ms")
    while time.time() - t0 < 60:
        st, body, _ = req("GET", f"/api/session/{sid}/message")
        if st == 200 and isinstance(body, dict):
            for m in body.get("data", []):
                if not isinstance(m, dict) or m.get("type") != "assistant" or m.get("id") in before:
                    continue
                if m.get("error"):
                    raise RuntimeError(f"api assistant error: {str(m.get('error'))[:300]}")
                if not (m.get("time") or {}).get("completed"):
                    continue
                txt = "".join(p.get("text", "") for p in m.get("content", []) if isinstance(p, dict) and p.get("type") == "text")
                if txt.strip():
                    tm = m.get("time") or {}
                    ft = (tm.get("firstToken", tm.get("created", 0)) - tm.get("created", 0)) if tm else None
                    print(f"[api] reply in {time.time()-t0:.2f}s firstToken +{ft}ms tokens={m.get('tokens')} cost={m.get('cost')} model={m.get('model')}")
                    return txt, time.time() - t_all, sid
        time.sleep(0.15)
    raise RuntimeError("[api] timeout waiting for reply")

# ---------- transport B: opencode run CLI ----------
def try_cli():
    t0 = time.time()
    proc = subprocess.run(["opencode", "run", "--archived", "--agent", "fastagent-planner",
                           "--format", "json", GOAL],
                          capture_output=True, text=True, timeout=240, cwd="/home/ken/Projects/fastagent")
    dt = time.time() - t0
    texts = []
    for line in proc.stdout.splitlines():
        try: ev = json.loads(line)
        except Exception: continue
        part = ev.get("part") or {}
        if ev.get("type") == "text" and part.get("type") == "text":
            texts.append(part.get("text", ""))
    txt = "".join(texts)
    print(f"[cli] opencode run rc={proc.returncode} in {dt:.1f}s textlen={len(txt)}")
    if proc.returncode != 0 or not txt.strip():
        raise RuntimeError(f"[cli] failed rc={proc.returncode} stderr={proc.stderr[:300]}")
    return txt, dt, "cli-archived-session"

reply = None; transport = None; latency = None
for name, fn in [("api-mine-gemini", try_api), ("cli-deepseek-free", try_cli)]:
    try:
        reply, latency, detail = fn()
        transport = f"{name} ({detail})"
        break
    except Exception as e:
        print(f"transport {name} failed: {e}")
assert reply, "all planner transports failed"
print("plan text:", reply[:700].replace("\n", " "))
m = re.search(r"\[.*\]", reply, re.S)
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
print(f"plan validated via {transport} latency={latency:.2f}s steps={len(plan)}")
d = Daemon3()
try:
    d.run(plan, restore=True, label="planner-v5")
    print("PLANNER DEMO5: PASS")
finally:
    d.close()
print("final clients:", [(c["class"], c["title"][:40]) for c in clients()])
