#!/usr/bin/env bash
# launch_browser.sh [port] [headed|headless] [profile_dir]
# Starts a Chromium instance with a CDP endpoint for fastagent.
# SECURITY MODEL (2026-12-14):
#  - One dedicated profile PER NODE under ~/.local/share/fastagent/profiles/<node>/
#    (local-isolated, managed, server-worker, laptop-worker) — never shared, never /tmp.
#  - Profile dirs forced to mode 700 (cookies/logins are same-UID readable at best).
#  - CDP binds 127.0.0.1 ONLY (never 0.0.0.0); remote nodes are reached via SSH tunnels.
#  - NO --no-sandbox by default; set FASTAGENT_NO_SANDBOX=1 only where userns/AppArmor
#    blocks Chrome's sandbox (observed: Ubuntu servers). Daily profile stays sandboxed.
# Daily-profile option: quit daily Chromium, then run with the DEFAULT profile:
#   FASTAGENT_PROFILE=~/.config/chromium ./launch_browser.sh 9222 headed
# (tabs/session restore from that profile; agent then sees your logged-in pages).
set -euo pipefail
umask 077
PORT="${1:-9223}"
MODE="${2:-headed}"
PROFILE="${3:-${FASTAGENT_PROFILE:-$HOME/.local/share/fastagent/profiles/managed}}"
URL="${4:-about:blank}"
VERSION_URL="http://127.0.0.1:${PORT}/json/version"
PIDFILE="/tmp/fastagent-browser-${PORT}.pid"
LOGFILE="/tmp/fastagent-browser-${PORT}.log"

if curl -fsS --max-time 2 "$VERSION_URL" >/dev/null 2>&1; then
  echo "CDP endpoint already live on :${PORT}"
  curl -s --max-time 3 "$VERSION_URL" | head -c 400; echo
  exit 0
fi
mkdir -p "$PROFILE"
chmod 700 "$PROFILE" || true
ARGS=(
  --remote-debugging-port="$PORT"
  --remote-debugging-address=127.0.0.1
  --user-data-dir="$PROFILE"
  --no-first-run
  --no-default-browser-check
  --noerrdialogs
  --disable-extensions
)
if [ "${FASTAGENT_NO_SANDBOX:-0}" = "1" ]; then
  ARGS+=(--no-sandbox)
  echo "WARNING: --no-sandbox requested (FASTAGENT_NO_SANDBOX=1) — disposable worker profiles only" >&2
fi
if [ "$MODE" = "headless" ]; then
  ARGS+=(--headless=new --disable-dev-shm-usage --ozone-platform=headless)
fi
echo "launching chromium port=${PORT} mode=${MODE} profile=${PROFILE}"
nohup chromium "${ARGS[@]}" "$URL" >"$LOGFILE" 2>&1 &
echo $! > "$PIDFILE"
for _ in $(seq 1 60); do
  if curl -fsS --max-time 2 "$VERSION_URL" >/dev/null 2>&1; then
    echo "CDP ready on :${PORT} pid=$(cat "$PIDFILE") log=${LOGFILE}"
    curl -s --max-time 3 "$VERSION_URL" | head -c 400; echo
    exit 0
  fi
  sleep 0.5
done
echo "FAILED to start CDP on :${PORT}; log tail:" >&2
tail -n 30 "$LOGFILE" >&2
exit 1
