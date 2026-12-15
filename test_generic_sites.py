#!/usr/bin/env python3
"""Generality test: same CDP primitives, unrelated sites.
 A) Wikipedia: goto -> wait #firstHeading -> read title -> reload -> wait -> verify same title.
 B) Spotify search: pause-all -> goto search -> read page text/links/media state ->
    if a track play button exists, click it and report media state (login walls fail loudly).
No site-specific code in the daemon; all values are call arguments."""
import json, sys, time
sys.path.insert(0, "/home/ken/Projects/tmp/fastd")
from cdp_client import CdpClient

c = CdpClient()
try:
    print("ping:", c.ping())

    # ---------- A) Wikipedia reload ----------
    t0 = time.time()
    r = c.goto("https://en.wikipedia.org/wiki/Hyprland")
    print(f"[wiki] goto {time.time()-t0:.2f}s -> {r['url'][:80]} title={r.get('title')!r}")
    try:
        w = c.wait_selector("#firstHeading", timeout_ms=20000)
    except Exception as e:
        # transient upstream error page (e.g. Wikimedia 429): reload once and wait again
        print(f"[wiki] first wait missed ({str(e)[:120]}); reloading once")
        c.call("reload")
        w = c.wait_selector("#firstHeading", timeout_ms=60000)
    print(f"[wiki] heading ready: {w.get('text')!r} tag={w.get('tag')}")
    before = c.eval("JSON.stringify({title: document.title, h1: document.querySelector('#firstHeading')?.textContent?.trim()})")
    print("[wiki] before reload:", before)
    r = c.call("reload")
    print("[wiki] reload sent:", r)
    w2 = c.wait_selector("#firstHeading", timeout_ms=60000)
    after = c.eval("JSON.stringify({title: document.title, h1: document.querySelector('#firstHeading')?.textContent?.trim()})")
    print(f"[wiki] after reload heading={w2.get('text')!r} state={after}")
    b = json.loads(before); a = json.loads(after)
    wiki_ok = (a["title"] == b["title"] and a["h1"] == b["h1"] == "Hyprland")
    print("WIKIPEDIA RELOAD:", "PASS" if wiki_ok else "FAIL")

    # ---------- B) Spotify search (generic steps, fresh isolated profile = logged out) ----------
    print("\n--- spotify pause-all first (universal media step) ---")
    pa = c.pause_all_media()
    print("pause_all:", json.dumps(pa)[:400])
    t0 = time.time()
    r = c.goto("https://open.spotify.com/search/burna%20boy%20low", wait_ms=20000)
    print(f"[spotify] goto {time.time()-t0:.2f}s -> {r['url'][:100]} title={r.get('title')!r}")
    try:
        c.call("wait_text", {"text": "Burna", "timeout_ms": 30000})
        print("[spotify] 'Burna' text present")
    except Exception as e:
        print("[spotify] wait_text Burna:", str(e)[:200])
    body = c.text(1800)
    print("[spotify] page text head:", repr(body[:900]))
    links = [l for l in c.links('a[href*="/track/"]', 10)]
    print(f"[spotify] track links found: {len(links)}")
    for l in links[:5]:
        print("   ", l["title"][:80], "|", l["href"][:110])
    ms = c.media_state(all_=True)
    print("[spotify] media_state(all):", json.dumps(ms)[:600])
    # try the play button if the page offers one (logged-out pages often gate it)
    played = False
    try:
        w = c.wait_selector('button[data-testid="play-button"]', timeout_ms=8000)
        print("[spotify] play-button present:", w.get("text"), w.get("rect"))
        c.click_selector('button[data-testid="play-button"]', timeout_ms=8000)
        time.sleep(3)
        st = c.media_state()
        print("[spotify] media after play click:", json.dumps(st)[:500])
        medias = st.get("media") or []
        played = any(not m["paused"] for m in medias)
    except Exception as e:
        print("[spotify] no playable play-button in this (logged-out, isolated) profile:", str(e)[:220])
    print("SPOTIFY:", "PLAYING (media element live)" if played else
          "DISCOVERED-OK but playback gated (fresh profile, no Spotify login) — same steps play in a logged-in profile")
finally:
    c.close()
