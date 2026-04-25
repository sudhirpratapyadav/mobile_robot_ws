import { useEffect, useRef, useState } from "react";
import { openPeer } from "../rtc/connection";
import { startCmdVelSender, type CmdVelState } from "../rtc/cmdvel";

export type PeerState = "connecting" | "connected" | "disconnected" | "error";

export function usePeer(driveRef: React.MutableRefObject<CmdVelState>) {
  const [videoStream, setVideoStream] = useState<MediaStream | null>(null);
  const [peerState, setPeerState] = useState<PeerState>("connecting");
  const [videoFps, setVideoFps] = useState(0);
  const [rttMs, setRttMs] = useState<number | null>(null);
  const stopRef = useRef<(() => void) | null>(null);
  const fpsTimerRef = useRef<number | null>(null);
  // RTT updates ~20 Hz; throttle React state to 5 Hz to avoid render churn
  const rttLatestRef = useRef<number | null>(null);
  const rttFlushRef = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    let pc: RTCPeerConnection | null = null;
    let reconnectTimer: number | null = null;
    let backoffMs = 1000;

    const cleanup = () => {
      if (fpsTimerRef.current) {
        window.clearInterval(fpsTimerRef.current);
        fpsTimerRef.current = null;
      }
      if (rttFlushRef.current) {
        window.clearInterval(rttFlushRef.current);
        rttFlushRef.current = null;
      }
      rttLatestRef.current = null;
      stopRef.current?.();
      stopRef.current = null;
      try { pc?.close(); } catch { /* */ }
      pc = null;
    };

    const scheduleReconnect = (reason: string) => {
      if (cancelled) return;
      console.warn(`[peer] reconnect in ${backoffMs}ms — ${reason}`);
      reconnectTimer = window.setTimeout(() => {
        backoffMs = Math.min(backoffMs * 1.5, 8000);
        connect();
      }, backoffMs);
    };

    const connect = async () => {
      cleanup();
      setPeerState("connecting");
      setVideoFps(0);
      try {
        const handles = await openPeer();
        if (cancelled) {
          handles.pc.close();
          return;
        }
        pc = handles.pc;
        setVideoStream(handles.videoStream);

        pc.onconnectionstatechange = () => {
          if (!pc) return;
          const s = pc.connectionState;
          if (s === "connected") {
            setPeerState("connected");
            backoffMs = 1000;  // reset backoff once connected
          } else if (s === "failed" || s === "closed" || s === "disconnected") {
            setPeerState("disconnected");
            scheduleReconnect(`connectionState=${s}`);
          }
        };

        handles.cmdChannel.onopen = () => {
          stopRef.current = startCmdVelSender(handles.cmdChannel, driveRef, {
            onRtt: (rtt) => {
              rttLatestRef.current = rtt;
            },
          });
          // Flush RTT to React state at 5 Hz
          rttFlushRef.current = window.setInterval(() => {
            if (rttLatestRef.current != null) setRttMs(rttLatestRef.current);
          }, 200);
        };
        handles.cmdChannel.onclose = () => {
          stopRef.current?.();
          stopRef.current = null;
          if (rttFlushRef.current) {
            window.clearInterval(rttFlushRef.current);
            rttFlushRef.current = null;
          }
          setRttMs(null);
        };

        // Inbound FPS via RTCRtpReceiver.getStats
        let lastFrames = 0;
        let lastT = performance.now();
        fpsTimerRef.current = window.setInterval(async () => {
          if (!pc) return;
          const recv = pc
            .getReceivers()
            .find((r) => r.track && r.track.kind === "video");
          if (!recv) return;
          const stats = await recv.getStats();
          stats.forEach((report) => {
            if (report.type === "inbound-rtp" && report.kind === "video") {
              const fr = (report as any).framesDecoded ?? 0;
              const now = performance.now();
              const dt = (now - lastT) / 1000;
              if (lastFrames > 0 && dt > 0) {
                const fps = (fr - lastFrames) / dt;
                setVideoFps(Math.max(0, fps));
              }
              lastFrames = fr;
              lastT = now;
            }
          });
        }, 1000);
      } catch (e) {
        console.error("peer open failed", e);
        if (!cancelled) {
          setPeerState("error");
          scheduleReconnect(`openPeer threw: ${e}`);
        }
      }
    };

    connect();

    return () => {
      cancelled = true;
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      cleanup();
    };
  }, [driveRef]);

  return { videoStream, peerState, videoFps, rttMs };
}
