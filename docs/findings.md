# Findings & Debugging Notes

Running log of non-obvious bugs, root causes, and the fix actually used.
Add new entries at the top.

---

## 2026-04-25 — Cloudflare Tunnel: stuck "Degraded", silent revoked token

### Symptom
Set up a named Cloudflare Tunnel (`mobile_robot`) for hostname
`navigation.lsquarelabs.com` via `sudo cloudflared service install <token>`.
Service was active but flapping with the following pattern in journalctl:

```
INF Tunnel connection curve preferences: ...
ERR failed to run the datagram handler error="context canceled"
WRN failed to serve tunnel connection error="control stream encountered a failure while serving"
INF Retrying connection in up to 8s
```

The Zero Trust dashboard reported tunnel **status: Degraded**. Public URL
returned 502 (via `--resolve` bypass) or unreachable (via DNS). Quick
Tunnel (`cloudflared tunnel --url ...`) on the same Wi-Fi worked fine —
which proved network and cloudflared binary are both healthy.

### Diagnostic dead-ends
- ICMP/UDP ping to Cloudflare edge IPs: **0% packet loss, 35 ms RTT** ✓
- `nc -uvz 198.41.192.77 7844`: **succeeds** (QUIC port reachable) ✓
- `dig` to `bart.ns.cloudflare.com` for the tunnel hostname: **NXDOMAIN**,
  even though the dashboard showed a Tunnel-type record
- Forced `--protocol http2` via systemd drop-in: cloudflared exited
  status=0 immediately, systemd timed out — went nowhere

The `control stream encountered a failure` happens AFTER a successful
QUIC handshake, so it's not a network/MTU issue. The connection registers
("Registered tunnel connection") and is then dropped from the upstream side.

### Root cause
**Tunnel token was revoked** (or the install was bound to a different/
disabled tunnel state). Each connection successfully completed the QUIC
handshake but Cloudflare's edge immediately closed the control stream
when it failed to validate the token's authority over the tunnel.

The user identified this from the symptom: Quick Tunnel works, named
tunnel doesn't = it's a credential issue, not a transport one.

### Fix
1. Rotate the token in **Zero Trust → Networks → Tunnels → mobile_robot
   → Configure → "Refresh token"** (or **Install Connector**, copy a
   fresh token).
2. Replace the systemd service:
   ```bash
   sudo systemctl stop cloudflared
   sudo cloudflared service uninstall
   sudo cloudflared service install <NEW_TOKEN>
   ```
3. Verify clean registration:
   ```bash
   sudo journalctl -u cloudflared --since "30 sec ago" | grep -E "Registered|control stream"
   # Expect ~4 "Registered tunnel connection" lines, 0 "control stream" errors.
   ```

### Independent issue: DNS migration from Hostinger
Domain `lsquarelabs.com` was on Hostinger's parking nameservers
(`ns1/ns2.dns-parking.com`). When Cloudflare's tunnel public-hostname
flow tried to auto-create the DNS record, the zone was on a foreign DNS
provider, so no record was actually published. Symptoms:
- Cloudflare dashboard showed the Tunnel-type record
- `bart.ns.cloudflare.com` returned NXDOMAIN
- Public resolvers returned NXDOMAIN

Two fixes (we used both):
1. **Move nameservers to Cloudflare** — at Hostinger, change NS to
   `bart.ns.cloudflare.com` + `daphne.ns.cloudflare.com`. Propagation
   typically 5 min – 2 hours.
2. **Add a CNAME manually as backup** — in CF DNS, add:
   ```
   Type:   CNAME
   Name:   navigation
   Target: <tunnel-uuid>.cfargotunnel.com
   Proxy:  ON (orange cloud)
   ```
   The tunnel UUID is the second segment of the base64-decoded tunnel
   token (decode with `echo "$TOKEN" | base64 -d | python3 -c "import sys,json; print(json.load(sys.stdin)['t'])"`).

### Cloudflare gotchas worth remembering
- **Public Hostname's "Service" field**: pick `HTTP` (not HTTPS) when the
  origin is a plain-HTTP dev server (vite, FastAPI without TLS). Cloudflare
  terminates TLS at the edge; the agent → origin hop is plain HTTP over
  loopback. Choosing HTTPS would make cloudflared try a TLS handshake
  against vite, which fails.
- **Two places to edit settings, easily confused**:
  - DNS record → in **Cloudflare → DNS → Records**
  - Tunnel ingress (port + service type) → in **Zero Trust → Networks →
    Tunnels → \<your tunnel\> → Public Hostnames** tab
  Updating one does not update the other. We hit a port typo (5193 vs 5173)
  that took two edits to fix.
- **Tunnel tokens are sensitive credentials.** Don't paste them in chat,
  issues, or screenshots. Rotate via dashboard if exposed.

### Files touched
- `scripts/start.sh` — removed cloudflared from preflight (systemd owns it)
- `scripts/stop.sh` — removed cloudflared from sweep (systemd owns it)

---

## 2026-04-25 — Multi-peer V4L2: `Bad file descriptor` on second peer

### Symptom
First WebRTC peer connects → video plays. Second peer connects → both
peers go black. Backend log shows `recv #N` lines stop, then:
```
[video4linux2,v4l2 @ 0x...] Some buffers are still owned by the caller on close.
ioctl(VIDIOC_QBUF): Bad file descriptor
```

### Root cause
**Linux v4l2 allows exactly one capturer per device.** The original
`V4L2VideoTrack` was per-peer; each peer opened its own PyAV `av.open()`
on `/dev/video2`. The second open succeeded (kernel returned a new fd)
but kernel buffer ownership ended up shared, so when the first track
closed (peer disconnect), the second track's QBUF on the now-stale
buffer ring failed.

### Fix
**Singleton capture, per-peer fan-out.** New design in `backend/video/track.py`:

- `V4L2Capture` — **process-wide singleton**. Owns one PyAV
  `InputContainer`. Reads frames in a daemon thread, broadcasts to
  subscribers via per-peer `asyncio.Queue` (drop-old).
- `V4L2VideoTrack` — **per-peer track**. Subscribes to the singleton on
  first `recv()`, unsubscribes on `stop()`.
- **Linger**: when the last subscriber unsubscribes, the capture stays
  open for `LINGER_SECONDS=30` so we don't open/close the device on
  every browser reconnect.
- **Auto-recovery**: capture loop catches exceptions, closes container,
  retries open with backoff. Survives RealSense USB unplug/replug.

### Bonus: diagnostics
Exposed via `/api/state`:
```json
"video": {
  "device": "/dev/video2",
  "capture": {
    "open": true,
    "subscribers": 1,
    "frames_in": 433,
    "thread_alive": true
  }
}
```

### Files touched
- `backend/video/track.py` — rewritten with `V4L2Capture` singleton
- `backend/webrtc/peer.py` — passes device/dims to track; on shutdown
  calls `V4L2Capture.reset()`
- `backend/app.py` — `/api/state` includes capture stats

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
