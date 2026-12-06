import { useEffect, useRef, useState } from 'react';
import { auth } from '../services/api';
import type { LiveUpdate } from '../types';

/** Live feed. Authenticates with ?token= (browsers can't set WS headers);
 *  a 4401 close means the token was rejected -> log out. */
export function useWebSocket(token: string | null) {
  const [data, setData] = useState<LiveUpdate | null>(null);
  const [connected, setConnected] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    if (!token) return;
    let stopped = false;
    let retry: ReturnType<typeof setTimeout> | undefined;

    const connect = () => {
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const ws = new WebSocket(`${proto}//${window.location.host}/api/v1/ws?token=${encodeURIComponent(token)}`);
      wsRef.current = ws;
      ws.onopen = () => setConnected(true);
      ws.onmessage = (event) => {
        try { setData(JSON.parse(event.data)); } catch { /* ignore */ }
      };
      ws.onclose = (ev) => {
        setConnected(false);
        if (ev.code === 4401) { auth.clear(); return; }
        if (!stopped) retry = setTimeout(connect, 3000);
      };
      ws.onerror = () => ws.close();
    };
    connect();
    return () => { stopped = true; clearTimeout(retry); wsRef.current?.close(); };
  }, [token]);

  return { data, connected };
}
