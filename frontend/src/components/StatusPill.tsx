import type { PeerState } from "../hooks/usePeer";
import type { WsState } from "../hooks/useWS";
import { FullscreenButton } from "./FullscreenButton";

const cls = (s: string): string => {
  if (s === "connected") return "ok";
  if (s === "connecting") return "wait";
  return "bad";
};

type Props = {
  peerState: PeerState;
  wsState: WsState;
  videoFps: number;
  rttMs: number | null;
};

function rttClass(ms: number | null): string {
  if (ms == null) return "value";
  if (ms < 60) return "value rtt-good";
  if (ms < 150) return "value rtt-ok";
  return "value rtt-bad";
}

export function StatusPill({ peerState, wsState, videoFps, rttMs }: Props) {
  return (
    <div className="panel status-pill">
      <div className="status-row">
        <span className="status-item" title={`WebRTC: ${peerState}`}>
          <span className={`dot ${cls(peerState)}`} />
          <span className="label">RTC</span>
        </span>
        <span className="status-item" title={`WebSocket: ${wsState}`}>
          <span className={`dot ${cls(wsState)}`} />
          <span className="label">WS</span>
        </span>
        <span className="status-item" title="Inbound video frames per second">
          <span className="label">FPS</span>
          <span className="value">{videoFps.toFixed(0)}</span>
        </span>
        <span className="status-item" title="Cmd_vel round-trip time (browser → backend → browser)">
          <span className="label">RTT</span>
          <span className={rttClass(rttMs)}>
            {rttMs == null ? "—" : `${rttMs.toFixed(0)}ms`}
          </span>
        </span>
        <FullscreenButton />
      </div>
    </div>
  );
}
