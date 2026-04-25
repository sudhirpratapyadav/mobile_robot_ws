/**
 * Fixed-rate cmd_vel sender + RTT echo receiver.
 *
 * Send: 20-byte packet at 20 Hz (NOT rAF — rAF pauses in background tabs).
 *       One ArrayBuffer allocated once, reused.
 *
 * Recv: server echoes the same 20 bytes back. We extract client_ts and
 *       compute RTT = performance.now() - client_ts. Smoothed via EMA so
 *       the HUD doesn't flicker.
 */

export type CmdVelState = { linear: number; angular: number };

const PACKET_SIZE = 20;
const RATE_HZ = 20;
const RTT_EMA_ALPHA = 0.25;  // smoothing factor

export type CmdVelOptions = {
  /** Called whenever a new RTT sample is received (ms). */
  onRtt?: (rttMs: number) => void;
};

export function startCmdVelSender(
  channel: RTCDataChannel,
  state: { current: CmdVelState },
  opts: CmdVelOptions = {}
): () => void {
  const buf = new ArrayBuffer(PACKET_SIZE);
  const view = new DataView(buf);
  let seq = 0;
  let rttEma: number | null = null;

  const tick = () => {
    if (channel.readyState !== "open") return;
    const { linear, angular } = state.current;
    view.setUint32(0, seq++, true);
    view.setFloat64(4, performance.now(), true);
    view.setFloat32(12, linear, true);
    view.setFloat32(16, angular, true);
    try {
      channel.send(buf);
    } catch {
      // DC may close between readyState check and send — ignore.
    }
  };

  // Echo handler: parse client_ts and compute RTT.
  const onMessage = (ev: MessageEvent) => {
    const data = ev.data;
    let ab: ArrayBuffer | null = null;
    if (data instanceof ArrayBuffer) {
      ab = data;
    } else if (data instanceof Blob) {
      // Blobs require async — drop these (browsers usually deliver ArrayBuffer
      // when binaryType is set; we set it just in case).
      return;
    }
    if (!ab || ab.byteLength !== PACKET_SIZE) return;
    const v = new DataView(ab);
    const clientTs = v.getFloat64(4, true);
    const rtt = performance.now() - clientTs;
    if (rtt < 0 || rtt > 5000) return; // sanity
    rttEma = rttEma == null ? rtt : rttEma + RTT_EMA_ALPHA * (rtt - rttEma);
    opts.onRtt?.(rttEma);
  };

  channel.binaryType = "arraybuffer";
  channel.addEventListener("message", onMessage);

  const id = window.setInterval(tick, 1000 / RATE_HZ);
  return () => {
    window.clearInterval(id);
    channel.removeEventListener("message", onMessage);
  };
}
