#!/usr/bin/env bash
# Dev runner: backend on :8080, frontend dev server on :5173 with WS+HTTP proxy.
# Requires: python deps installed, frontend npm installed, ROS2 env sourced if using rclpy.

set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

backend() {
  cd "$ROOT"
  exec python -m backend.main
}

frontend() {
  cd "$ROOT/frontend"
  exec npm run dev
}

if [[ "${1:-}" == "backend" ]]; then backend; fi
if [[ "${1:-}" == "frontend" ]]; then frontend; fi

echo "starting backend + frontend..."
( backend ) &
BPID=$!
( frontend ) &
FPID=$!
trap 'kill $BPID $FPID 2>/dev/null || true' EXIT
wait $BPID $FPID
