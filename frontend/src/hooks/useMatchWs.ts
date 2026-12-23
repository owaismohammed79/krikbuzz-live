import { useEffect, useRef } from "react";
import { getBalls, getMatches } from "../api/client";
import { loadSnapshot } from "../offline/storage";
import { useMatchStore } from "../stores/matchStore";
import type { BallEvent, ChatMessage, LeaderboardEntry, WsMessage } from "../types";

const BACKOFF_MS = [500, 1000, 2000, 5000];

function wsUrl(matchId: string, since: number): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}/ws?matchId=${encodeURIComponent(matchId)}&since=${since}`;
}

function backoffDelay(attempt: number): number {
  const base = BACKOFF_MS[Math.min(attempt, BACKOFF_MS.length - 1)];
  const jitter = base * 0.25 * Math.random();
  return base + jitter;
}

function parseMessage(raw: string): WsMessage | null {
  try {
    return JSON.parse(raw) as WsMessage;
  } catch {
    return null;
  }
}

export function useMatchWs(matchId: string): void {
  const attemptRef = useRef(0);
  const socketRef = useRef<WebSocket | null>(null);
  const timerRef = useRef<number | null>(null);
  const closedRef = useRef(false);

  useEffect(() => {
    closedRef.current = false;
    const store = useMatchStore.getState;
    store().setMatchId(matchId);

    const clearTimer = () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };

    const closeSocket = () => {
      if (socketRef.current) {
        socketRef.current.onopen = null;
        socketRef.current.onclose = null;
        socketRef.current.onerror = null;
        socketRef.current.onmessage = null;
        socketRef.current.close();
        socketRef.current = null;
      }
    };

    const scheduleReconnect = () => {
      if (closedRef.current) return;
      if (!navigator.onLine) {
        store().setConnectionStatus("offline");
        return;
      }
      store().setConnectionStatus("reconnecting");
      const delay = backoffDelay(attemptRef.current);
      attemptRef.current += 1;
      clearTimer();
      timerRef.current = window.setTimeout(() => {
        connect();
      }, delay);
    };

    const handleMessage = (event: MessageEvent<string>) => {
      const message = parseMessage(event.data);
      if (!message || typeof message !== "object" || !("type" in message)) return;

      if (message.type === "ball") {
        store().applyBall(message as BallEvent);
        return;
      }
      if (message.type === "commentary") {
        store().applyCommentary(message.seq, message.commentary);
        return;
      }
      if (message.type === "chat") {
        const chat = message as ChatMessage & { type: "chat" };
        store().addChatMessage({
          id: chat.id,
          match_id: chat.match_id,
          user_id: chat.user_id,
          user_name: chat.user_name,
          text: chat.text,
          created_at: chat.created_at,
        });
        return;
      }
      if (message.type === "leaderboard") {
        store().setLeaderboard((message.leaderboard ?? []) as LeaderboardEntry[]);
      }
    };

    const connect = () => {
      if (closedRef.current) return;
      if (!navigator.onLine) {
        store().setConnectionStatus("offline");
        return;
      }

      closeSocket();
      const since = store().lastSeq;
      const socket = new WebSocket(wsUrl(matchId, since));
      socketRef.current = socket;

      socket.onopen = () => {
        attemptRef.current = 0;
        store().setConnectionStatus("live");
      };

      socket.onmessage = handleMessage;

      socket.onerror = () => {
        socket.close();
      };

      socket.onclose = () => {
        if (closedRef.current) return;
        if (socketRef.current === socket) {
          socketRef.current = null;
        }
        scheduleReconnect();
      };
    };

    const hydrate = async () => {
      store().setConnectionStatus(navigator.onLine ? "reconnecting" : "offline");
      try {
        const [snapshot, matches] = await Promise.all([
          getBalls(matchId, 0),
          getMatches().catch(() => []),
        ]);
        const match = matches.find((item) => item.id === matchId) ?? matches[0];
        store().hydrateSnapshot({
          scoreboard: snapshot.scoreboard ?? match?.scoreboard ?? null,
          predictionWindow: snapshot.prediction_window ?? match?.prediction_window ?? null,
          balls: snapshot.balls ?? [],
          lastSeq: snapshot.last_seq ?? snapshot.scoreboard?.last_seq ?? 0,
          fromCache: false,
        });
      } catch {
        const cached = await loadSnapshot(matchId).catch(() => null);
        if (cached) {
          store().hydrateSnapshot({
            scoreboard: cached.scoreboard,
            predictionWindow: cached.predictionWindow,
            balls: cached.balls,
            lastSeq: cached.lastSeq,
            updatedAt: cached.updatedAt,
            fromCache: true,
          });
        }
        if (!cached) {
          store().hydrateSnapshot({
            scoreboard: null,
            predictionWindow: null,
            balls: [],
            lastSeq: 0,
            fromCache: !navigator.onLine,
          });
        }
        if (!navigator.onLine) {
          store().setConnectionStatus("offline");
        }
      }

      if (!closedRef.current && navigator.onLine) {
        connect();
      }
    };

    const onOnline = () => {
      attemptRef.current = 0;
      store().setConnectionStatus("reconnecting");
      clearTimer();
      closeSocket();
      connect();
    };

    const onOffline = () => {
      clearTimer();
      closeSocket();
      store().setConnectionStatus("offline");
    };

    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    void hydrate();

    return () => {
      closedRef.current = true;
      clearTimer();
      closeSocket();
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, [matchId]);
}
