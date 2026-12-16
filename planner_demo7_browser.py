#!/usr/bin/env python3
"""Planner demo v7: Groq emits CDP/browser steps; Daemon3 executes against isolated
Chromium (:9223). Task: pause ALL media, search YouTube, click official video,
play it, verify, screenshot. No pixels, no desktop input."""
import json, re, subprocess, sys, time, urllib.request, urllib.error
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
from cdp_client import CdpClient
from fastctl3 import Daemon3

cdp0 = CdpClient()
targets = cdp0.targets(media=True)
print("initial CDP targets:", [(t["title"][:50], [(m["tag"], m["paused"]) for m in (t["media"] or [])]) for t in targets])
cdp0.close()

gkey = open("/home/ken/Projects/homelab/groq_api_key.txt").read().strip().split()[0]
agent_md = open("/home/ken/.config/opencode/agents/fastagent-planner.md").read()
system = agent_md.split("---", 2)[2].strip()
state = {"browser": "Chromium 159 headless isolated profile, CDP :9223",
         "targets": [{"title": t["title"], "url": t["url"][:160],
                      "media": [{"tag": m["tag"], "paused": m["paused"], "muted": m["muted"]} for m in (t["media"] or [])]}
                     for t in targets]}
user = (
    "Goal: First pause ALL media in ALL browser tabs. Then go to YouTube search results for 'burnaboy low' "
    "(https://www.youtube.com/results?search_query=burnaboy+low), wait for result links (selector a#video-title), "
    "click the official music video titled 'Burna Boy - On The Low [Official Music Video]' (exclude Lyrics and Mix). "
    "Wait for the video element, play the media, verify it is playing (paused=false) on the current tab, "
    "and screenshot the current tab to /tmp/cdp-planner-shot.png.\n"
    f"State: {json.dumps(state)}"
)
payload = {"model": "qwen/qwen3.8-27b", "temperature": 0, "max_tokens": 800,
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
print(f"groq planner reply in {dt:.2f}s usage={resp.get('usage')}")
print("plan:", text[:1000].replace("\n", " "))
m = re.search(r"\[.*\]", text, re.S)
assert m, "no JSON plan"
plan = json.loads(m.group(0))
ALLOWED = {"focus", "focus_contains", "click_window_centre", "move_window_centre", "shot_window",
           "move", "path", "click", "dblclick", "drag", "scroll", "shot", "assert_active",
           "sleep", "vk_type", "vk_key", "key", "type", "hold", "clipwrite", "clipassert",
           "browser_goto", "browser_new_tab", "browser_activate", "browser_close_tab",
           "browser_wait_selector", "browser_wait_text", "browser_click_selector", "browser_click_text",
           "browser_links", "browser_text", "browser_eval", "browser_media_state", "browser_media_pause",
           "browser_pause_all_media", "browser_media_play", "browser_assert_media",
           "browser_screenshot", "browser_reload", "browser_targets", "browser_call"}
for s in plan:
    assert isinstance(s, dict) and s.get("do") in ALLOWED, f"bad step {s!r}"
    if s.get("do") in ("shot", "shot_window", "browser_screenshot"):
        assert str(s.get("path", "")).startswith("/tmp/"), f"bad shot path {s!r}"
    if s.get("do") == "vk_type":
        assert s.get("expect_class"), f"vk_type missing expect_class {s!r}"
print(f"plan validated ({len(plan)} steps) - executing on CDP browser...")
d = Daemon3()
try:
    d.run(plan, restore=False, label="planner-cdp")
    print("PLANNER DEMO7 (CDP): PASS")
finally:
    d.close()
