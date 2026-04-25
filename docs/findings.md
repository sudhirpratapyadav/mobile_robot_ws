# Findings & Debugging Notes

Running log of non-obvious bugs, root causes, and the fix actually used.
Add new entries at the top.

---

## 2026-04-25 — WebRTC black screen with NVENC pre-encoded H.264

### Symptom
Browser opens `http://<jetson>:5173`, signaling completes (`peer state → connected`, `cmdvel datachannel open`), but the `<video>` element stays black. Cmd_vel works, telemetry works — only video is gone.

### Root causes (chained)
Three bugs stacked, fixing one revealed the next:

1. **SDP advertised VP8 first.** Backend `addTrack(NvEncH264Track)` produced a peer connection answer with codec list `[VP8, rtx, H264-baseline, rtx, H264-mainline, rtx]`. Browser picked VP8 (first listed) and tried to decode our H.264 bytes as VP8. Silent decode failure → black.
   - **Workaround attempted:** `transceiver.setCodecPreferences()` filtered to H.264 only.

2. **Mid-stream peers had no parameter sets.** With `h264parse config-interval=-1`, SPS+PPS are inserted **only at IDR boundaries**. Inspection showed NVENC's `iframeinterval=30` setting wasn't being honored — we observed 30+ consecutive frames labeled `P` after the first IDR. A peer joining anytime after frame 0 saw only P-slices forever and the decoder errored with `non-existing PPS 0 referenced` / `decode_slice_header error` on every frame.
   - **Workaround attempted:** cache SPS/PPS in the track, prepend to every AU we emit; also drop `iframeinterval=10`.

3. **`track.recv()` not called by aiortc** on the pre-encoded path. Even after the above two fixes, the track's `recv()` instrumentation never logged anything when a peer connected. aiortc's `RTCRtpSender._run_rtp` apparently never engaged for our pre-encoded `av.Packet`-returning track. Not fully diagnosed — possible API mismatch, possible interaction with `setCodecPreferences`.

### Fix that actually shipped
**Stopped pre-encoding entirely.** Replaced `NvEncH264Track` with `V4L2VideoTrack`:
- Opens `/dev/video10` via `av.open(device, format="v4l2", options={...})` (PyAV's libavformat v4l2 input)
- Returns plain `av.VideoFrame` (raw YUV420p)
- aiortc handles its own H.264 software encoding, codec negotiation, SPS/PPS, keyframe cadence

Trade: ~25% CPU at 320×240@15 on Jetson Nano (vs ~0% with NVENC). Acceptable for v1; blocks 1080p.

### Pipeline knob change required
v4l2loopback module options updated to allow multiple consumers:
```
options v4l2loopback video_nr=10 card_label=FakeCamera max_buffers=4 max_openers=4
```
(Removed `exclusive_caps=1`, which caused `not-negotiated` errors when the
backend reader and a debug `gst-launch` both tried to attach.)

### Diagnostic that nailed it
`scripts/test-v4l2-record.sh` reads from the v4l2 device and writes:
- `/tmp/v4l2_test.jpg` — single decoded frame
- `/tmp/v4l2_test.yuv` — raw YUYV bytes
- `/tmp/v4l2_test.mp4` — H.264 muxed via the same NVENC pipeline as the backend

When the JPEG showed the correct game POV but the browser stayed black, we knew the game side was innocent and the bug had to be in `backend → aiortc → browser`. From there: dump SDP (caught the VP8 ordering), then dump NAL types per AU (caught the missing IDRs).

### Path back to NVENC (deferred to v2)
Two cleaner options if/when CPU becomes a constraint:
1. **`webrtcbin`** (GStreamer's native WebRTC element) instead of aiortc — accepts `nvv4l2h264enc` directly, handles SDP negotiation and parameter sets correctly.
2. **gst-launch in a sub-process + shm**, aiortc reads bytes from shared memory. Avoids the aiortc python-API edge cases on the pre-encoded path.

### Files touched in the fix
- `backend/video/track.py` — rewritten as `V4L2VideoTrack`
- `backend/webrtc/peer.py` — removed `setCodecPreferences` and `gst_pipeline.start()`
- `backend/video/pipeline.py` — no longer used by peer.py (kept in tree for v2)
- `scripts/setup-v4l2loopback.sh` — drop `exclusive_caps=1`
- `scripts/test-v4l2-record.sh` — new diagnostic
