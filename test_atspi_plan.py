#!/usr/bin/env python3
"""AT-SPI integration: Daemon3 plan executor runs atspi_* steps on pavucontrol,
with desktop snapshot/restore. Slider value is read live first (setup) and
embedded in the plan (plans are static; two-phase replanning is future work)."""
import json, subprocess, sys, time
sys.path.insert(0, "/home/ken/Projects/fastagent")
sys.path.insert(0, "/home/ken/Projects/fastagent")
from atspi_client import AtspiClient
from fastctl import focus as hypr_focus, active as hypr_active, cursorpos
from fastctl3 import Daemon3

def clients():
    return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))

p = subprocess.Popen(["pavucontrol"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
print("pavucontrol pid:", p.pid)
d = Daemon3()
try:
    c = AtspiClient()
    c.find_app("pavucontrol", timeout_ms=20000)
    # switch to Output Devices at setup level is NOT done; read a slider value from Playback tab if present,
    # else select Output first via direct client just for the read.
    try:
        node, _ = c.find("pavucontrol", role="slider", timeout_ms=8000)
        cur = node.value["current"] if node.value else None
    except Exception:
        cur = None
    if cur is None:
        c.select("pavucontrol", role="page tab", name_contains="Output Devices", timeout_ms=10000)
        node, _ = c.find("pavucontrol", role="slider", timeout_ms=10000)
        cur = node.value["current"]
    print(f"slider[0] current (setup read): {cur}")
    # deterministic snapshot point: focus OC foot first
    oc = next(x for x in clients() if x["class"] == "foot")
    hypr_focus("foot", oc["title"]); time.sleep(0.4)
    print("pre-plan active:", hypr_active()[:2], "cursor:", cursorpos())
    plan = [
        {"do": "atspi_tree", "app": "pavucontrol", "interesting": True},
        {"do": "atspi_select", "app": "pavucontrol", "role": "page tab", "name_contains": "Output Devices"},
        {"do": "atspi_set_value", "app": "pavucontrol", "role": "slider", "index": 0, "value": cur},
        {"do": "atspi_select", "app": "pavucontrol", "role": "page tab", "name_contains": "Playback"},
        {"do": "atspi_list"},
    ]
    d.run(plan, restore=True, label="atspi-plan")
    print("post-plan active:", hypr_active()[:2], "cursor:", cursorpos())
    print("AT-SPI PLAN TEST: PASS")
finally:
    d.close()
    p.terminate()
    try: p.wait(timeout=5)
    except Exception: p.kill()
    time.sleep(0.5)
    print("pavucontrol gone from hyprland:", all(x.get("pid") != p.pid for x in clients()))
