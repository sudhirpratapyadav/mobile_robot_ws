#!/usr/bin/env bash
# Persist FTDI latency_timer=1 across reboots via udev.

set -e

RULE=/etc/udev/rules.d/99-ftdi-latency.rules
cat <<'EOF' | sudo tee "$RULE" >/dev/null
ACTION=="add", SUBSYSTEM=="usb-serial", DRIVERS=="ftdi_sio", ATTR{latency_timer}="1"
EOF

sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=usb-serial
echo "installed $RULE"
