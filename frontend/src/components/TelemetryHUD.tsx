import type { Telemetry } from "../hooks/useWS";
import type { CmdVelState } from "../rtc/cmdvel";
import { useEffect, useState } from "react";

type Props = {
  telemetry: Telemetry;
  driveRef: React.MutableRefObject<CmdVelState>;
};

function batClass(pct: number): string {
  if (pct < 15) return "bat bat-crit";
  if (pct < 30) return "bat bat-low";
  return "bat";
}

export function TelemetryHUD({ telemetry, driveRef }: Props) {
  // Re-render at 5 Hz for live drive readout (driveRef mutates outside React)
  const [, tick] = useState(0);
  useEffect(() => {
    const id = window.setInterval(() => tick((n) => n + 1), 200);
    return () => window.clearInterval(id);
  }, []);

  const bRaw = telemetry.battery?.percentage;
  const pct =
    bRaw == null ? null : bRaw <= 1 ? bRaw * 100 : bRaw;
  const charging = telemetry.battery?.charging;

  const pose = telemetry.pose;
  const lin = driveRef.current.linear;
  const ang = driveRef.current.angular;

  return (
    <div className="panel telemetry">
      {pct != null && (
        <div className="row">
          <span className="label">Bat</span>
          <span className={batClass(pct)}>
            <span className="bat-cell">
              <span
                className="bat-fill"
                style={{ transform: `scaleX(${Math.max(0, Math.min(1, pct / 100))})` }}
              />
            </span>
            <span className="value">
              {pct.toFixed(0)}%{charging ? " ⚡" : ""}
            </span>
          </span>
        </div>
      )}
      <div className="row">
        <span className="label">Lin</span>
        <span className="value">{lin.toFixed(2)} m/s</span>
      </div>
      <div className="row">
        <span className="label">Ang</span>
        <span className="value">{ang.toFixed(2)} rad/s</span>
      </div>
      {pose && (
        <div className="row">
          <span className="label">XY</span>
          <span className="value">
            {pose.x.toFixed(1)} {pose.y.toFixed(1)}
          </span>
        </div>
      )}
    </div>
  );
}
