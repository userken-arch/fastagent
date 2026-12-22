#!/usr/bin/env python3
"""fastagent — one CLI for the frontier harness.

  fastagent.py ping
  fastagent.py run "<goal>" [--transport auto|groq|api|cli] [--dry-run] [--no-restore]
  fastagent.py exec plan.json|- [--dry-run] [--no-restore]   run a hand-written plan, no planner

Planner transports (auto order):
  groq : direct Groq chat API (key from env GROQ_API_KEY or homelab groq_api_key.txt)
  api  : warm OpenCode server API, fastagent-planner agent, FASTAGENT_API_MODEL
         (default opencode/muse-ember-1.1-free)
  cli  : `opencode run --agent fastagent-planner` (agent's configured free model)

Plans are validated against an allowlist (shot paths under /tmp, vk_type needs
expect_class) before Daemon3 executes them locally with asserts + snapshot/restore.
Browser-only plans never touch desktop cursor/focus.
"""
import argparse, base64, hashlib, json, os, re, subprocess, sys, time, urllib.request, urllib.error
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
from fastctl import cursorpos
from fastctl3 import Daemon3
from cdp_client import CdpClient

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
AGENT_MD = os.path.expanduser("~/.config/opencode/agents/fastagent-planner.md")

ALLOWED = {"focus", "focus_contains", "click_window_centre", "move_window_centre", "shot_window",
           "move", "path", "click", "dblclick", "drag", "scroll", "shot", "assert_active",
           "sleep", "vk_type", "vk_key", "key", "type", "hold", "clipwrite", "clipassert",
           "browser_goto", "browser_new_tab", "browser_activate", "browser_close_tab",
           "browser_wait_selector", "browser_wait_text", "browser_click_selector", "browser_click_text", "browser_fullscreen",
           "browser_links", "browser_text", "browser_eval", "browser_media_state", "browser_media_pause",
           "browser_pause_all_media", "browser_media_play", "browser_assert_media",
           "browser_screenshot", "browser_reload", "browser_targets", "browser_call",
           "atspi_list", "atspi_tree", "atspi_click", "atspi_action", "atspi_select",
           "atspi_focus", "atspi_set_value", "atspi_text"}

def agent_system() -> str:
    md = open(AGENT_MD).read()
    return md.split("---", 2)[2].strip()

def groq_key():
    k = os.environ.get("GROQ_API_KEY", "").strip()
    if k: return k
    for p in [os.path.expanduser("~/Projects/homelab/groq_api_key.txt"),
              os.path.expanduser("~/Projects/homelab/openrouter_api_key.txt")]:
        if os.path.exists(p):
            v = open(p).read().strip().split()
            if v: return v[0]
    return ""

def groq_model():
    if os.environ.get("GROQ_MODEL"): return os.environ["GROQ_MODEL"]
    p = os.path.expanduser("~/Projects/homelab/.env.secrets.backup")
    if os.path.exists(p):
        for line in open(p):
            if line.startswith("GROQ_MODEL="):
                return line.strip().split("=", 1)[1]
    return "qwen/qwen3.8-27b"

def fp(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()[:8] if v else "-"

# ---------------- planner transports ----------------
def plan_groq(user: str):
    key = groq_key()
    if not key: raise RuntimeError("no Groq key (env GROQ_API_KEY or ~/Projects/homelab/groq_api_key.txt)")
    payload = {"model": groq_model(), "temperature": 0, "max_tokens": 900,
               "messages": [{"role": "system", "content": agent_system()}, {"role": "user", "content": user}]}
    req = urllib.request.Request("https://api.groq.com/openai/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": UA}, method="POST")
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=90) as r:
        resp = json.loads(r.read().decode())
    return resp["choices"][0]["message"]["content"], {"transport": "groq", "model": groq_model(),
                                                      "latency_s": round(time.time() - t0, 2), "usage": resp.get("usage")}

def plan_api(user: str):
    pw = json.load(open(os.path.expanduser("~/.local/state/opencode/service.json")))["password"]
    base = os.environ.get("OPENCODE_SERVER", "http://127.0.0.1:49374")
    H = {"Content-Type": "application/json",
         "Authorization": "Basic " + base64.b64encode(f"opencode:{pw}".encode()).decode()}
    def req(method, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        r = urllib.request.Request(base + path, data=data, headers=H, method=method)
        t0 = time.time()
        with urllib.request.urlopen(r, timeout=90) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}"), time.time() - t0
    spec = os.environ.get("FASTAGENT_API_MODEL", "opencode/muse-ember-1.1-free")
    provider, mid = spec.split("/", 1)
    t_all = time.time()
    st, body, _ = req("POST", "/api/session", {"title": "fastagent-planner"})
    sid = body["data"]["id"]
    req("POST", f"/api/session/{sid}/agent", {"agent": "fastagent-planner"})
    req("POST", f"/api/session/{sid}/model", {"model": {"id": mid, "providerID": provider}})
    st, body, _ = req("GET", f"/api/session/{sid}/message")
    before = {m.get("id") for m in body.get("data", []) if isinstance(m, dict)}
    req("POST", f"/api/session/{sid}/prompt", {"text": user})
    while time.time() - t_all < 120:
        st, body, _ = req("GET", f"/api/session/{sid}/message")
        if st == 200 and isinstance(body, dict):
            for m in body.get("data", []):
                if not isinstance(m, dict) or m.get("type") != "assistant" or m.get("id") in before:
                    continue
                if m.get("error"):
                    raise RuntimeError(f"api assistant error: {str(m.get('error'))[:250]}")
                if not (m.get("time") or {}).get("completed"):
                    continue
                txt = "".join(p.get("text", "") for p in m.get("content", []) if isinstance(p, dict) and p.get("type") == "text")
                if txt.strip():
                    return txt, {"transport": "api", "model": spec, "latency_s": round(time.time() - t_all, 2),
                                 "usage": m.get("tokens"), "session": sid}
        time.sleep(0.15)
    raise RuntimeError("api planner timeout")

def plan_cli(user: str):
    t0 = time.time()
    proc = subprocess.run(["opencode", "run", "--archived", "--agent", "fastagent-planner",
                           "--format", "json", user],
                          capture_output=True, text=True, timeout=240, cwd="/home/ken/Projects/fastagent")
    texts = []
    for line in proc.stdout.splitlines():
        try: ev = json.loads(line)
        except Exception: continue
        part = ev.get("part") or {}
        if ev.get("type") == "text" and part.get("type") == "text":
            texts.append(part.get("text", ""))
    txt = "".join(texts)
    if proc.returncode != 0 or not txt.strip():
        raise RuntimeError(f"cli planner failed rc={proc.returncode} stderr={proc.stderr[:250]!r}")
    return txt, {"transport": "cli", "model": "agent-configured", "latency_s": round(time.time() - t0, 2)}

TRANSPORTS = {"groq": plan_groq, "api": plan_api, "cli": plan_cli}

def validate_one(s):
    if not isinstance(s, dict) or s.get("do") not in ALLOWED:
        raise ValueError(f"disallowed step {s!r}")
    if s.get("do") in ("shot", "shot_window", "browser_screenshot"):
        if not str(s.get("path", "")).startswith("/tmp/"):
            raise ValueError(f"shot path must be under /tmp: {s!r}")
    if s.get("do") == "vk_type" and not s.get("expect_class"):
        raise ValueError(f"vk_type missing expect_class: {s!r}")
    return s

def validate_plan(text: str):
    m = re.search(r"\[.*\]", text, re.S)
    if not m: raise ValueError("no JSON array in planner reply")
    plan = json.loads(m.group(0))
    if not isinstance(plan, list) or not plan:
        raise ValueError("plan is not a non-empty array")
    for s in plan:
        validate_one(s)
    return plan

# ---------------- streaming (NDJSON over Groq SSE) ----------------
class _EarlyStreamFail(RuntimeError):
    """Stream failed before any step was yielded: safe to fall back to batch."""
class _StreamFail(RuntimeError):
    """Stream failed after steps executed: run aborts (executor restores snapshot)."""

def extract_json_steps(buffer: str):
    """Pull every complete JSON object with a 'do' key out of buffer.
    Returns (steps, remainder) where remainder starts at the first incomplete '{'.
    Tolerates NDJSON lines, pretty-printed objects, and array-wrapped objects."""
    steps = []
    dec = json.JSONDecoder()
    i = 0; n = len(buffer); keep = n
    while i < n:
        if buffer[i] != "{":
            i += 1; continue
        try:
            obj, end = dec.raw_decode(buffer[i:])
        except Exception:
            keep = i
            break
        if isinstance(obj, dict) and "do" in obj:
            steps.append(obj)
        i += end; keep = i
    else:
        keep = n
    return steps, (buffer[keep:] if keep < n else "")

def groq_step_stream(user: str, meta: dict):
    """Yield validated plan steps as Groq SSE tokens arrive (NDJSON prompt variant)."""
    key = groq_key()
    if not key:
        raise _EarlyStreamFail("no Groq key for streaming")
    system = agent_system() + (
        "\n\nSTREAMING MODE: Emit one complete JSON step object per line (NDJSON). "
        "No array brackets, no commas between lines, no prose. Each line is one step object."
    )
    payload = {"model": groq_model(), "temperature": 0, "max_tokens": 900, "stream": True,
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request("https://api.groq.com/openai/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": UA}, method="POST")
    t_req = time.perf_counter()
    try:
        resp = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        raise _EarlyStreamFail(f"groq stream HTTP {e.code}: {e.read().decode()[:250]!r}")
    except Exception as e:
        raise _EarlyStreamFail(f"groq stream open failed: {e}")
    buffer = ""; yielded = 0; first_token_at = None; usage = None
    def _checked(step):
        try:
            return validate_one(step)
        except Exception as e:
            if yielded == 0:
                raise _EarlyStreamFail(f"first streamed step invalid: {e} step={step!r}")
            raise _StreamFail(f"streamed step invalid: {e} step={step!r}")
    with resp:
        for raw in resp:
            line = raw.decode(errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except Exception:
                continue
            if chunk.get("usage"):
                usage = chunk["usage"]
            choices = chunk.get("choices") or []
            if not choices:
                continue
            piece = (choices[0].get("delta") or {}).get("content") or ""
            if not piece:
                continue
            if first_token_at is None:
                first_token_at = time.perf_counter()
            buffer += piece
            steps, buffer = extract_json_steps(buffer)
            for s in steps:
                s = _checked(s)
                yielded += 1
                if yielded == 1:
                    meta.update({"t_req": t_req, "first_token_at": first_token_at, "first_step_at": time.perf_counter()})
                yield s
    steps, buffer = extract_json_steps(buffer)
    for s in steps:
        s = _checked(s)
        yielded += 1
        if yielded == 1:
            meta.update({"t_req": t_req, "first_token_at": first_token_at, "first_step_at": time.perf_counter()})
        yield s
    meta.update({"model": groq_model(), "usage": usage, "steps_yielded": yielded,
                 "stream_s": time.perf_counter() - t_req})
    if yielded == 0:
        raise _EarlyStreamFail("groq stream ended with no complete steps")

# ---------------- state ----------------
def gather_state():
    clients = json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))
    state = {"cursor": list(cursorpos()), "screen": [1920, 1200],
             "windows": [{"class": c["class"], "title": c["title"], "at": c["at"], "size": c["size"]} for c in clients],
             "browser_targets": []}
    try:
        cdp = CdpClient()
        try:
            state["browser_targets"] = [{"title": t["title"], "url": t["url"][:200],
                                         "media": [{"tag": m["tag"], "paused": m["paused"], "muted": m["muted"]} for m in (t.get("media") or [])],
                                         "mediaSession": t.get("mediaSession")} for t in cdp.targets(media=True)]
        finally:
            cdp.close()
    except Exception as e:
        state["browser_targets"] = []
        state["browser_error"] = str(e)[:200]
    try:
        from atspi_client import AtspiClient
        state["atspi_apps"] = [a["name"] for a in AtspiClient().apps()]
    except Exception as e:
        state["atspi_apps"] = []
        state["atspi_error"] = str(e)[:200]
    return state

# ---------------- commands ----------------
def cmd_ping():
    d = Daemon3()
    try:
        print("fastd: ok (pointer server + virtual keyboard/clipboard/shots)")
        try:
            cdp = CdpClient(); info = cdp.ping(); tg = cdp.targets(media=True); cdp.close()
            print(f"cdp: {info} targets={[(t['title'][:40], len(t.get('media') or [])) for t in tg]}")
        except Exception as e:
            print(f"cdp: UNAVAILABLE ({str(e)[:200]}) — start with launch_browser.sh 9223 headed|headless")
        print(f"hyprland: {len(d.clients())} windows, cursor={cursorpos()}")
        try:
            from atspi_client import AtspiClient
            print(f"at-spi: apps={[a['name'] for a in AtspiClient().apps()]}")
        except Exception as e:
            print(f"at-spi: UNAVAILABLE ({str(e)[:160]})")
    finally:
        d.close()
    gk = groq_key()
    print(f"groq key: {'present len='+str(len(gk))+' sha8='+fp(gk) if gk else 'MISSING'} model={groq_model()}")
    print(f"planner agent: {AGENT_MD} exists={os.path.exists(AGENT_MD)}")
    print(f"opencode service file: exists={os.path.exists(os.path.expanduser('~/.local/state/opencode/service.json'))}")

def cmd_run(goal: str, transport: str, dry_run: bool, no_restore: bool, stream: bool = False):
    state = gather_state()
    user = f"Goal: {goal}\nState: {json.dumps(state)}"
    if stream:
        if transport not in ("auto", "groq"):
            print(f"--stream uses the Groq SSE transport (transport={transport!r} ignored)")
        meta = {}
        if dry_run:
            t0 = time.perf_counter(); n = 0; first = None
            try:
                for s in groq_step_stream(user, meta):
                    if first is None: first = time.perf_counter() - t0
                    n += 1
                    print(f"  step {n}: {json.dumps(s)[:220]}", flush=True)
                print(f"DRY RUN (stream): {n} steps, first-step in {first if first is None else round(first,3)}s (not executed)")
                return 0
            except _EarlyStreamFail as e:
                print(f"stream early-fail before any step: {e}; falling back to batch dry-run")
        else:
            d = Daemon3()
            try:
                summary = d.run_stream(groq_step_stream(user, meta), restore=not no_restore, label="fastagent-stream")
                _pfs = (meta["first_step_at"] - meta["t_req"]) if ("first_step_at" in meta and "t_req" in meta) else None
                print(f"STREAM BENCH ttfa_s={None if summary.get('ttfa_s') is None else round(summary['ttfa_s'], 3)} "
                      f"planner_first_step_s={None if _pfs is None else round(_pfs, 3)} total_s={round(summary.get('total_s') or 0, 2)} "
                      f"steps={summary.get('steps')} model={meta.get('model')}")
                print("RUN PASS (streaming)")
                return 0
            except _EarlyStreamFail as e:
                print(f"stream early-fail (no steps executed): {e}; falling back to batch transports")
            except Exception as e:
                print(f"STREAM RUN FAILED: {e}")
                return 1
            finally:
                d.close()
    order = ["groq", "api", "cli"] if transport == "auto" else [transport]
    plan = None; meta = None; last_err = None
    for name in order:
        try:
            text, meta = TRANSPORTS[name](user)
            print(f"planner[{name}] {meta.get('latency_s')}s meta={ {k: v for k, v in meta.items() if k != 'usage'} } usage={str(meta.get('usage'))[:200]}")
            print("plan:", text[:900].replace("\n", " "))
            plan = validate_plan(text)
            break
        except Exception as e:
            last_err = e
            print(f"planner[{name}] FAILED: {str(e)[:300]}")
    if plan is None:
        print(f"RUN FAILED: all planner transports failed; last={last_err}")
        return 1
    print(f"plan validated ({len(plan)} steps)")
    if dry_run:
        print("DRY RUN: not executing")
        return 0
    d = Daemon3()
    try:
        d.run(plan, restore=not no_restore, label="fastagent-run")
        print("RUN PASS")
        return 0
    finally:
        d.close()

def cmd_exec(path: str, dry_run: bool, no_restore: bool):
    """Run a plan written by hand (or by another agent): same allowlist, no planner call.
    Use it when the exact steps matter, such as filling a form on a logged-in site."""
    text = sys.stdin.read() if path == "-" else open(path).read()
    plan = validate_plan(text)
    print(f"plan validated ({len(plan)} steps)")
    if dry_run:
        for i, s in enumerate(plan): print(f"  step {i}: {json.dumps(s)[:220]}")
        print("DRY RUN: not executing")
        return 0
    d = Daemon3()
    try:
        d.run(plan, restore=not no_restore, label="fastagent-exec")
        print("RUN PASS")
        return 0
    except Exception as e:
        print(f"RUN FAILED: {e}")
        return 1
    finally:
        d.close()

def main():
    ap = argparse.ArgumentParser(prog="fastagent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ping")
    r = sub.add_parser("run")
    r.add_argument("goal", nargs="+")
    r.add_argument("--transport", default="auto", choices=["auto", "groq", "api", "cli"])
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--no-restore", action="store_true")
    r.add_argument("--stream", action="store_true", help="NDJSON streaming execution via Groq SSE (time-to-first-action)")
    x = sub.add_parser("exec", help="run a hand-written JSON plan (file path, or - for stdin)")
    x.add_argument("plan")
    x.add_argument("--dry-run", action="store_true")
    x.add_argument("--no-restore", action="store_true")
    a = ap.parse_args()
    if a.cmd == "ping":
        cmd_ping(); return 0
    if a.cmd == "exec":
        return cmd_exec(a.plan, a.dry_run, a.no_restore)
    return cmd_run(" ".join(a.goal), a.transport, a.dry_run, a.no_restore, stream=a.stream)

if __name__ == "__main__":
    raise SystemExit(main())
