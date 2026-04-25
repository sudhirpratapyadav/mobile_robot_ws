#!/usr/bin/env bash
# Read /dev/video10 (or whatever VIDEO_DEVICE is set to) for ~5 seconds and
# save 3 artifacts so we can check whether the game side is producing valid frames:
#
#   /tmp/v4l2_test.mp4   — H.264 muxed video (open in any player)
#   /tmp/v4l2_test.jpg   — single decoded JPEG frame (verifies the bytes decode)
#   /tmp/v4l2_test.yuv   — raw YUYV (proves the device is delivering the format)
#
# This bypasses the entire backend / aiortc / browser stack. If these files
# look right, the game side is innocent and the bug is downstream.

set -e
DEVICE=${VIDEO_DEVICE:-/dev/video10}
W=${WIDTH:-640}
H=${HEIGHT:-360}
FPS=${FPS:-30}
SECS=${SECS:-5}

OUT_DIR=/tmp
MP4=$OUT_DIR/v4l2_test.mp4
JPG=$OUT_DIR/v4l2_test.jpg
YUV=$OUT_DIR/v4l2_test.yuv
LOG=$OUT_DIR/v4l2_test.log

say()  { printf "\033[1;34m[v4l2-test]\033[0m %s\n" "$*"; }
ok()   { printf "\033[1;32m[ok]\033[0m %s\n" "$*"; }
fail() { printf "\033[1;31m[fail]\033[0m %s\n" "$*"; }

rm -f "$MP4" "$JPG" "$YUV" "$LOG"

# 1. Pre-check
if [ ! -e "$DEVICE" ]; then
    fail "$DEVICE does not exist"
    exit 1
fi
HOLDER=$(fuser "$DEVICE" 2>/dev/null || true)
if [ -z "$HOLDER" ]; then
    fail "$DEVICE has NO writer attached — start fake_robot first"
    exit 2
fi
say "device $DEVICE held by PID(s):$HOLDER (this is the game producer)"

say "device format:"
v4l2-ctl --device="$DEVICE" --get-fmt-video 2>&1 | head -8 | sed 's/^/    /'

# 2. Single JPEG snapshot (1 frame) — proves bytes decode
say "snapshot 1 frame → $JPG"
gst-launch-1.0 -q v4l2src device="$DEVICE" num-buffers=1 \
    ! "video/x-raw,format=YUY2,width=$W,height=$H,framerate=$FPS/1" \
    ! videoconvert ! jpegenc ! filesink location="$JPG" >>"$LOG" 2>&1 \
    && ok "wrote $JPG ($(stat -c%s "$JPG") bytes)" \
    || fail "snapshot failed (see $LOG)"

# 3. Raw YUYV dump (small chunk — proves the device delivers the stream)
say "dump $SECS s of raw YUYV → $YUV"
NB=$(( FPS * SECS ))
gst-launch-1.0 -q v4l2src device="$DEVICE" num-buffers=$NB \
    ! "video/x-raw,format=YUY2,width=$W,height=$H,framerate=$FPS/1" \
    ! filesink location="$YUV" >>"$LOG" 2>&1 \
    && ok "wrote $YUV ($(stat -c%s "$YUV") bytes; expected ~$(( W * H * 2 * NB )))" \
    || fail "raw dump failed (see $LOG)"

# 4. NVENC-encoded MP4 — proves the game side AND nvv4l2h264enc work end-to-end
say "encode $SECS s through NVENC → $MP4"
gst-launch-1.0 -q v4l2src device="$DEVICE" io-mode=2 num-buffers=$NB \
    ! "video/x-raw,format=YUY2,width=$W,height=$H,framerate=$FPS/1" \
    ! videoconvert ! video/x-raw,format=I420 \
    ! nvvidconv ! "video/x-raw(memory:NVMM),format=NV12" \
    ! nvv4l2h264enc bitrate=2000000 insert-sps-pps=true iframeinterval=$FPS preset-level=1 profile=0 \
    ! h264parse config-interval=-1 \
    ! mp4mux ! filesink location="$MP4" >>"$LOG" 2>&1 \
    && ok "wrote $MP4 ($(stat -c%s "$MP4") bytes)" \
    || fail "NVENC encode failed (see $LOG)"

echo
say "summary"
ls -la "$JPG" "$YUV" "$MP4" 2>&1 | sed 's/^/    /'
echo
say "open the MP4 in a player to verify the game render is correct:"
echo "    scp jetson@$(hostname -I | awk '{print $1}'):$MP4 ."
echo "    # then double-click v4l2_test.mp4"
echo
say "or view the JPEG frame quickly:"
echo "    scp jetson@$(hostname -I | awk '{print $1}'):$JPG ."
