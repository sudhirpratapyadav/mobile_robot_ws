import { useEffect, useRef } from "react";
import { VideoPanel } from "./components/VideoPanel";
import { StatusPill } from "./components/StatusPill";
import { TelemetryHUD } from "./components/TelemetryHUD";
import { Joystick } from "./components/Joystick";
import { KeyboardDrive } from "./components/KeyboardDrive";
import { KeyHints } from "./components/KeyHints";
import { usePeer } from "./hooks/usePeer";
import { useWS } from "./hooks/useWS";
import { useGamepad } from "./hooks/useGamepad";
import { autoFullscreenOnFirstGesture } from "./hooks/useFullscreen";
import type { CmdVelState } from "./rtc/cmdvel";

export default function App() {
  const driveRef = useRef<CmdVelState>({ linear: 0, angular: 0 });

  const { videoStream, peerState, videoFps, rttMs } = usePeer(driveRef);
  const { telemetry, wsState } = useWS();
  useGamepad(driveRef);

  // On the first user gesture (joystick touch, keypress, click) attempt to
  // go fullscreen automatically. Browsers require a gesture; we hook into
  // the first one so the user doesn't have to find a button.
  useEffect(() => {
    autoFullscreenOnFirstGesture();
  }, []);

  return (
    <div className="fpv-root">
      <VideoPanel stream={videoStream} />

      {/* Vignette + scanline tint for FPV feel */}
      <div className="fpv-vignette" aria-hidden />

      {/* Top-left: connection status */}
      <div className="hud hud-tl">
        <StatusPill peerState={peerState} wsState={wsState} videoFps={videoFps} rttMs={rttMs} />
      </div>

      {/* Top-right: telemetry */}
      <div className="hud hud-tr">
        <TelemetryHUD telemetry={telemetry} driveRef={driveRef} />
      </div>

      {/* Bottom-center: WASD hints (PC) */}
      <div className="hud hud-bc">
        <KeyHints driveRef={driveRef} />
      </div>

      {/* Bottom-right: joystick (mobile + PC) */}
      <div className="hud hud-br">
        <Joystick driveRef={driveRef} />
      </div>

      <KeyboardDrive driveRef={driveRef} />
    </div>
  );
}
