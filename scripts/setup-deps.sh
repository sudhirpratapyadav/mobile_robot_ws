#!/usr/bin/env bash
# One-shot dependency installer for mobile_ws on Jetson Nano (L4T / Ubuntu 18.04).
#
# Idempotent: safe to re-run. Skips work that's already done.
#
# Installs:
#   1. apt system deps (gstreamer, gi, build deps for aiortc + librealsense)
#   2. python deps from backend/requirements.txt
#   3. frontend node modules
#   4. ROS2 build of fake_mobile_sim (if rclpy is sourced)
#
# Run as your normal user — sudo is invoked only where needed.

set -e

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

say() { printf "\033[1;34m[deps]\033[0m %s\n" "$*"; }
warn() { printf "\033[1;33m[warn]\033[0m %s\n" "$*"; }
ok() { printf "\033[1;32m[ok]\033[0m %s\n" "$*"; }

# ── 1. apt system deps ────────────────────────────────────────────────────────
say "installing apt deps (gstreamer, PyGObject, aiortc build deps)"
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
    python3-pip python3-dev python3-gi python3-gst-1.0 \
    gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 \
    gstreamer1.0-tools \
    gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
    gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly \
    gstreamer1.0-libav \
    libsrtp2-dev libopus-dev libvpx-dev libffi-dev libssl-dev \
    libavdevice-dev libavfilter-dev libavformat-dev libavcodec-dev \
    libswresample-dev libswscale-dev \
    pkg-config build-essential \
    setserial usbutils
ok "apt deps installed"

# Verify the NVENC GStreamer element is present (Jetson L4T should ship it)
if gst-inspect-1.0 nvv4l2h264enc >/dev/null 2>&1; then
    ok "nvv4l2h264enc found (NVENC available)"
else
    warn "nvv4l2h264enc NOT found — NVENC will fail. Check L4T multimedia API install."
fi

# ── 2. python deps ────────────────────────────────────────────────────────────
say "installing python deps from backend/requirements.txt"
# pyrealsense2 from pip can be flaky on ARM64; if missing we don't fail the script
python3 -m pip install --user --upgrade pip
python3 -m pip install --user -r backend/requirements.txt || {
    warn "pip install hit an error (often pyrealsense2 on ARM64). Retrying without it."
    grep -v '^pyrealsense2' backend/requirements.txt > /tmp/req-no-rs.txt
    python3 -m pip install --user -r /tmp/req-no-rs.txt
    warn "pyrealsense2 skipped — install librealsense from NVIDIA's L4T script if you need the real camera."
    warn "  for fake-camera testing (VIDEO_SOURCE=ros) it is NOT required."
}
ok "python deps installed"

# Sanity: aiortc + av + gi import
python3 - <<'PY' || warn "one or more python imports failed — check pip output above"
import importlib, sys
for m in ("aiortc", "av", "gi", "fastapi", "uvicorn", "uvloop"):
    try:
        importlib.import_module(m)
        print(f"  ok: {m}")
    except Exception as e:
        print(f"  FAIL: {m}: {e}", file=sys.stderr)
PY

# ── 3. frontend ───────────────────────────────────────────────────────────────
if command -v npm >/dev/null 2>&1; then
    say "installing frontend node modules"
    ( cd frontend && npm install )
    ok "frontend deps installed"
else
    warn "npm not found — install Node.js to build the frontend (e.g. via nvm)."
fi

# ── 4. ROS2 fake_mobile_sim build ─────────────────────────────────────────────
if [ -n "${ROS_DISTRO:-}" ] && command -v colcon >/dev/null 2>&1; then
    say "building fake_mobile_sim (ROS2 ${ROS_DISTRO})"
    ( cd ros2_ws && colcon build --packages-select fake_mobile_sim --symlink-install )
    ok "fake_mobile_sim built"
    echo
    echo "  source it with:"
    echo "    source $ROOT/ros2_ws/install/setup.bash"
else
    warn "ROS2 not sourced (no ROS_DISTRO/colcon). Skipping fake_mobile_sim build."
    warn "  source /opt/ros/foxy/setup.bash, then re-run this script (or just the colcon line)."
fi

echo
ok "all done. Next steps:"
echo "  1. sudo scripts/tune-jetson.sh"
echo "  2. sudo scripts/install-udev-rules.sh"
echo "  3. scripts/run-dev.sh   (or the 4-terminal test loop in README.md)"
