#!/usr/bin/env python3
"""AT-SPI spike test: native GTK semantics without pixels.
 A) pavucontrol (GTK3): click 'Output Devices' page-tab -> verify selected;
    focus first slider -> set_value(same) -> verify unchanged; click back to Playback.
 B) loupe (GTK4): do_action win.zoom-in-center -> screenshot-diff proves zoom;
    win.zoom-best-fit back; window.close action -> app gone from tree + Hyprland.
Cleans up both processes. Exit 1 if any section fails."""
import json, re, subprocess, sys, time
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
from atspi_client import AtspiClient
from fastctl import ev as hypr_ev

def hypr_clients():
    return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))

def grim_crop(pid, out):
    c = next((x for x in hypr_clients() if x.get("pid") == pid), None)
    if not c: raise AssertionError(f"no hyprland window for pid {pid}")
    x, y = c["at"]; w, h = c["size"]
    subprocess.run(["grim", "/tmp/atspi-full.png"], check=True)
    subprocess.run(["magick", "/tmp/atspi-full.png", "-crop", f"{w}x{h}+{x}+{y}", "+repage", out], check=True)
    return (x, y, w, h)

def diff_metric(a, b):
    r = subprocess.run(["compare", "-metric", "AE", a, b, "null:"], capture_output=True, text=True)
    m = re.search(r"[0-9]+(?:\.[0-9]*)?(?:e[+-]?[0-9]+)?", r.stderr or "")
    return float(m.group(0)) if m else -1

results = {}
c = AtspiClient()
print("apps before:", [a["name"] for a in c.apps()])

# ---------- A) pavucontrol ----------
pavu = subprocess.Popen(["pavucontrol"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
print(f"\n[A] pavucontrol pid={pavu.pid}")
try:
    app, name = c.find_app("pavucontrol", timeout_ms=20000)
    print(f"[A] appeared in AT-SPI as {name!r}")
    tr = c.tree("pavucontrol", interesting=True)
    print(f"[A] tree nodes_total={tr['nodes_total']} interesting={len(tr['nodes'])}")
    for n in tr["nodes"]:
        if n["role"] in ("page tab", "slider", "push button", "toggle button", "check box") or n["value"]:
            print(f"   {n['role']:<14} {n['name'][:44]!r} actions={n['actions']} value={n['value']} states={n['states']}")
    r = c.select("pavucontrol", role="page tab", name_contains="Output Devices", timeout_ms=15000)
    print(f"[A] select Output tab: {r['selected']} before_sel={'selected' in r['before']['states']} after_sel={'selected' in r['after']['states']}")
    assert r["selected"]["ok"] and "selected" in r["after"]["states"], "Output tab not selected after select"
    # slider: focus + set same value
    node, hits = c.find("pavucontrol", role="slider", timeout_ms=15000)
    print(f"[A] sliders found={len(hits)} first={node.to_dict()}")
    cur = node.value["current"]
    # Focus the toplevel first; AT-SPI grab_focus is best-effort (pavucontrol's
    # ATK adaptor rejects it for every widget — documented limitation, not required here).
    hypr_ev('for _,w in ipairs(hl.get_windows({class="org.pulseaudio.pavucontrol"})) do hl.dispatch(hl.dsp.focus({ window = w })) end')
    time.sleep(0.5)
    try:
        f = c.focus("pavucontrol", role="slider", index=0, timeout_ms=10000)
        print(f"[A] focus slider: {f}")
    except Exception as e:
        print(f"[A] focus slider via AT-SPI unsupported (known pavucontrol adaptor limit): {str(e)[:140]}")
    sv = c.set_value("pavucontrol", cur, role="slider", index=0, timeout_ms=10000)
    print(f"[A] set_value(same={cur}): ok={sv['set']['ok']} before={sv['before']['value']} after={sv['after']['value']}")
    assert sv["set"]["ok"] and abs(sv["after"]["value"]["current"] - cur) < 1e-9
    r2 = c.select("pavucontrol", role="page tab", name_contains="Playback", timeout_ms=10000)
    print(f"[A] select Playback back: {r2['selected']} after_sel={'selected' in r2['after']['states']}")
    assert r2["selected"]["ok"] and "selected" in r2["after"]["states"]
    results["pavucontrol"] = "PASS"
except Exception as e:
    print(f"[A] FAIL: {e}")
    results["pavucontrol"] = f"FAIL {e}"
finally:
    pavu.terminate()
    try: pavu.wait(timeout=5)
    except Exception: pavu.kill()
    time.sleep(0.8)
    gone = all("pavu" not in a["name"].lower() for a in c.apps())
    print(f"[A] pavucontrol terminated, gone from AT-SPI: {gone}")

# ---------- B) loupe ----------
loupe = subprocess.Popen(["loupe", "/tmp/fastagent-wiki.png"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
print(f"\n[B] loupe pid={loupe.pid}")
try:
    app, name = c.find_app("loupe", timeout_ms=20000)
    print(f"[B] appeared as {name!r}")
    rect = grim_crop(loupe.pid, "/tmp/atspi-loupe-before.png")
    print(f"[B] window rect {rect}; before shot saved")
    r = c.do_action("loupe", "win.zoom-in-center", timeout_ms=15000)
    print(f"[B] zoom-in-center: ok={r['ok']} node={r['node']}")
    assert r["ok"]
    time.sleep(0.6)
    grim_crop(loupe.pid, "/tmp/atspi-loupe-zoomed.png")
    d1 = diff_metric("/tmp/atspi-loupe-before.png", "/tmp/atspi-loupe-zoomed.png")
    print(f"[B] screenshot diff before->zoomed AE={d1}")
    assert d1 > 1000, "zoom did not visibly change the window"
    r2 = c.do_action("loupe", "win.zoom-best-fit", timeout_ms=10000)
    print(f"[B] zoom-best-fit: ok={r2['ok']}")
    time.sleep(0.6)
    grim_crop(loupe.pid, "/tmp/atspi-loupe-restored.png")
    d2 = diff_metric("/tmp/atspi-loupe-before.png", "/tmp/atspi-loupe-restored.png")
    print(f"[B] screenshot diff before->restored AE={d2} (zoomed was {d1})")
    r3 = c.do_action("loupe", "window.close", timeout_ms=10000)
    print(f"[B] window.close action: ok={r3['ok']} node={r3['node']}")
    time.sleep(1.0)
    gone = all("loupe" not in a["name"].lower() for a in c.apps())
    hw = [x for x in hypr_clients() if x.get("pid") == loupe.pid]
    print(f"[B] loupe gone from AT-SPI: {gone}, hyprland window gone: {not hw}")
    assert gone and not hw
    results["loupe"] = "PASS"
except Exception as e:
    print(f"[B] FAIL: {e}")
    results["loupe"] = f"FAIL {e}"
finally:
    if loupe.poll() is None:
        loupe.terminate()
        try: loupe.wait(timeout=5)
        except Exception: loupe.kill()

print("\nRESULTS:", results)
sys.exit(0 if all(v == "PASS" for v in results.values()) else 1)
