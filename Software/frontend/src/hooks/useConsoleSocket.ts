import { useEffect, useRef, useState } from "react";
import { ConsoleSnapshot } from "../types";

export function useConsoleSocket() {
  const [snapshot, setSnapshot] = useState<ConsoleSnapshot | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    let active = true;
    let timer: number | undefined;

    const connect = () => {
      if (!active) return;
      const proto = window.location.protocol === "https:" ? "wss" : "ws";
      const url = `${proto}://${window.location.host}/ws/console`;
      const ws = new WebSocket(url);
      wsRef.current = ws;

      ws.onopen = () => {
        if (active) setWsConnected(true);
      };

      ws.onmessage = (ev) => {
        if (!active) return;
        try {
          const parsed = JSON.parse(ev.data) as ConsoleSnapshot;
          setSnapshot(parsed);
        } catch {
          // ignore malformed frames
        }
      };

      ws.onclose = () => {
        if (active) {
          setWsConnected(false);
          timer = window.setTimeout(connect, 1000);
        }
      };

      ws.onerror = () => {
        ws.close();
      };
    };

    connect();
    return () => {
      active = false;
      if (timer) window.clearTimeout(timer);
      wsRef.current?.close();
    };
  }, []);

  const sendDriveWs = (clientId: string, linear: number, angular: number, deadmanHeld: boolean) => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(
        JSON.stringify({
          type: "drive",
          client_id: clientId,
          linear,
          angular,
          deadman_held: deadmanHeld,
        })
      );
    }
  };

  return { snapshot, wsConnected, sendDriveWs };
}
