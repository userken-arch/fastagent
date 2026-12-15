#!/usr/bin/env python3
"""Remote-node CDP test: static-server Chromium (user-space Playwright build)
driven from here through an SSH tunnel. Semantic chain only:
goto (429-recovering) -> wait #firstHeading -> click_text 'Wayland' -> wait heading -> screenshot."""
import json, sys, time
sys.path.insert(0, "/home/ken/Projects/tmp/fastd")
from cdp_client import CdpClient

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:19223"
c = CdpClient(BASE)
try:
    print("ping:", c.ping())
    assert c.ping()["browser"], "no browser version reported"

    def wait_heading(timeout_ms):
        try:
            return c.wait_selector("#firstHeading", timeout_ms=timeout_ms)
        except Exception:
            # transient upstream error page (e.g. Wikimedia 429): reload once, wait again
            print("  heading wait missed; reloading once")
            c.call("reload")
            return c.wait_selector("#firstHeading", timeout_ms=60000)

    t0 = time.time()
    r = c.goto("https://en.wikipedia.org/wiki/Hyprland")
    print(f"goto wiki ({time.time()-t0:.2f}s): url={r['url'][:80]} title={r.get('title')!r}")
    w = wait_heading(20000)
    print(f"heading ready: {w.get('text')!r}")
    assert w.get("text") == "Hyprland"

    t0 = time.time()
    cr = c.click_text("Wayland", selector="#mw-content-text a", timeout_ms=30000)
    print(f"click_text Wayland ({time.time()-t0:.2f}s): href={cr.get('href','')[:90]} centre=({cr.get('x'):.0f},{cr.get('y'):.0f})")
    assert "/wiki/Wayland" in cr.get("href", "")

    w2 = wait_heading(30000)
    print(f"after click heading: {w2.get('text')!r}")
    title = c.eval("document.title")
    print(f"document.title: {title!r}")
    assert (w2.get("text") or "").startswith("Wayland") and "Wayland" in (title or "")

    pa = c.pause_all_media()
    print(f"pause_all_media: targets={len(pa.get('targets', []))} (no-media remote tab expected)")
    shot = c.screenshot("/tmp/remote-wiki.png")
    print("screenshot:", shot)
    print("REMOTE STATIC CDP TEST: PASS")
finally:
    c.close()
