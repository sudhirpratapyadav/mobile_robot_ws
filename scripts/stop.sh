#!/usr/bin/env bash
# Graceful shutdown — SIGTERM first (let lifecycle cleanups run), then SIGKILL.
# Then verify nothing lingers (no PID alive, no v4l2 holders, no orphan processes).
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN_DIR="$ROOT/.run"

say()  { printf "\033[1;34m[stop]\033[0m %s\n" "$*"; }
ok()   { printf "\033[1;32m[ok]\033[0m %s\n" "$*"; }
warn() { printf "\033[1;33m[warn]\033[0m %s\n" "$*"; }

ORDER=(frontend backend ros2aria fake_robot)  # frontend first so peers don't reconnect mid-stop; ros2aria after backend so deadman stops first
# NOTE: cloudflared is a systemd service (sudo systemctl stop cloudflared) — not managed here.

# ── 1. SIGTERM via PID files ─────────────────────────────────────────────────
for name in "${ORDER[@]}"; do
    pidf="$RUN_DIR/$name.pid"
    [ -f "$pidf" ] || continue
    pid=$(cat "$pidf" 2>/dev/null || echo 0)
    if [ "$pid" -gt 0 ] && kill -0 "$pid" 2>/dev/null; then
        say "SIGTERM $name (PID $pid)"
        kill -TERM "$pid" 2>/dev/null || true
        # Also signal process group so child processes (gst threads, vite spawns) die too
        kill -TERM -- "-$pid" 2>/dev/null || true
    fi
done

# ── 2. Wait up to 5 s ────────────────────────────────────────────────────────
DEADLINE=$(( $(date +%s) + 5 ))
while true; do
    alive=0
    for name in "${ORDER[@]}"; do
        pidf="$RUN_DIR/$name.pid"
        [ -f "$pidf" ] || continue
        pid=$(cat "$pidf" 2>/dev/null || echo 0)
        if [ "$pid" -gt 0 ] && kill -0 "$pid" 2>/dev/null; then
            alive=1
        fi
    done
    [ "$alive" -eq 0 ] && break
    [ $(date +%s) -ge $DEADLINE ] && break
    sleep 0.2
done

# ── 3. SIGKILL stragglers ────────────────────────────────────────────────────
for name in "${ORDER[@]}"; do
    pidf="$RUN_DIR/$name.pid"
    [ -f "$pidf" ] || continue
    pid=$(cat "$pidf" 2>/dev/null || echo 0)
    if [ "$pid" -gt 0 ] && kill -0 "$pid" 2>/dev/null; then
        warn "SIGKILL $name (PID $pid) — did not exit gracefully"
        kill -KILL "$pid" 2>/dev/null || true
        kill -KILL -- "-$pid" 2>/dev/null || true
    fi
    rm -f "$pidf"
done

# ── 4. Sweep for any leftovers by command name ───────────────────────────────
sweep() {
    local pat="$1"
    pgrep -f "$pat" >/dev/null 2>&1 && {
        warn "leftover matching: $pat"
        pgrep -af "$pat"
        pkill -TERM -f "$pat" 2>/dev/null || true
        sleep 0.5
        pkill -KILL -f "$pat" 2>/dev/null || true
    } || true
}
sweep 'fake_mobile_sim.fake_robot|ros2 run fake_mobile_sim'
sweep 'ros2aria_run|ros2 run ros2aria'
sweep 'backend\.main'
sweep '/vite\b|/vite$'
# Do NOT sweep cloudflared — it's a systemd-managed service.

# ── 5. Verify nothing lingers ────────────────────────────────────────────────
say "post-shutdown checks"

leftover=0

# Process check (exclude the running stop.sh and any shells holding our own pattern)
self_pid=$$
for pat in "fake_mobile_sim.fake_robot|fake_mobile_sim/lib/fake_mobile_sim/fake_robot" \
           "ros2aria_run|ros2aria/lib/ros2aria/ros2aria_run" \
           "python3 -m backend\.main|backend/main\.py" \
           "node .*/vite$"; do
    matches=$(pgrep -af "$pat" | grep -vE "stop\.sh|grep|pgrep" || true)
    if [ -n "$matches" ]; then
        warn "still running:"
        echo "$matches"
        leftover=1
    fi
done

# v4l2 device free?
if [ -e /dev/video10 ]; then
    holder=$(fuser /dev/video10 2>/dev/null | awk '{print $1}' || true)
    if [ -n "$holder" ]; then
        warn "/dev/video10 still held by PID(s): $holder"
        leftover=1
    fi
fi

# Ports free?
for port in 8080 5173; do
    if ss -ltn 2>/dev/null | grep -q ":$port "; then
        warn "port $port still bound"
        ss -ltnp 2>/dev/null | grep ":$port " || true
        leftover=1
    fi
done

# Pidfile residues?
ls "$RUN_DIR"/*.pid 2>/dev/null | while read -r f; do
    warn "stale pidfile: $f"; rm -f "$f"
done

if [ "$leftover" -eq 0 ]; then
    ok "everything stopped cleanly"
else
    warn "some leftovers detected — investigate above"
    exit 2
fi
