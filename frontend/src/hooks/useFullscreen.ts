import { useCallback, useEffect, useState } from "react";

type FsDoc = Document & {
  webkitFullscreenElement?: Element | null;
  webkitExitFullscreen?: () => Promise<void>;
};
type FsElem = HTMLElement & {
  webkitRequestFullscreen?: () => Promise<void>;
};

function getFsElement(): Element | null {
  const d = document as FsDoc;
  return document.fullscreenElement || d.webkitFullscreenElement || null;
}

async function enter(target?: HTMLElement): Promise<void> {
  const el = (target ?? document.documentElement) as FsElem;
  if (el.requestFullscreen) await el.requestFullscreen();
  else if (el.webkitRequestFullscreen) await el.webkitRequestFullscreen();
}

async function exit(): Promise<void> {
  const d = document as FsDoc;
  if (document.exitFullscreen) await document.exitFullscreen();
  else if (d.webkitExitFullscreen) await d.webkitExitFullscreen();
}

export function useFullscreen() {
  const [isFs, setIsFs] = useState<boolean>(!!getFsElement());
  const [supported] = useState<boolean>(
    typeof document !== "undefined" &&
      ("fullscreenEnabled" in document
        ? !!(document as Document & { fullscreenEnabled?: boolean }).fullscreenEnabled
        : true)
  );

  useEffect(() => {
    const update = () => setIsFs(!!getFsElement());
    document.addEventListener("fullscreenchange", update);
    document.addEventListener("webkitfullscreenchange", update);
    return () => {
      document.removeEventListener("fullscreenchange", update);
      document.removeEventListener("webkitfullscreenchange", update);
    };
  }, []);

  const toggle = useCallback(async () => {
    try {
      if (getFsElement()) await exit();
      else await enter();
    } catch (e) {
      // User-gesture errors / iOS Safari (no real FS API) — silent.
      console.debug("fullscreen toggle failed:", e);
    }
  }, []);

  return { isFs, supported, toggle };
}

/** Best-effort: attempt to enter fullscreen on the first user gesture. */
export function autoFullscreenOnFirstGesture(): void {
  const handler = async () => {
    try {
      if (!getFsElement()) await enter();
    } catch {
      /* ignore */
    } finally {
      window.removeEventListener("pointerdown", handler);
      window.removeEventListener("touchstart", handler);
      window.removeEventListener("keydown", handler);
    }
  };
  window.addEventListener("pointerdown", handler, { once: true });
  window.addEventListener("touchstart", handler, { once: true, passive: true });
  window.addEventListener("keydown", handler, { once: true });
}
