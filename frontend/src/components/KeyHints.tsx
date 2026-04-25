import { useEffect, useState } from "react";
import type { CmdVelState } from "../rtc/cmdvel";

type Props = { driveRef: React.MutableRefObject<CmdVelState> };

export function KeyHints({ driveRef }: Props) {
  const [keys, setKeys] = useState({ w: false, a: false, s: false, d: false });

  useEffect(() => {
    const k = { w: false, a: false, s: false, d: false };
    const set = (key: keyof typeof k, v: boolean) => {
      if (k[key] === v) return;
      k[key] = v;
      setKeys({ ...k });
    };
    const down = (e: KeyboardEvent) => {
      const x = e.key.toLowerCase();
      if (x === "w" || x === "arrowup") set("w", true);
      else if (x === "s" || x === "arrowdown") set("s", true);
      else if (x === "a" || x === "arrowleft") set("a", true);
      else if (x === "d" || x === "arrowright") set("d", true);
    };
    const up = (e: KeyboardEvent) => {
      const x = e.key.toLowerCase();
      if (x === "w" || x === "arrowup") set("w", false);
      else if (x === "s" || x === "arrowdown") set("s", false);
      else if (x === "a" || x === "arrowleft") set("a", false);
      else if (x === "d" || x === "arrowright") set("d", false);
    };
    const blur = () => setKeys({ w: false, a: false, s: false, d: false });
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", blur);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", blur);
    };
  }, []);

  // Hide entirely if nothing has ever been pressed and the joystick is engaged
  // (driveRef is non-zero from the joystick path) — this is just decorative.
  void driveRef;

  return (
    <div className="panel key-hints">
      <span className="label">DRIVE</span>
      <kbd className={keys.w ? "active" : ""}>W</kbd>
      <kbd className={keys.a ? "active" : ""}>A</kbd>
      <kbd className={keys.s ? "active" : ""}>S</kbd>
      <kbd className={keys.d ? "active" : ""}>D</kbd>
    </div>
  );
}
