#!/usr/bin/env bash
# Convenience wrapper: start the stack in fake mode (fake_mobile_sim → /dev/video10).
# Equivalent to: MODE=fake scripts/start.sh
exec env MODE=fake "$(dirname "$0")/start.sh" "$@"
