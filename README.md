# fastagent — frontier GUI harness (Hyprland + Chromium/CDP + free planners)

Tell it a task in plain English. A planner model (free tiers) emits a JSON
**plan**; a local daemon validates and executes it in one run — mouse, keyboard,
windows, clipboard, screenshots, and full browser DOM control — with asserts,
waits, and snapshot/restore. You watch; it verifies by state, not by vibes.

## Architecture

```
goal (english)
  └─► planner transport (fallback chain, $0)
        groq: direct API qwen/qwen3.8-27b          (~1–2s/turn)
        api : warm OpenCode server, fastagent-planner agent, opencode/muse-ember-1.1-free
        cli : opencode run --agent fastagent-planner (deepseek-v4.1-flash-free) (~3–10s)
  └─► validate plan (allowlist, /tmp shot paths, vk_type needs expect_class)
  └─► Daemon3 executor (one local run, no LLM round-trips per action)
        ├─ Hyprland IPC socket      focus/move/resize/close by window object
        ├─ vinput2 serve            persistent virtual pointer (37k moves/s)
        ├─ fastd                    virtual keyboard (901 chars/s @1ms hold),
        │                           clipboard cache, damage screencopy crops (~24ms)
        └─ cdp-daemon (Node)        persistent CDP sessions per tab:
                                      goto/wait_selector/wait_text/click_text (trusted
                                      input at DOM centre)/links/text/eval/media_*
                                      (all-tabs enumeration + MediaSession fallback)
```

Perception ladder (cheapest first): Hyprland IPC → CDP DOM/media state →
AT-SPI semantics (native GTK/Qt) → clipboard → damage-crop screenshot →
full screenshot. Most steps never burn vision tokens. Browser-only plans
never touch desktop cursor/focus.

## Quick start

```bash
# isolated automation Chromium (headless, :9223)
./launch_browser.sh 9223 headless /tmp/fastagent-browser-profile
# or a visible managed browser (persistent profile, :9224)
./launch_browser.sh 9224 headed

python3 fastagent.py ping
python3 fastagent.py run "Pause all browser media, search YouTube for burnaboy low, click the official video, verify it is playing"
python3 fastagent.py run "Open a terminal, write free/df info to /tmp/report.txt, screenshot it" --dry-run
python3 fastagent.py run --stream "Pause all media, open Wikipedia Hyprland, screenshot it, close the tab"
```

Env: `CDP_BASE` (default `http://127.0.0.1:9223`), `GROQ_API_KEY`/`GROQ_MODEL`,
`FASTAGENT_API_MODEL` (default `opencode/muse-ember-1.1-free`),
`FASTAGENT_PROFILE` for the launcher.

## Controlling your DAILY browser (logged-in profile) — DONE 2026-12-13

CDP attaches per browser instance. The daily Chromium was gracefully quit
(SIGTERM; session intact) and relaunched on the **same default profile** with:

```bash
chromium --remote-debugging-port=9222 --remote-debugging-address=127.0.0.1 &
CDP_BASE=http://127.0.0.1:9222 python3 fastagent.py ping
```

This Chromium 159 build accepts TCP CDP on the default profile dir (log:
`DevTools listening on ws://127.0.0.1:9222/...`). Verified: all tabs restored,
logged-in session (`avatarBtn:true`, no sign-in button), pause-all across tabs,
trusted play with advancing `currentTime`, and a planner-driven semantic task
(Wikipedia goto/wait/reload-free verify/screenshot/close) via `fastagent.py`.
The daily instance is **left running** with the port open (pid in
`/tmp/daily-chromium-9222.pid`); revert anytime by restarting Chromium without
the flag. Lessons: close CDP tabs with `browser_close_tab` — `window.close()`
eval silently no-ops on CDP-created tabs. The managed-profile launcher remains
available for a separate, disposable automation browser. CDP on 127.0.0.1 only:
any local process can drive it — that's the performance/security tradeoff chosen here.

### Profile layout & hardening (2026-12-14)

One dedicated Chrome profile per node under `~/.local/share/fastagent/profiles/<node>/`,
mode `0700` (files `0600`), never in `/tmp`, never shared across machines:

| Node | Profile | CDP | Sandbox |
|---|---|---|---|
| local isolated | `profiles/local-isolated` | 127.0.0.1:9223 | on (no `--no-sandbox`) |
| local managed (headed) | `profiles/managed` | launcher default | on |
| daily (logged-in) | `~/.config/chromium` (default) | 127.0.0.1:9222 | on |
| static-server worker | `profiles/server-worker` | 127.0.0.1:9223 via tunnel :19223 | **off — proven necessary**: sandboxed launch core-dumps (userns/AppArmor); disposable logged-out profile, loopback only |
| small-station worker | `profiles/laptop-worker` | 127.0.0.1:9223 via tunnel :19224 | on (verified launches sandboxed) |

All listeners verified loopback-only (`ss`); automation launches add
`--disable-extensions`. Residual risk: same-UID processes can always read a
profile and reach loopback CDP — per-node separation limits blast radius
(worker profiles hold no logins; only the daily profile carries sessions).

## Measured performance (this machine, 2026-12-13)

| Operation | Result |
|---|---|
| Mouse moves, persistent pointer server | 37,426/s (0.03ms) |
| Mouse moves, Hyprland socket eval | 4,604/s (0.22ms) |
| Virtual-keyboard typing @1ms hold | 901 chars/s, byte-exact |
| grim full-screen PNG | ~340ms / 689KB |
| CDP crop screenshot (400×300) | ~24ms wall |
| CDP eval RTT (Py→Node→WS) | ~4ms |
| CDP wait_selector (already present) | 4ms; polls every 100ms until present |
| CDP pause_all_media (2 tabs) | 12ms (bench) / 0.08–0.16s (full plans) |
| CDP text extract (2000 chars) | 4ms |
| Planner turn, Groq qwen3.8-27b | 0.95–1.9s, $0 free tier |
| Planner turn, warm API mine/gemini | 2.53s, $0 |
| Planner turn, opencode CLI spawn | 6.3–10.6s, $0 |
| Unified wiki task (planner+8 steps) | 1.28s + 4.30s exec, screenshot verified |
| AT-SPI pavucontrol (GTK3): tab select + slider set | select_child ok (selected state verified); set_current_value(83712.0) ok, unchanged |
| AT-SPI loupe (GTK4): GAction zoom-in/out + close | zoom diff AE≈520k px, best-fit restored, window.close verified gone |
| AT-SPI Qt6/PySide6 spike: click/select/set-value/text | Count 0→1, slider 42→77, Alpha→Beta selected, `hello-qt` read — all PASS (needs ALWAYS_ON env) |
| Streaming NDJSON (Groq SSE): time-to-first-action | **0.887s** vs batch TTFA 2.89s (same goal; batch run had 1.70s Groq queue spike, server gen 0.57s) |
| Streaming total wall (planner+exec overlapped) | 2.64s vs batch 2.89s planner + 2.92s exec = 5.81s |

## Planner agent

`~/.config/opencode/agents/fastagent-planner.md` — deny-all tools, ~350-token
system prompt carrying the full step schema (desktop + browser_* steps).
Semantic steps (`focus_contains`, `click_window_centre`, `shot_window`,
`browser_click_text`, `browser_pause_all_media`, …) mean small free models
never do pixel arithmetic; the daemon resolves geometry from live state.

## Safety rails (learned the hard way)

- Focus-assert before any typing (`expect_class`); address-checked window kills.
- Plan allowlist validation before execution; failures restore cursor+focus
  (desktop plans) and abort loudly — e.g. refusing to pause a tab that doesn't exist.
- Browser-only plans skip desktop state entirely.
- Poll for content (selector/text/media state), never blind-sleep and trust.
- CDP `goto` ignores post-navigation title hints as tab selectors (bug fixed 2026-12-13).

## Known limits / next frontier

- Spotify/custom WebAudio players: no `<audio>` element until playback; MediaSession
  state is used as fallback. Logged-out isolated profiles can't play full tracks —
  use the daily-profile CDP option above for logged-in playback.
- Cross-origin iframe media/shadow-DOM media not yet enumerated (single-context eval).
- Full-frame PNG encode ~340ms in screencopy path; CDP screenshots ~85ms. Next:
  JPEG/scale-before-encode + damage-region crops in CDP path too.
- Streaming: NDJSON over Groq SSE with incremental step execution (`--stream`) — done;
  api/cli transports remain batch-only (early stream failure falls back to them automatically).
- AT-SPI: GTK3 (pavucontrol) + GTK4 (loupe) verified 2026-12-13; Qt6 (PySide6 spike)
  verified 2026-12-14 — click/select/set-value/text all PASS. Qt apps need
  `QT_ACCESSIBILITY=1 QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1` on this host (bridge is
  compiled into QtGui; without ALWAYS_ON it stays dormant). Text reads try both
  `get_string_at_offset` (GTK) and TextRange `get_text_at_offset` (Qt). Limits:
  `grab_focus` rejected by pavucontrol's ATK adaptor for every widget (`atspi_error 1`)
  — use Hyprland window focus + AT-SPI value/action ops instead; Qt EditableText
  delete is a no-op in the bridge (semantic typing = focus + virtual keyboard).
- Remote nodes: static-server AND small-station verified (CDP Chromium over SSH tunnels,
  semantic goto/wait/click_text chain PASS on both; small-station Hyprland cursor/grim
  control also verified — see FLEET.md).

## Files

- `fastagent.py` — unified CLI (`ping` / `run`), planner transports, validation
- `fastctl3.py` — Daemon3 executor (desktop + browser steps, snapshot/restore)
- `cdp_client.py` / `cdp-daemon.mjs` — persistent CDP client/daemon (Node, zero deps)
- `launch_browser.sh` — managed Chromium launcher (headed/headless, any port/profile)
- `atspi_client.py` — AT-SPI2 semantic client (tree/find/click/select/focus/set-value/text/action)
- `fastd.c` (+ generated protocol code for virtual-keyboard/data-control/screencopy)
- `fastctl.py`, `fastctl2.py` — Hyprland socket client, persistent pointer server (`vinput2`)
- Tests: `test_cdp_adapter.py`, `test_generic_sites.py`, `test_atspi.py`, `test_atspi_plan.py`, `planner_demo*.py`, `test_help.py`

## Exact plans and form filling (2026-12-22)

When the exact steps matter (a form on a logged-in site), skip the planner:

```bash
fastagent exec plan.json        # or: ... | fastagent exec -
fastagent exec plan.json --dry-run
```

Same allowlist as `run`. Add `"full": true` to `browser_text` / `browser_eval` to get the whole
result instead of a 300-character preview; `browser_text` now honours `url_contains` /
`title_contains` / `target_id` like every other browser step.

For forms, use `browser_call` with the daemon's `snapshot` → `type_id` → `click_id`:

- `type_id` now clears **contenteditable** editors too (LinkedIn's headline and description
  fields are editable divs, not inputs; before, the new text was appended to the old).
- `set_files {files, selector?}` attaches local files to an `<input type=file>` (the last one on the page by default). Click the site's own upload button first: the daemon intercepts the file picker that opens, so no native "Open Files" window appears on the person's screen, and `set_files` fills the input that asked. Interception lasts only while the daemon is connected.
- The snapshot does not number every control: some dialog buttons (an image editor's Next, a link preview's ✕) are missing from it. Tag the exact element by its label and position with `eval`, then `click_selector` it, so the click still goes to one known element.
- LinkedIn hides the composer's Media button while a link preview card is shown; remove the card first.
- `select_id {id, option}` picks a <select> option by its visible text in a way React notices.
- `press` takes `"mods": "shift"` (also ctrl, alt, meta). Rich editors need **Shift+Enter**
  for a line break; plain Enter is ignored or submits.
- Snapshot numbers change between page loads. Find an element by its label in the snapshot
  each time, never reuse a number from an earlier load, and read a button's label before
  clicking it (LinkedIn puts Delete next to Save).
- Type, then read the field back and compare before clicking Save.
- Sites like LinkedIn render lower sections only in the visible tab. Text missing from a
  background tab may simply not be drawn yet: `activate` the tab before concluding.
