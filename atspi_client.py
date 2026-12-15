#!/usr/bin/env python3
"""Minimal AT-SPI2 semantic client for native GTK/Qt windows (fastagent).

Walks the accessibility tree (apps -> windows -> controls), matches controls
by role/name, and acts WITHOUT pixels or synthetic mouse events:
  - click  via Action.do_action ("click"/"press"/"activate"/"toggle"/...)
  - focus  via Component.grab_focus()
  - slider/spin value via Value.get/set_current_value()
  - text   via Text.get_text() (entries, labels, terminal buffers)
CLI:
  atspi_client.py list
  atspi_client.py tree --app pavucontrol [--interesting]
  atspi_client.py click --app pavucontrol --role "page tab" --name-contains Configuration
  atspi_client.py focus --app pavucontrol --role slider --index 0
  atspi_client.py set-value --app pavucontrol --role slider --index 0 --value 0.65
Library use: AtspiClient().apps()/.tree(app)/.find(...)/.click(...) -> dicts
"""
import argparse, json, sys, time

import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)

import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib  # noqa: E402

_STATE_NAMES = {}
try:
    for _a in dir(Atspi.StateType):
        try:
            _STATE_NAMES[int(getattr(Atspi.StateType, _a))] = _a.lower()
        except Exception:
            pass
except Exception:
    _STATE_NAMES = {}

_CTX = GLib.MainContext.default()
def _pump(rounds=20):
    """Drive the default main context so libatspi's registry cache updates."""
    for _ in range(rounds):
        if not _CTX.iteration(False):
            break

PREF_ACTIONS = ["click", "press", "activate", "toggle", "select", "check", "expand", "show"]

def _states(obj):
    try:
        return [_STATE_NAMES.get(int(s), str(s)) for s in obj.get_state_set().get_states()]
    except Exception:
        return []

def _bounds(obj):
    # libatspi >=2.62 flattens interfaces onto Accessible; extents return Atspi.Rect.
    for fn in (lambda: obj.get_extents(Atspi.CoordType.WINDOW),
               lambda: obj.get_component().get_extents(Atspi.CoordType.WINDOW),
               lambda: obj.get_extents(Atspi.CoordType.SCREEN)):
        try:
            r = fn()
            if hasattr(r, "x"):
                return [int(r.x), int(r.y), int(r.width), int(r.height)]
            return [int(r[0]), int(r[1]), int(r[2]), int(r[3])]
        except Exception:
            continue
    return None

def _action_obj(obj):
    try:
        n = obj.get_n_actions()
        return obj
    except Exception:
        pass
    try:
        return obj.get_action()
    except Exception:
        return None

def _actions(obj):
    a = _action_obj(obj)
    if a is None: return []
    try:
        return [a.get_action_name(i) for i in range(a.get_n_actions())]
    except Exception:
        return []

def _do_action(obj, idx):
    a = _action_obj(obj)
    if a is None: raise AssertionError("no Action interface")
    return a.do_action(idx)

def _value_call(obj, method, *args):
    try:
        return getattr(obj, method)(*args)
    except Exception:
        return getattr(obj.get_value(), method)(*args)

def _value(obj):
    try:
        if not obj.is_value():
            return None
    except Exception:
        pass
    try:
        cur = _value_call(obj, "get_current_value")
        mn = _value_call(obj, "get_minimum_value")
        mx = _value_call(obj, "get_maximum_value")
    except Exception:
        return None
    try:
        desc = _value_call(obj, "get_value_description")
    except Exception:
        desc = ""
    return {"current": cur, "min": mn, "max": mx, "desc": desc}

class Node:
    __slots__ = ("obj", "role", "name", "desc", "states", "bounds", "actions", "value", "depth")
    def __init__(self, obj, depth):
        self.obj = obj; self.depth = depth
        try: self.role = obj.get_role_name() or ""
        except Exception: self.role = ""
        try: self.name = obj.get_name() or ""
        except Exception: self.name = ""
        try: self.desc = obj.get_description() or ""
        except Exception: self.desc = ""
        self.states = _states(obj)
        self.bounds = _bounds(obj)
        self.actions = _actions(obj)
        self.value = _value(obj)
    def to_dict(self):
        return {"role": self.role, "name": self.name, "desc": self.desc[:80],
                "states": self.states, "bounds": self.bounds, "actions": self.actions,
                "value": self.value, "depth": self.depth}

class AtspiClient:
    def __init__(self, desktop_index=0):
        self.desktop = Atspi.get_desktop(desktop_index)
        if self.desktop is None:
            raise RuntimeError("no AT-SPI desktop (is at-spi-dbus-bus running?)")

    def _children(self, obj):
        # PyGObject Atspi.Accessible has no get_children(); use count+index.
        _pump(5)
        try:
            n = obj.get_child_count()
            return [obj.get_child_at_index(i) for i in range(n)]
        except Exception:
            return []

    def apps(self):
        out = []
        for app in self._children(self.desktop):
            try: name = app.get_name() or ""
            except Exception: name = ""
            out.append({"name": name, "windows": len(self._children(app))})
        return out

    def find_app(self, contains=None, timeout_ms=0):
        deadline = time.time() + timeout_ms / 1000.0
        while True:
            for app in self._children(self.desktop):
                try: name = app.get_name() or ""
                except Exception: name = ""
                if contains is None or contains.lower() in name.lower():
                    return app, name
            if time.time() >= deadline: break
            time.sleep(0.25)
        raise AssertionError(f"AT-SPI app not found: {contains!r}; have {[a['name'] for a in self.apps()]}")

    def walk_app(self, app_contains, max_depth=14, max_nodes=2500):
        app, app_name = self.find_app(app_contains)
        nodes = []
        def rec(obj, depth):
            if len(nodes) >= max_nodes or depth > max_depth: return
            n = Node(obj, depth); nodes.append(n)
            for ch in self._children(obj):
                rec(ch, depth + 1)
        rec(app, 0)
        return app_name, nodes

    def tree(self, app_contains, interesting=False, max_nodes=2500):
        app_name, nodes = self.walk_app(app_contains, max_nodes=max_nodes)
        keep_roles = {"page tab", "push button", "toggle button", "check box", "radio button",
                      "slider", "spin button", "entry", "password text", "text", "frame",
                      "list item", "menu item", "label", "terminal"}
        rows = []
        for n in nodes:
            if interesting and not (n.role in keep_roles or n.depth <= 2 or n.value is not None or n.actions):
                continue
            rows.append(n.to_dict())
        return {"app": app_name, "nodes_total": len(nodes), "nodes": rows}

    def find(self, app_contains, role=None, name_contains=None, index=0, timeout_ms=0):
        deadline = time.time() + timeout_ms / 1000.0
        while True:
            _, nodes = self.walk_app(app_contains, max_nodes=2500)
            hits = []
            for n in nodes:
                if role and n.role.lower() != role.lower(): continue
                if name_contains and name_contains.lower() not in n.name.lower(): continue
                hits.append(n)
            if hits:
                if index < 0 or index >= len(hits):
                    raise AssertionError(f"index {index} out of range for {len(hits)} hits (role={role} name={name_contains!r})")
                return hits[index], hits
            if time.time() >= deadline: break
            time.sleep(0.25)
        raise AssertionError(
            f"no AT-SPI node app={app_contains!r} role={role!r} name_contains={name_contains!r}; "
            f"roles present: {sorted({n.role for n in nodes})[:20]}")

    def click(self, app_contains, role=None, name_contains=None, index=0, timeout_ms=10000):
        node, hits = self.find(app_contains, role, name_contains, index, timeout_ms)
        before = node.to_dict()
        if not node.actions:
            raise AssertionError(f"node has no actions: {before}")
        names = [a.lower() for a in node.actions]
        chosen = next((names.index(p) for p in PREF_ACTIONS if p in names), 0)
        ok = _do_action(node.obj, chosen)
        time.sleep(0.35)
        # re-find the (possibly rebuilt) node to report after-state
        after = before
        try:
            node2, _ = self.find(app_contains, role, name_contains, index, timeout_ms=3000)
            after = node2.to_dict()
        except Exception:
            after = {"note": "node not re-found after action"}
        return {"clicked": {"role": node.role, "name": node.name, "action": node.actions[chosen], "ok": bool(ok)},
                "candidates": len(hits), "before": before, "after": after}

    def do_action(self, app_contains, action_name, role=None, name_contains=None, timeout_ms=10000):
        """Invoke a named action (e.g. GAction 'win.zoom-in-center') on the first matching node."""
        deadline = time.time() + timeout_ms / 1000.0
        node = None; nodes = []
        while time.time() < deadline and node is None:
            _, nodes = self.walk_app(app_contains, max_nodes=2500)
            cands = [n for n in nodes if action_name in n.actions
                     and (not role or n.role.lower() == role.lower())
                     and (not name_contains or name_contains.lower() in n.name.lower())]
            if cands: node = cands[0]; break
            time.sleep(0.25)
        if node is None:
            avail = sorted({a for n in nodes for a in n.actions})[:40]
            raise AssertionError(f"action {action_name!r} not found (role={role!r} name={name_contains!r}); available={avail}")
        before = node.to_dict()
        ok = _do_action(node.obj, node.actions.index(action_name))
        time.sleep(0.4)
        after = before
        try:
            _, nodes2 = self.walk_app(app_contains, max_nodes=2500)
            cands2 = [n for n in nodes2 if action_name in n.actions and n.role == node.role]
            if cands2: after = cands2[0].to_dict()
        except Exception:
            pass
        return {"action": action_name, "ok": bool(ok), "node": {"role": node.role, "name": node.name},
                "before": before, "after": after}

    def select(self, app_contains, role=None, name_contains=None, timeout_ms=10000):
        """Semantic selection (e.g. notebook page tabs): parent Selection.select_child(i)."""
        deadline = time.time() + timeout_ms / 1000.0
        found = None
        while time.time() < deadline and found is None:
            app, _ = self.find_app(app_contains)
            stack = [(app, None, -1, 0)]
            visited = 0
            idx_counter = 0
            # DFS recording (node,parent,child_index) at discovery time (wrapper identity is unreliable)
            order = []
            def rec(obj, parent, child_index, depth):
                nonlocal visited
                if visited > 2500 or depth > 16: return
                visited += 1
                order.append((obj, parent, child_index))
                for i, ch in enumerate(self._children(obj)):
                    rec(ch, obj, i, depth + 1)
            rec(app, None, -1, 0)
            for obj, parent, child_index in order:
                if parent is None: continue
                try: rname = obj.get_role_name() or ""
                except Exception: rname = ""
                try: nm = obj.get_name() or ""
                except Exception: nm = ""
                if role and rname.lower() != role.lower(): continue
                if name_contains and name_contains.lower() not in nm.lower(): continue
                found = (obj, parent, child_index, rname, nm)
                break
            if found is None:
                time.sleep(0.25)
        if found is None:
            raise AssertionError(f"select: no node role={role!r} name_contains={name_contains!r} in {app_contains!r}")
        obj, parent, child_index, rname, nm = found
        before = Node(obj, 0).to_dict()
        ok = None; last_exc = None
        for fn in (lambda: parent.select_child(child_index),
                   lambda: parent.get_selection().select_child(child_index)):
            try:
                ok = fn(); break
            except Exception as e:
                last_exc = e
        if ok is None and last_exc is not None:
            raise AssertionError(f"select_child({child_index}) failed: {last_exc}")
        time.sleep(0.4)
        after = before
        try:
            node2, _ = self.find(app_contains, role, name_contains, 0, timeout_ms=3000)
            after = node2.to_dict()
        except Exception:
            pass
        return {"selected": {"role": rname, "name": nm, "index": child_index, "ok": bool(ok)},
                "before": before, "after": after}

    def focus(self, app_contains, role=None, name_contains=None, index=0, timeout_ms=10000):
        node, hits = self.find(app_contains, role, name_contains, index, timeout_ms)
        errors = []
        ok = None
        for fn in (lambda: node.obj.grab_focus(),
                   lambda: node.obj.get_component().grab_focus()):
            try:
                ok = fn(); break
            except Exception as e:
                errors.append(str(e))
        if ok is None:
            raise AssertionError(f"grab_focus failed (window may be inactive; focus it first): {errors} node={node.to_dict()}")
        time.sleep(0.2)
        node2, _ = self.find(app_contains, role, name_contains, index, timeout_ms=3000)
        return {"focused": {"role": node2.role, "name": node2.name, "ok": bool(ok), "states": node2.states},
                "candidates": len(hits)}

    def set_value(self, app_contains, value, role=None, name_contains=None, index=0, timeout_ms=10000):
        node, hits = self.find(app_contains, role, name_contains, index, timeout_ms)
        if node.value is None: raise AssertionError(f"node has no Value interface: {node.to_dict()}")
        before = node.to_dict()
        ok = None; last_exc = None
        for fn in (lambda: node.obj.set_current_value(float(value)),
                   lambda: node.obj.get_value().set_current_value(float(value)),
                   lambda: node.obj.set_value(float(value)),
                   lambda: node.obj.get_value().set_value(float(value))):
            try:
                ok = fn(); break
            except Exception as e:
                last_exc = e
        if ok is None and last_exc is not None:
            raise AssertionError(f"set_value failed: {last_exc}")
        time.sleep(0.3)
        node2, _ = self.find(app_contains, role, name_contains, index, timeout_ms=3000)
        return {"set": {"role": node2.role, "name": node2.name, "ok": bool(ok)},
                "candidates": len(hits), "before": before, "after": node2.to_dict()}

    @staticmethod
    def _read_all_text(obj):
        """Read full text via whichever AT-SPI flavour the peer implements:
        new get_string_at_offset (GTK atk-bridge) or legacy TextRange API (Qt bridge)."""
        try:
            count = obj.get_character_count()
        except Exception:
            count = 0
        gran = getattr(Atspi, "TextGranularity", None)
        grans = [getattr(gran, g) for g in ("LINE", "PARAGRAPH", "CHAR")] if gran else []
        out = ""; offset = 0; seen = 0
        def _norm(res):
            # str (new GTK API on some bridges) or TextRange (Qt / legacy API)
            if isinstance(res, str):
                return res, None
            return (getattr(res, "content", "") or ""), getattr(res, "end_offset", None)
        while seen < 300:
            seg = None; next_off = None
            for g in grans:
                try:
                    s, e = _norm(obj.get_string_at_offset(offset, g))
                except Exception:
                    continue
                if s:
                    seg, next_off = s, e; break
            if seg is None:
                for g in grans:
                    try:
                        s, e = _norm(obj.get_text_at_offset(offset, g))
                    except Exception:
                        continue
                    if s:
                        seg, next_off = s, e; break
            if not seg:
                break
            out += seg; seen += 1
            if next_off is not None and next_off > offset:
                offset = next_off
            else:
                offset += len(seg)
            if count and offset >= count:
                break
        if out:
            return out
        # legacy two-arg get_text (older bridges)
        try:
            return obj.get_text(0, -1) or ""
        except Exception:
            return ""

    def get_text(self, app_contains, role=None, name_contains=None, index=0, timeout_ms=10000):
        node, _ = self.find(app_contains, role, name_contains, index, timeout_ms)
        s = self._read_all_text(node.obj)
        return {"role": node.role, "name": node.name, "text": (s or "")[:4000]}

def main():
    ap = argparse.ArgumentParser(prog="atspi_client")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    t = sub.add_parser("tree"); t.add_argument("--app", required=True); t.add_argument("--interesting", action="store_true")
    for name in ("click", "focus", "text"):
        p = sub.add_parser(name); p.add_argument("--app", required=True); p.add_argument("--role"); p.add_argument("--name-contains", dest="name_contains"); p.add_argument("--index", type=int, default=0)
    sv = sub.add_parser("set-value"); sv.add_argument("--app", required=True); sv.add_argument("--role"); sv.add_argument("--name-contains", dest="name_contains"); sv.add_argument("--index", type=int, default=0); sv.add_argument("--value", type=float, required=True)
    xa = sub.add_parser("action"); xa.add_argument("--app", required=True); xa.add_argument("--action", required=True); xa.add_argument("--role"); xa.add_argument("--name-contains", dest="name_contains")
    se = sub.add_parser("select"); se.add_argument("--app", required=True); se.add_argument("--role"); se.add_argument("--name-contains", dest="name_contains")
    a = ap.parse_args()
    c = AtspiClient()
    if a.cmd == "list":
        print(json.dumps({"apps": c.apps()}, indent=1, ensure_ascii=False))
    elif a.cmd == "tree":
        print(json.dumps(c.tree(a.app, interesting=a.interesting), indent=1, ensure_ascii=False)[:12000])
    elif a.cmd == "click":
        print(json.dumps(c.click(a.app, a.role, a.name_contains, a.index), indent=1, ensure_ascii=False))
    elif a.cmd == "focus":
        print(json.dumps(c.focus(a.app, a.role, a.name_contains, a.index), indent=1, ensure_ascii=False))
    elif a.cmd == "text":
        print(json.dumps(c.get_text(a.app, a.role, a.name_contains, a.index), indent=1, ensure_ascii=False))
    elif a.cmd == "set-value":
        print(json.dumps(c.set_value(a.app, a.value, a.role, a.name_contains, a.index), indent=1, ensure_ascii=False))
    elif a.cmd == "action":
        print(json.dumps(c.do_action(a.app, a.action, a.role, a.name_contains), indent=1, ensure_ascii=False))
    elif a.cmd == "select":
        print(json.dumps(c.select(a.app, a.role, a.name_contains), indent=1, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
