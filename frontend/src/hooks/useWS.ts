import { useEffect, useRef, useState } from "react";

export type WsState = "connecting" | "connected" | "disconnected";

export type Telemetry = {
  pose?: { x: number; y: number; qz: number; qw: number };
  battery?: { percentage: number | null; voltage: number | null; charging: boolean };
  status?: string;
};

export function useWS() {
  const [telemetry, setTelemetry] = useState<Telemetry>({});
  const [wsState, setWsState] = useState<WsState>("connecting");
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    let closed = false;
    let reconnectTimer: number | null = null;

    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}/ws`);
      wsRef.current = ws;
      setWsState("connecting");

      ws.onopen = () => setWsState("connected");
      ws.onclose = () => {
        setWsState("disconnected");
        if (!closed) reconnectTimer = window.setTimeout(connect, 1000);
      };
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          setTelemetry((t) => {
            switch (msg.type) {
              case "pose":
                return { ...t, pose: msg.payload };
              case "battery":
                return { ...t, battery: msg.payload };
              case "status":
                return { ...t, status: msg.payload?.value };
              default:
                return t;
            }
          });
        } catch {
          /* ignore */
        }
      };
    };

    connect();
    return () => {
      closed = true;
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      wsRef.current?.close();
    };
  }, []);

  return { telemetry, wsState };
}
