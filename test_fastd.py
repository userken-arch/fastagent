#!/usr/bin/env python3
import base64, json, subprocess, sys, time
sys.path.insert(0, "/home/ken/Projects/fastagent")
from fastctl import ev, active, focus, cursorpos, move

FASTD = "/home/ken/Projects/fastagent/fastd"

class Fastd:
    def __init__(self):
        self.p = subprocess.Popen([FASTD], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, bufsize=1)
    def cmd(self, line, timeout=10):
        t0 = time.time()
        self.p.stdin.write(line + "\n"); self.p.stdin.flush()
        ack = self.p.stdout.readline().strip()
        return ack, time.time() - t0
    def close(self):
        try:
            self.p.stdin.write("quit\n"); self.p.stdin.flush(); self.p.wait(timeout=3)
        except Exception:
            self.p.kill()
        err = self.p.stderr.read() if self.p.stderr else ""
        if err.strip():
            print("fastd stderr:", err[:500])

def clients():
    return json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], text=True))

d = Fastd()
orig_cursor = cursorpos()
oc = next(c for c in clients() if c["class"] == "foot")
print("ping:", d.cmd("ping"))

# --- clipboard: daemon write -> system wl-paste ---
msg = "hello fastd clipboard 123"
ack, dt = d.cmd("clipwrite " + base64.b64encode(msg.encode()).decode())
sysread = subprocess.run(["wl-paste", "-n"], capture_output=True, text=True).stdout
print(f"clipwrite ack={ack} ({dt*1000:.0f}ms) wl-paste={sysread!r} match={sysread==msg}")
# --- clipboard: system wl-copy -> daemon clipread ---
subprocess.run(["wl-copy", "external-clip-test"], input="", text=True)
time.sleep(0.6)
ack, dt = d.cmd("clipread")
b64 = ack.split(" ", 1)[1] if " " in ack else ""
val = base64.b64decode(b64).decode() if b64 and b64 != "-" else ""
print(f"clipread ack={ack[:60]}... ({dt*1000:.0f}ms) value={val!r} match={val=='external-clip-test'}")

# --- screencopy timings ---
for label, args in [("full1", "0 0 1920 1200 /tmp/fastd-shot1.png"),
                    ("full2", "0 0 1920 1200 /tmp/fastd-shot2.png"),
                    ("crop", "200 200 400 300 /tmp/fastd-shot3.png"),
                    ("crop2", "200 200 400 300 /tmp/fastd-shot4.png")]:
    ack, dt = d.cmd(f"shot {args}", timeout=15)
    print(f"shot {label}: ack={ack!r} wall={dt*1000:.0f}ms")

# --- virtual keyboard typing into scratch foot (tee log verifies) ---
open("/tmp/fastd-vk-test.txt", "w").close()
before = {c["address"] for c in clients()}
ev('hl.dispatch(hl.dsp.exec_cmd("foot -e tee /tmp/fastd-vk-test.txt"))')
nf = None
for _ in range(30):
    time.sleep(0.3)
    news = [c for c in clients() if c["class"] == "foot" and c["address"] not in before]
    if news: nf = news[0]; break
assert nf, "no scratch foot"
focus("foot", nf["title"]); time.sleep(0.4)
assert active()[2] == nf["address"], f"ABORT vk focus {active()}"
# transport escapes: \\n in printf format = literal \n chars typed; trailing \n (2 chars) = Return key
payload = r"printf 'vk-typed %s\n' $((40+2))" + r"\n"
t0 = time.time()
ack, dt = d.cmd("type " + payload)
print(f"type ack={ack!r} wall={dt*1000:.0f}ms chars/s={len(payload)/dt:.0f}")
time.sleep(0.6)
# typing benchmark: 200 chars of 'a' (no shell effect, goes into tee second line) - skip, would pollute log; measure with harmless repeated digits then ctrl-c? just report above.
content = open("/tmp/fastd-vk-test.txt").read()
print("tee content:", repr(content), "PASS" if "vk-typed 42" in content else "FAIL")
# cleanup scratch: type exit via vk
assert active()[2] == nf["address"]
d.cmd(r"type exit\n")
time.sleep(0.8)
feet = [c for c in clients() if c["class"] == "foot"]
print("foot after vk-exit:", [(c["address"], c["title"]) for c in feet])
focus("foot", oc["title"]); time.sleep(0.3)
move(*orig_cursor)
print("restored active:", active()[:2], "cursor:", cursorpos(), "orig:", orig_cursor)
d.close()
print("clients final:", [(c["class"], c["title"][:30]) for c in clients()])
