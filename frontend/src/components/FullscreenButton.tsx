import { useFullscreen } from "../hooks/useFullscreen";

const ENTER = "⛶";
const EXIT = "⛶";

export function FullscreenButton() {
  const { isFs, supported, toggle } = useFullscreen();
  if (!supported) return null;
  return (
    <button
      type="button"
      className="fs-btn"
      aria-label={isFs ? "Exit fullscreen" : "Enter fullscreen"}
      title={isFs ? "Exit fullscreen" : "Enter fullscreen"}
      onClick={toggle}
    >
      {isFs ? EXIT : ENTER}
    </button>
  );
}
