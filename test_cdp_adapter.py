#!/usr/bin/env python3
"""CDP adapter test (isolated Chromium :9223): DOM search -> trusted click -> play ->
second tab playing -> pause ALL media -> assert -> close extra tab. No Hyprland actions."""
import sys, time, traceback
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
from fastctl3 import Daemon3

d = Daemon3()
t0 = time.time()
plan = [
    {"do": "browser_goto", "url": "https://www.youtube.com/results?search_query=burnaboy+low"},
    {"do": "browser_wait_selector", "selector": "a#video-title", "timeout_ms": 90000},
    {"do": "browser_links", "selector": "a#video-title", "limit": 6},
    {"do": "browser_click_text", "text": "On The Low [Official Music Video]",
     "selector": "a#video-title", "exclude": "Lyrics|Mix", "timeout_ms": 30000},
    {"do": "browser_wait_selector", "selector": "video", "timeout_ms": 30000},
    {"do": "browser_media_play"},
    {"do": "browser_assert_media", "paused": False},
    {"do": "browser_new_tab", "url": "https://www.youtube.com/watch?v=Ecl8Aod0Tl0"},
    {"do": "browser_wait_selector", "selector": "video", "timeout_ms": 60000},
    {"do": "browser_eval", "expression": "(async()=>{const v=document.querySelector('video'); if(!v) return 'no-video'; v.muted=true; await v.play().catch(()=>{}); return JSON.stringify({paused:v.paused,muted:v.muted,t:v.currentTime});})()"},
    {"do": "browser_pause_all_media"},
    {"do": "browser_assert_media", "paused": True, "all": True},
    {"do": "browser_targets"},
    {"do": "browser_screenshot", "path": "/tmp/cdp-adapter-test.png"},
    {"do": "browser_close_tab"},
]
try:
    d.run(plan, restore=False, label="cdp-adapter-test")
    print(f"CDP ADAPTER TEST: PASS in {time.time()-t0:.2f}s (desktop untouched, restore=False)")
finally:
    d.close()
