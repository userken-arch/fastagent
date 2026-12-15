#!/usr/bin/env python3
"""Qt6 AT-SPI spike test: launch PySide6 window, enumerate via AtspiClient, then
 click button (label Count: 0->1), set slider 42->77, switch tab Alpha->Beta,
 read line-edit text — all semantic, no pixels. Cleans up the app process."""
import os, subprocess, sys, time
sys.path.insert(0, "/home/ken/Projects/tmp/fastd")
from atspi_client import AtspiClient

def _has(client, role, name_contains):
    try:
        client.find("Spike", role=role, name_contains=name_contains, timeout_ms=1500)
        return True
    except Exception:
        return False

results = {}
env = dict(os.environ, QT_ACCESSIBILITY="1", QT_LINUX_ACCESSIBILITY_ALWAYS_ON="1")
proc = subprocess.Popen([sys.executable, "/home/ken/Projects/tmp/fastd/qt_spike_app.py"],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                        start_new_session=True, env=env)
print("qt app pid:", proc.pid)
ready = proc.stdout.readline().strip()
print("app stdout:", ready)
assert ready == "READY", f"app did not become ready (rc={proc.poll()})"

c = AtspiClient()
try:
    app, name = c.find_app("Spike", timeout_ms=20000)
    print(f"appeared in AT-SPI as {name!r}")
    tr = c.tree("Spike", interesting=True)
    print(f"tree nodes_total={tr['nodes_total']} interesting={len(tr['nodes'])}")
    for n in tr["nodes"]:
        if n["role"] in ("push button", "button", "slider", "page tab", "tab", "label", "text", "entry", "check box") or n["actions"] or n["value"]:
            print(f"   {n['role']:<14} {n['name'][:40]!r} actions={n['actions']} value={n['value']} states={n['states'][:6]} bounds={n['bounds']}")

    # --- click button -> label changes ---
    try:
        role = next((r for r in ("push button", "button") if _has(c, r, "PokeButton")), "push button")
        r = c.click("Spike", role=role, name_contains="PokeButton", timeout_ms=10000)
        print(f"[click] role={role} -> {r['clicked']}")
        node, _ = c.find("Spike", role="label", name_contains="Count: 1", timeout_ms=8000)
        print(f"[click] label now: {node.name!r}")
        assert r["clicked"]["ok"] and "Count: 1" in node.name
        results["click"] = "PASS"
    except Exception as e:
        print(f"[click] FAIL: {e}")
        results["click"] = f"FAIL {e}"

    # --- slider set-value 42 -> 77 ---
    try:
        node, _ = c.find("Spike", role="slider", timeout_ms=10000)
        before = node.value["current"] if node.value else None
        print(f"[slider] before={node.to_dict()}")
        sv = c.set_value("Spike", 77, role="slider", timeout_ms=10000)
        print(f"[slider] set 77: ok={sv['set']['ok']} after={sv['after']['value']}")
        results["set_value"] = "PASS" if (sv["set"]["ok"] and sv["after"]["value"] and abs(sv["after"]["value"]["current"] - 77) < 1e-9) else "FAIL mismatch"
        print(f"[slider] before_value={before} -> {results['set_value']}")
    except Exception as e:
        print(f"[slider] FAIL: {e}")
        results["set_value"] = f"FAIL {e}"

    # --- tab switch Alpha -> Beta (select, fallback click) ---
    try:
        _, nodes = c.walk_app("Spike")
        beta_roles = [n.role for n in nodes if n.name.strip() == "Beta"]
        print(f"[tab] Beta node roles: {beta_roles}")
        role = next((r for r in ("page tab", "tab", "push button", "toggle button", "button") if r in beta_roles), beta_roles[0] if beta_roles else "page tab")
        try:
            r = c.select("Spike", role=role, name_contains="Beta", timeout_ms=10000)
            how = f"select ok={r['selected']['ok']} after_states={r['after']['states']}"
            selected_ok = "selected" in r["after"]["states"]
        except Exception as se:
            print(f"[tab] select failed ({str(se)[:140]}); falling back to click")
            r = c.click("Spike", role=role, name_contains="Beta", timeout_ms=10000)
            how = f"click ok={r['clicked']['ok']} after_states={r['after']['states']}"
            selected_ok = "selected" in r["after"]["states"]
        time.sleep(0.4)
        beta_page, _ = c.find("Spike", role="label", name_contains="Beta page", timeout_ms=8000)
        alpha_page, _ = c.find("Spike", role="label", name_contains="Alpha page", timeout_ms=8000)
        print(f"[tab] {how}")
        print(f"[tab] Beta page states={beta_page.states} Alpha page states={alpha_page.states}")
        beta_showing = ("showing" in beta_page.states or "visible" in beta_page.states)
        alpha_showing = ("showing" in alpha_page.states or "visible" in alpha_page.states)
        results["tab"] = "PASS" if (selected_ok or (beta_showing and not alpha_showing)) else "FAIL no evidence of switch"
    except Exception as e:
        print(f"[tab] FAIL: {e}")
        results["tab"] = f"FAIL {e}"

    # --- line edit text read ---
    try:
        got = None
        for role in ("text", "entry", "password text"):
            for idx in range(4):
                try:
                    t = c.get_text("Spike", role=role, index=idx, timeout_ms=2000)
                except Exception:
                    continue
                if "hello-qt" in t["text"]:
                    got = t; break
            if got: break
        print(f"[text] line edit: {got}")
        results["text"] = "PASS" if got else "FAIL hello-qt not found via Text interface"
    except Exception as e:
        print(f"[text] FAIL: {e}")
        results["text"] = f"FAIL {e}"
finally:
    proc.terminate()
    try: proc.wait(timeout=6)
    except Exception: proc.kill()
    time.sleep(1.0)
    try:
        gone = all("spike" not in a["name"].lower() for a in c.apps())
    except Exception:
        gone = False
    print(f"cleanup: app gone from AT-SPI: {gone}, proc rc={proc.poll()}")
    err = (proc.stderr.read() or "")[-400:] if proc.stderr else ""
    if err.strip():
        print("app stderr tail:", err.replace(chr(10), " | ")[:400])

print("\nRESULTS:", results)
sys.exit(0 if all(v == "PASS" for v in results.values()) else 1)
