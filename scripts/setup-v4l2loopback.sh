#!/usr/bin/env bash
# Idempotent setup for the v4l2loopback fake camera device.
# Re-run anytime — no harm done if everything is already in place.

set -e

DKMSCONF=/var/lib/dkms/v4l2loopback/0.12.3/source/dkms.conf
MODULES_LOAD=/etc/modules-load.d/v4l2loopback.conf
MODPROBE_OPTS=/etc/modprobe.d/v4l2loopback.conf

say() { printf "\033[1;34m[v4l2lo]\033[0m %s\n" "$*"; }
ok()  { printf "\033[1;32m[ok]\033[0m %s\n" "$*"; }
warn(){ printf "\033[1;33m[warn]\033[0m %s\n" "$*"; }

# 1. Package install (idempotent)
if ! dpkg -s v4l2loopback-dkms >/dev/null 2>&1; then
    say "installing v4l2loopback-dkms + utils"
    sudo apt-get install -y v4l2loopback-dkms v4l2loopback-utils v4l-utils
fi

# 2. Pin DKMS to 4.9-tegra so it doesn't try other kernels
if [ -f "$DKMSCONF" ] && ! grep -q BUILD_EXCLUSIVE_KERNEL "$DKMSCONF"; then
    say "pinning DKMS to 4.9-tegra kernels"
    echo 'BUILD_EXCLUSIVE_KERNEL="^4\.9\..*-tegra$"' | sudo tee -a "$DKMSCONF" >/dev/null
    sudo dpkg --configure v4l2loopback-dkms || true
fi

# 3. Persist module + options
if [ ! -f "$MODULES_LOAD" ]; then
    say "persisting modules-load.d entry"
    echo "v4l2loopback" | sudo tee "$MODULES_LOAD" >/dev/null
fi
if [ ! -f "$MODPROBE_OPTS" ]; then
    say "persisting modprobe.d options"
    sudo tee "$MODPROBE_OPTS" >/dev/null <<'EOF'
# exclusive_caps=1 lets producer (write) and consumer (read) coexist cleanly
options v4l2loopback video_nr=10 card_label=FakeCamera exclusive_caps=1 max_buffers=4
EOF
fi

# 4. Load (idempotent — modprobe is fine if already loaded)
if ! lsmod | grep -q '^v4l2loopback'; then
    say "loading v4l2loopback module"
    sudo modprobe v4l2loopback
fi

# 5. Verify the device is alive
if [ ! -e /dev/video10 ]; then
    warn "/dev/video10 missing — is the module loaded?"
    exit 1
fi
LABEL=$(v4l2-ctl --device=/dev/video10 --info 2>/dev/null | awk -F': ' '/Card type/ {print $2}')
ok "/dev/video10 ready  (Card: ${LABEL:-?})"
