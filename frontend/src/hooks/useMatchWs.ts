import { useEffect, useRef } from "react";
import { getBalls, getMatches } from "../api/client";
import { loadSnapshot } from "../offline/storage";
import { catchUpSince, useMatchStore } from "../stores/matchStore";
import type { BallEvent, ChatMessage, LeaderboardEntry, WsMessage } from "../types";

const BACKOFF_MS = [500, 1000, 2000, 5000];
const CATCH_UP_DEBOUNCE_MS = 400;
const CATCH_UP_MAX_ATTEMPTS = 4;

/**
 * Same-origin WebSocket URL. In dev, Vite proxies `/ws` to the API; in Docker,
 * nginx proxies it. Never hardcode `localhost` — a phone on the LAN must hit
 * the host it actually loaded the page from.
 */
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
  const catchUpTimerRef = useRef<number | null>(null);
  const catchUpAttemptsRef = useRef(0);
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

    const clearCatchUpTimer = () => {
      if (catchUpTimerRef.current !== null) {
        window.clearTimeout(catchUpTimerRef.current);
        catchUpTimerRef.current = null;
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

    /**
     * Background gap repair. Asks the REST snapshot endpoint for everything
     * after the first hole in the local feed so a dropped frame can never leave
     * the scoreboard permanently stale.
     */
    const runCatchUp = async () => {
      if (closedRef.current) return;
      const current = store();
      const since = catchUpSince(current.balls, current.lastSeq) ?? current.lastSeq;
      current.setSyncing(true);
      try {
        const snapshot = await getBalls(matchId, Math.max(0, since));
        if (closedRef.current) return;
        store().applyCatchUp({
          balls: snapshot.balls ?? [],
          lastSeq: snapshot.last_seq ?? snapshot.scoreboard?.last_seq ?? 0,
          scoreboard: snapshot.scoreboard ?? null,
          predictionWindow: snapshot.prediction_window ?? null,
        });
        if (!store().isSyncing) {
          catchUpAttemptsRef.current = 0;
        }
      } catch {
        /* keep the flag up; the next scheduled pass retries */
      }
    };

    const scheduleCatchUp = (immediate = false) => {
      if (closedRef.current) return;
      if (catchUpAttemptsRef.current >= CATCH_UP_MAX_ATTEMPTS) return;
      clearCatchUpTimer();
      const delay = immediate ? 0 : CATCH_UP_DEBOUNCE_MS * 2 ** catchUpAttemptsRef.current;
      catchUpTimerRef.current = window.setTimeout(() => {
        catchUpTimerRef.current = null;
        catchUpAttemptsRef.current += 1;
        void runCatchUp().then(() => {
          if (store().isSyncing) scheduleCatchUp();
        });
      }, delay);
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
        const ball = message as BallEvent & { type: "ball" };
        const before = store();
        const wasNewest = ball.seq >= before.lastSeq;
        const hadGap = before.lastSeq > 0 && ball.seq > before.lastSeq + 1;
        store().applyBall(ball);
        const after = store();
        // Live tail is contiguous again -> the catch-up repair worked.
        if (wasNewest && !hadGap && !after.isSyncing) {
          catchUpAttemptsRef.current = 0;
        }
        if (hadGap || after.isSyncing) {
          scheduleCatchUp();
        }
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
        catchUpAttemptsRef.current = 0;
        store().setConnectionStatus("live");
        // Reconnect catch-up: the replay covers `since`, this closes any hole
        // left by frames dropped before the socket died.
        if (since > 0) scheduleCatchUp(true);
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
      store().setSyncing(navigator.onLine);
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
        catchUpAttemptsRef.current = 0;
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
        store().setSyncing(false);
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
      catchUpAttemptsRef.current = 0;
      store().setConnectionStatus("reconnecting");
      store().setSyncing(true);
      clearTimer();
      closeSocket();
      connect();
    };

    const onOffline = () => {
      clearTimer();
      clearCatchUpTimer();
      closeSocket();
      store().setSyncing(false);
      store().setConnectionStatus("offline");
    };

    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    void hydrate();

    return () => {
      closedRef.current = true;
      clearTimer();
      clearCatchUpTimer();
      closeSocket();
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, [matchId]);
}
