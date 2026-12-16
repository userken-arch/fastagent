#!/usr/bin/env python3
"""Daily-profile CDP verification (:9222): tabs restored, logged-in session present,
pause-all-media across tabs, trusted play with advancing currentTime, pause again."""
import json, sys, time
sys.path.insert(0, "/home/ken/Projects/fastagent")
from cdp_client import CdpClient

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:9222"
c = CdpClient(BASE)
try:
    print("ping:", c.ping())
    targets = c.targets(media=True)
    print(f"targets ({len(targets)}) restored:")
    for t in targets:
        medias = [(m["tag"], m["paused"], round(m["currentTime"] or 0, 2)) for m in (t.get("media") or [])]
        print(f"  {t['title'][:70]!r} | {t['url'][:90]} | media={medias} session={t.get('mediaSession')}")
    assert targets, "no targets on daily CDP endpoint"

    # --- pause everything, everywhere ---
    pa = c.pause_all_media()
    def all_media():
        out = []
        for t in c.targets(media=True):
            for m in (t.get("media") or []):
                out.append((t["title"][:40], m["tag"], m["paused"], m["currentTime"]))
        return out
    after_pause = all_media()
    print(f"after pause_all: media={after_pause}")
    unpaused = [m for m in after_pause if not m[2]]
    print(f"unpaused count after pause_all: {len(unpaused)}")

    # --- pick a video tab, activate, ensure loaded ---
    cand = next((t for t in targets if "youtube.com/watch" in t["url"]), None) \
        or next((t for t in targets if t.get("media")), None) \
        or targets[0]
    print(f"candidate tab: {cand['title'][:60]!r} {cand['url'][:80]}")
    print("activate:", c.activate(target_id=cand["id"]))
    try:
        w = c.wait_selector("video", timeout_ms=30000)
        print("video element ready:", w.get("tag"), w.get("rect"))
        has_video = True
    except Exception as e:
        print(f"no <video> after activate+30s: {str(e)[:160]}")
        has_video = False

    # --- logged-in evidence on YouTube (avatar button only renders when signed in) ---
    if "youtube.com" in cand["url"]:
        avatar = c.eval("JSON.stringify({avatarBtn: !!document.querySelector('#avatar-btn'), signInBtn: !!document.querySelector('a[href*=\"accounts.google.com\"]'), title: document.title})")
        print("youtube session eval:", avatar)

    if has_video:
        st0 = c.media_state()
        print("state before play:", json.dumps(st0)[:300])
        pr = c.media_play()
        st1 = c.media_state()
        medias1 = st1.get("media") or []
        print(f"media_play attempts={pr.get('attempts')} after={json.dumps(medias1)[:300]}")
        if medias1 and all(m["paused"] for m in medias1):
            # autoplay policy may require a trusted gesture: click the player, then play again
            print("still paused after JS play(); trusted click on <video> then retry")
            c.click_selector("video", timeout_ms=10000)
            time.sleep(0.8)
            pr = c.media_play()
            st1 = c.media_state()
            medias1 = st1.get("media") or []
            print(f"after gesture+play: {json.dumps(medias1)[:300]}")
        assert medias1 and not all(m["paused"] for m in medias1), "video did not start playing"
        t_a = medias1[0]["currentTime"] or 0
        time.sleep(2.5)
        st2 = c.media_state()
        t_b = (st2.get("media") or [{}])[0].get("currentTime") or 0
        print(f"currentTime advance: {t_a:.2f}s -> {t_b:.2f}s playing={not (st2.get('media') or [{}])[0].get('paused', True)}")
        assert t_b > t_a, "currentTime did not advance while playing"
        # pause everything again and verify
        c.pause_all_media()
        time.sleep(0.4)
        final = all_media()
        print(f"final pause_all media: {final}")
        assert all(m[2] for m in final), f"some media still unpaused: {final}"
        print("DAILY CDP MEDIA TEST: PASS")
    else:
        print("DAILY CDP MEDIA TEST: PARTIAL (endpoint+targets ok, no playable video tab loaded)")
finally:
    c.close()
