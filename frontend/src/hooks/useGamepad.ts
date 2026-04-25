import { useEffect } from "react";
import type { CmdVelState } from "../rtc/cmdvel";

const MAX_LINEAR = 0.6;
const MAX_ANGULAR = 1.2;
const DEADZONE = 0.08;

function applyDeadzone(v: number): number {
  return Math.abs(v) < DEADZONE ? 0 : v;
}

export function useGamepad(driveRef: React.MutableRefObject<CmdVelState>) {
  useEffect(() => {
    let running = true;

    const poll = () => {
      if (!running) return;
      const pads = navigator.getGamepads?.() ?? [];
      const pad = pads.find((p) => p);
      if (pad) {
        // Standard mapping: axis 1 = left-Y (forward), axis 2 = right-X (turn)
        const forward = -applyDeadzone(pad.axes[1] ?? 0);
        const turn = -applyDeadzone(pad.axes[2] ?? pad.axes[0] ?? 0);
        driveRef.current = {
          linear: forward * MAX_LINEAR,
          angular: turn * MAX_ANGULAR,
        };
      }
      requestAnimationFrame(poll);
    };

    poll();
    return () => {
      running = false;
    };
  }, [driveRef]);
}
