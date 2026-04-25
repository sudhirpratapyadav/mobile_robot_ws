import { useEffect } from "react";
import type { CmdVelState } from "../rtc/cmdvel";

const MAX_LINEAR = 0.6;
const MAX_ANGULAR = 1.2;

type Keys = { w: boolean; a: boolean; s: boolean; d: boolean };

type Props = { driveRef: React.MutableRefObject<CmdVelState> };

export function KeyboardDrive({ driveRef }: Props) {
  useEffect(() => {
    const keys: Keys = { w: false, a: false, s: false, d: false };

    const update = () => {
      const lin = (keys.w ? 1 : 0) - (keys.s ? 1 : 0);
      const ang = (keys.a ? 1 : 0) - (keys.d ? 1 : 0);
      driveRef.current = {
        linear: lin * MAX_LINEAR,
        angular: ang * MAX_ANGULAR,
      };
    };

    const on = (ev: KeyboardEvent, down: boolean) => {
      const k = ev.key.toLowerCase();
      if (k === "w" || k === "arrowup") keys.w = down;
      else if (k === "s" || k === "arrowdown") keys.s = down;
      else if (k === "a" || k === "arrowleft") keys.a = down;
      else if (k === "d" || k === "arrowright") keys.d = down;
      else return;
      ev.preventDefault();
      update();
    };

    const down = (e: KeyboardEvent) => on(e, true);
    const up = (e: KeyboardEvent) => on(e, false);
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);

    const blur = () => {
      keys.w = keys.a = keys.s = keys.d = false;
      update();
    };
    window.addEventListener("blur", blur);

    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", blur);
    };
  }, [driveRef]);

  return null;
}
