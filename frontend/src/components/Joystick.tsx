import { useEffect, useRef, useState } from "react";
import type { CmdVelState } from "../rtc/cmdvel";

const MAX_LINEAR = 0.6;
const MAX_ANGULAR = 1.2;

type Props = { driveRef: React.MutableRefObject<CmdVelState> };

/**
 * Touch / pointer joystick. Self-sizes via CSS variables so it scales with
 * viewport. Uses pointer events with capture to handle drag-outside cleanly.
 */
export function Joystick({ driveRef }: Props) {
  const padRef = useRef<HTMLDivElement>(null);
  const knobRef = useRef<HTMLDivElement>(null);
  const [engaged, setEngaged] = useState(false);

  useEffect(() => {
    const pad = padRef.current!;
    const knob = knobRef.current!;
    let pid: number | null = null;

    const radius = () => pad.clientWidth / 2 - knob.clientWidth / 2;

    const drive = (dx: number, dy: number) => {
      const r = radius();
      const mag = Math.hypot(dx, dy);
      let x = dx;
      let y = dy;
      if (mag > r) {
        x = (dx / mag) * r;
        y = (dy / mag) * r;
      }
      knob.style.transform = `translate(${x}px, ${y}px)`;
      const nx = x / r;
      const ny = y / r;
      driveRef.current = {
        linear: -ny * MAX_LINEAR,
        angular: -nx * MAX_ANGULAR,
      };
    };

    const reset = () => {
      knob.style.transform = "translate(0,0)";
      driveRef.current = { linear: 0, angular: 0 };
    };

    const localPos = (e: PointerEvent) => {
      const rect = pad.getBoundingClientRect();
      return {
        x: e.clientX - (rect.left + rect.width / 2),
        y: e.clientY - (rect.top + rect.height / 2),
      };
    };

    const down = (e: PointerEvent) => {
      e.preventDefault();
      pid = e.pointerId;
      pad.setPointerCapture(e.pointerId);
      setEngaged(true);
      const p = localPos(e);
      drive(p.x, p.y);
    };
    const move = (e: PointerEvent) => {
      if (e.pointerId !== pid) return;
      const p = localPos(e);
      drive(p.x, p.y);
    };
    const up = (e: PointerEvent) => {
      if (e.pointerId !== pid) return;
      pid = null;
      setEngaged(false);
      reset();
    };

    pad.addEventListener("pointerdown", down);
    pad.addEventListener("pointermove", move);
    pad.addEventListener("pointerup", up);
    pad.addEventListener("pointercancel", up);
    pad.addEventListener("pointerleave", up);

    return () => {
      pad.removeEventListener("pointerdown", down);
      pad.removeEventListener("pointermove", move);
      pad.removeEventListener("pointerup", up);
      pad.removeEventListener("pointercancel", up);
      pad.removeEventListener("pointerleave", up);
    };
  }, [driveRef]);

  return (
    <div ref={padRef} className={`joy ${engaged ? "engaged" : ""}`}>
      <div ref={knobRef} className="joy-knob" />
    </div>
  );
}
