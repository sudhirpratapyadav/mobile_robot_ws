#!/usr/bin/env bash
# Start the whole stack with proper preflight + PID tracking + log capture.
# Idempotent: refuses to start a second copy if PIDs are alive.
# NOTE: no `set -u` — ROS Foxy setup.bash references several unset variables.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

RUN_DIR="$ROOT/.run"
mkdir -p "$RUN_DIR"

say()  { printf "\033[1;34m[start]\033[0m %s\n" "$*"; }
ok()   { printf "\033[1;32m[ok]\033[0m %s\n" "$*"; }
fail() { printf "\033[1;31m[fail]\033[0m %s\n" "$*"; exit 1; }
warn() { printf "\033[1;33m[warn]\033[0m %s\n" "$*"; }

# ── Mode selection ────────────────────────────────────────────────────────────
#
# Default: real RealSense D455 color stream at /dev/video2.
# Set MODE=fake to use the fake_mobile_sim game on /dev/video10 instead.
#
MODE="${MODE:-real}"
case "$MODE" in
    real)
        VIDEO_DEVICE="${VIDEO_DEVICE:-/dev/video2}"
        ;;
    fake)
        VIDEO_DEVICE="${VIDEO_DEVICE:-/dev/video10}"
        ;;
    *)
        fail "MODE must be 'real' or 'fake' (got: $MODE)"
        ;;
esac
SERIAL_PORT="${SERIAL_PORT:-/dev/ttyUSB0}"
say "mode: $MODE  device: $VIDEO_DEVICE  serial: $SERIAL_PORT"

# ── Preflight ────────────────────────────────────────────────────────────────

say "preflight"

# v4l2 device
if [ "$MODE" = "fake" ] && [ ! -e /dev/video10 ]; then
    say "/dev/video10 missing — running setup-v4l2loopback.sh"
    "$ROOT/scripts/setup-v4l2loopback.sh" || fail "v4l2loopback setup failed"
fi
if [ ! -e "$VIDEO_DEVICE" ]; then
    fail "$VIDEO_DEVICE not present (RealSense plugged in? lsusb | grep Intel)"
fi
HOLDER=$(fuser "$VIDEO_DEVICE" 2>/dev/null || true)
if [ -n "$HOLDER" ]; then
    fail "$VIDEO_DEVICE is held by PID(s):$HOLDER — run scripts/stop.sh first"
fi

# Serial port for the P3DX (real mode only)
if [ "$MODE" = "real" ]; then
    if [ ! -e "$SERIAL_PORT" ]; then
        fail "$SERIAL_PORT not present (P3DX powered + USB connected?)"
    fi
    SHOLDER=$(fuser "$SERIAL_PORT" 2>/dev/null || true)
    if [ -n "$SHOLDER" ]; then
        fail "$SERIAL_PORT is held by PID(s):$SHOLDER — run scripts/stop.sh first"
    fi
fi

# Backend port free
if ss -ltn 2>/dev/null | grep -q ':8080 '; then
    fail "port 8080 in use — run scripts/stop.sh first"
fi
if ss -ltn 2>/dev/null | grep -q ':5173 '; then
    fail "port 5173 in use — run scripts/stop.sh first"
fi

# PID files alive?
# (cloudflared runs as a systemd service now — not managed here.)
for f in "$RUN_DIR"/{ros2aria,fake_robot,backend,frontend}.pid; do
    [ -f "$f" ] || continue
    pid=$(cat "$f" 2>/dev/null || echo 0)
    if [ "$pid" -gt 0 ] && kill -0 "$pid" 2>/dev/null; then
        fail "$(basename "$f" .pid) already running (PID $pid) — run scripts/stop.sh"
    fi
    rm -f "$f"
done

# ROS env
if [ -z "${ROS_DISTRO:-}" ]; then
    say "sourcing /opt/ros/foxy/setup.bash"
    # shellcheck disable=SC1091
    source /opt/ros/foxy/setup.bash
fi
if [ -d "$ROOT/ros2_ws/install/fake_mobile_sim" ]; then
    # shellcheck disable=SC1091
    source "$ROOT/ros2_ws/install/setup.bash"
else
    say "fake_mobile_sim not built — colcon build"
    ( cd "$ROOT/ros2_ws" && colcon build --packages-select fake_mobile_sim --symlink-install ) \
        || fail "colcon build failed"
    # shellcheck disable=SC1091
    source "$ROOT/ros2_ws/install/setup.bash"
fi

if [ "$MODE" = "real" ] && [ ! -x "$ROOT/ros2_ws/install/ros2aria/lib/ros2aria/ros2aria_run" ]; then
    fail "ros2aria not built — run: cd $ROOT/ros2_ws && colcon build --packages-select ros2aria"
fi

ok "preflight passed"

# ── Launch ───────────────────────────────────────────────────────────────────

start_one() {
    local name="$1"; shift
    local logf="$RUN_DIR/$name.log"
    local pidf="$RUN_DIR/$name.pid"
    : > "$logf"
    say "launch $name"
    # setsid → child gets its own session/pgid; `kill -- -PID` works reliably
    setsid nohup "$@" >"$logf" 2>&1 &
    local pid=$!
    echo "$pid" > "$pidf"
    sleep 0.2
    if ! kill -0 "$pid" 2>/dev/null; then
        warn "$name died immediately — see $logf"
        tail -10 "$logf"
        return 1
    fi
}

# 1. fake_robot — only in fake mode
if [ "$MODE" = "fake" ]; then
    start_one fake_robot env PYTHONUNBUFFERED=1 \
        ros2 run fake_mobile_sim fake_robot \
        || fail "fake_robot launch failed"

    say "waiting for fake_robot to publish to /dev/video10..."
    DEADLINE=$(( $(date +%s) + 15 ))
    while true; do
        if grep -q "v4l2 sink active" "$RUN_DIR/fake_robot.log" 2>/dev/null; then
            ok "fake_robot streaming"
            break
        fi
        if [ $(date +%s) -ge $DEADLINE ]; then
            warn "timeout — last log lines:"
            tail -20 "$RUN_DIR/fake_robot.log"
            fail "fake_robot did not start streaming"
        fi
        sleep 0.3
    done
fi

# 1b. ros2aria — only in real mode (fake mode uses fake_robot's odom + cmd_vel sink)
if [ "$MODE" = "real" ]; then
    start_one ros2aria env PYTHONUNBUFFERED=1 \
        ros2 run ros2aria ros2aria_run --ros-args -p serial_port:="$SERIAL_PORT" \
        || fail "ros2aria launch failed"

    say "waiting for ros2aria to connect to P3DX..."
    DEADLINE=$(( $(date +%s) + 20 ))
    while true; do
        if grep -q "Setup complete" "$RUN_DIR/ros2aria.log" 2>/dev/null; then
            ok "ros2aria connected"
            break
        fi
        if grep -q "could not connect to robot" "$RUN_DIR/ros2aria.log" 2>/dev/null; then
            warn "ARIA connect failed — last log lines:"
            tail -20 "$RUN_DIR/ros2aria.log"
            fail "ros2aria could not connect (check P3DX power, $SERIAL_PORT)"
        fi
        if [ $(date +%s) -ge $DEADLINE ]; then
            warn "timeout — last log lines:"
            tail -20 "$RUN_DIR/ros2aria.log"
            fail "ros2aria did not finish setup"
        fi
        sleep 0.3
    done
fi

# 2. backend
# MALLOC_TRIM_THRESHOLD_=131072 makes glibc release freed heap to the OS at
# every ~128 KB of contiguous tail-free space. Default is 128 MB which keeps
# memory pinned even after Python frees it. Lower threshold = lower RSS.
# Read by glibc at process start; must be set in env, not Python.
start_one backend env \
    PYTHONUNBUFFERED=1 \
    MALLOC_TRIM_THRESHOLD_=131072 \
    MALLOC_MMAP_THRESHOLD_=131072 \
    VIDEO_DEVICE="$VIDEO_DEVICE" \
    VIDEO_WIDTH=640 VIDEO_HEIGHT=360 VIDEO_FPS=30 \
    python3 -m backend.main \
    || fail "backend launch failed"

# Wait for uvicorn ready
say "waiting for backend..."
DEADLINE=$(( $(date +%s) + 30 ))
while true; do
    if grep -q "Uvicorn running" "$RUN_DIR/backend.log" 2>/dev/null; then
        if curl -fsS --max-time 2 http://localhost:8080/health >/dev/null 2>&1; then
            ok "backend healthy"
            break
        fi
    fi
    if [ $(date +%s) -ge $DEADLINE ]; then
        warn "timeout — last log lines:"
        tail -20 "$RUN_DIR/backend.log"
        fail "backend did not become ready"
    fi
    sleep 0.3
done

# 3. frontend
( cd frontend && start_one frontend npm run dev ) \
    || fail "frontend launch failed"

# Wait for vite
say "waiting for vite..."
DEADLINE=$(( $(date +%s) + 30 ))
while true; do
    if grep -qE "ready in|Local:" "$RUN_DIR/frontend.log" 2>/dev/null; then
        ok "vite ready"
        break
    fi
    if [ $(date +%s) -ge $DEADLINE ]; then
        warn "timeout — last log lines:"
        tail -20 "$RUN_DIR/frontend.log"
        fail "vite did not become ready"
    fi
    sleep 0.3
done

# ── Summary ──────────────────────────────────────────────────────────────────

LAN_IP=$(hostname -I | awk '{print $1}')

cat <<EOF

  ╭─────────────────────────────────────────────╮
  │  mobile_ws is up                            │
  │                                             │
  │  Open in browser:                           │
  │    http://${LAN_IP}:5173                    │
  │                                             │
  │  Diagnostics:                               │
  │    curl http://${LAN_IP}:8080/api/state     │
  │                                             │
  │  Stop everything:                           │
  │    scripts/stop.sh                          │
  ╰─────────────────────────────────────────────╯

EOF
