import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { getCurrentGame } from "../api/client";
import { loadSnapshot } from "../offline/storage";
import { useMatchStore } from "../stores/matchStore";
import type { WsMessage } from "../types";

export function useMatchWs(matchId: string): void {
  const queryClient = useQueryClient();

  useEffect(() => {
    const store = useMatchStore.getState;
    const clearChat = () => {
      store().clearChatMessages();
      queryClient.setQueryData(["chat", matchId], []);
    };
    const controller = new AbortController();
    let socket: WebSocket | undefined;
    let timer: number | undefined;
    let attempts = 0;
    let ready = false;
    let loading = false;

    function retry() {
      if (controller.signal.aborted || !navigator.onLine) return;
      store().setConnectionStatus("reconnecting");
      timer = window.setTimeout(connect, Math.min(500 * 2 ** attempts++, 5000));
    }

    async function connect() {
      if (loading || socket || controller.signal.aborted || !navigator.onLine) return;
      window.clearTimeout(timer);
      store().setConnectionStatus("reconnecting");
      if (!ready) {
        loading = true;
        try {
          const data = await getCurrentGame(matchId, controller.signal);
          if (controller.signal.aborted || !navigator.onLine) return;
          store().hydrateSnapshot({
            matchId,
            scoreboard: { ...data.scoreboard, result_text: data.result_text },
            predictionWindow: data.prediction_window,
            balls: data.balls.reverse(),
            updatedAt: new Date().toISOString(),
          }, false);
          ready = true;
        } catch {
          retry();
          return;
        } finally {
          loading = false;
        }
      }

      const protocol = location.protocol === "https:" ? "wss:" : "ws:";
      const since = store().scoreboard?.last_seq ?? 0;
      const ws = new WebSocket(
        `${protocol}//${location.host}/ws?matchId=${encodeURIComponent(matchId)}&since=${since}`,
      );
      socket = ws;
      ws.onopen = () => {
        if (socket !== ws) return;
        attempts = 0;
        store().setConnectionStatus("live");
      };
      ws.onclose = () => {
        if (socket !== ws) return;
        socket = undefined;
        retry();
      };
      ws.onmessage = ({ data }) => {
        if (socket !== ws || ws.readyState !== WebSocket.OPEN) return;
        let message: WsMessage;
        try {
          message = JSON.parse(data);
        } catch {
          return;
        }
        switch (message?.type) {
          case "ball":
            if (!Number.isSafeInteger(message.seq) || message.scoreboard?.last_seq !== message.seq
              || message.prediction_window?.game_id !== message.game_id) return;
            store().applyBall(message);
            if (store().isSyncing) ws.close();
            return;
          case "commentary":
            return store().applyCommentary(message.seq, message.commentary);
          case "chat":
            return store().addChatMessage(message);
          case "chat_clear":
            return clearChat();
          case "leaderboard":
            return store().setLeaderboard(message.leaderboard);
          default:
            message satisfies never;
        }
      };
    }

    function disconnect() {
      window.clearTimeout(timer);
      socket?.close();
      socket = undefined;
      store().setConnectionStatus("offline");
    }

    window.addEventListener("online", connect);
    window.addEventListener("offline", disconnect);
    if (!navigator.onLine) disconnect();
    // Read the last score in parallel. A slow cache must never replace a live score.
    void loadSnapshot(matchId).then(cached => {
      if (cached && !ready && !controller.signal.aborted) store().hydrateSnapshot(cached, true);
    }).catch(() => {});
    void connect();

    return () => {
      controller.abort();
      window.removeEventListener("online", connect);
      window.removeEventListener("offline", disconnect);
      window.clearTimeout(timer);
      socket?.close();
      socket = undefined;
    };
  }, [matchId, queryClient]);
}
