/**
 * Fixed-rate cmd_vel sender.
 *
 * - 20 Hz (50 ms) setInterval, NOT requestAnimationFrame (rAF pauses in
 *   background tabs; we need the deadman to reset reliably).
 * - One ArrayBuffer allocated once, reused every tick. V8 won't deopt us.
 * - 20-byte packet, little-endian. Layout mirrors backend/webrtc/control.py.
 */

export type CmdVelState = { linear: number; angular: number };

const PACKET_SIZE = 20;
const RATE_HZ = 20;

export function startCmdVelSender(
  channel: RTCDataChannel,
  state: { current: CmdVelState }
): () => void {
  const buf = new ArrayBuffer(PACKET_SIZE);
  const view = new DataView(buf);
  let seq = 0;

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

  const id = window.setInterval(tick, 1000 / RATE_HZ);
  return () => window.clearInterval(id);
}
