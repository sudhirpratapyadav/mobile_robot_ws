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
};

export function StatusPill({ peerState, wsState, videoFps }: Props) {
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
        <span className="status-item">
          <span className="label">FPS</span>
          <span className="value">{videoFps.toFixed(0)}</span>
        </span>
        <FullscreenButton />
      </div>
    </div>
  );
}
