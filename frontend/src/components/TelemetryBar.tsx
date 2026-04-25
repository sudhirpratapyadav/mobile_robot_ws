import type { Telemetry, WsState } from "../hooks/useWS";
import type { PeerState } from "../hooks/usePeer";

type Props = {
  telemetry: Telemetry;
  peerState: PeerState;
  wsState: WsState;
};

const dotColor: Record<string, string> = {
  connected: "#4ade80",
  connecting: "#facc15",
  disconnected: "#f87171",
  error: "#f87171",
};

export function TelemetryBar({ telemetry, peerState, wsState }: Props) {
  const battery = telemetry.battery;
  const pct = battery?.percentage;
  const pose = telemetry.pose;

  return (
    <div
      style={{
        pointerEvents: "auto",
        background: "rgba(0,0,0,0.55)",
        padding: "8px 14px",
        borderRadius: 10,
        fontSize: 13,
        display: "flex",
        gap: 18,
        alignItems: "center",
      }}
    >
      <Indicator label="rtc" color={dotColor[peerState]} />
      <Indicator label="ws" color={dotColor[wsState]} />
      {pct != null && <span>bat {(pct * (pct <= 1 ? 100 : 1)).toFixed(0)}%</span>}
      {pose && (
        <span style={{ opacity: 0.8 }}>
          x {pose.x.toFixed(2)} y {pose.y.toFixed(2)}
        </span>
      )}
    </div>
  );
}

function Indicator({ label, color }: { label: string; color: string }) {
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
      <span
        style={{
          width: 8,
          height: 8,
          borderRadius: "50%",
          background: color,
          display: "inline-block",
        }}
      />
      {label}
    </span>
  );
}
