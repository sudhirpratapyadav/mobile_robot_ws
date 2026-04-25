#!/usr/bin/env bash
# One-shot latency tuning for Jetson Nano. Run with sudo.
# Persist the FTDI fix with scripts/install-udev-rules.sh.

set -e

echo "[tune] nvpmodel MAXN"
sudo nvpmodel -m 0 || true
echo "[tune] jetson_clocks (lock clocks)"
sudo jetson_clocks || true

echo "[tune] FTDI latency_timer=1 on all USB-serial devices"
for dev in /sys/bus/usb-serial/devices/ttyUSB*/latency_timer; do
  [ -e "$dev" ] && echo 1 | sudo tee "$dev" >/dev/null && echo "  set $dev"
done

echo "[tune] low_latency on /dev/ttyUSB*"
for tty in /dev/ttyUSB*; do
  [ -e "$tty" ] && sudo setserial "$tty" low_latency && echo "  set $tty"
done

echo "[tune] sysctl socket buffers"
sudo sysctl -w net.core.rmem_max=8388608
sudo sysctl -w net.core.wmem_max=8388608
sudo sysctl -w net.core.netdev_max_backlog=5000

echo "[tune] wifi power_save off (if wlan0)"
sudo iw dev wlan0 set power_save off 2>/dev/null || true

echo "[tune] done."
