import { create } from "zustand";
import { saveSnapshot } from "../offline/storage.ts";
import type {
  BallEvent,
  ChatMessage,
  ConnectionStatus,
  LeaderboardEntry,
  LiveBall,
  MatchSnapshot,
  PredictionWindow,
  Scoreboard,
  User,
} from "../types";

function persistFromState(state: MatchState): void {
  if (!state.matchId || !state.scoreboard) return;
  const snapshot: MatchSnapshot = {
    matchId: state.matchId,
    scoreboard: state.scoreboard,
    predictionWindow: state.predictionWindow,
    balls: state.balls,
    updatedAt: state.lastUpdatedAt ?? new Date().toISOString(),
  };
  void saveSnapshot(snapshot).catch(() => {
    /* offline cache is best-effort */
  });
}

function deliverySummary(ball: BallEvent): string {
  const over = `${ball.over_num}.${ball.ball_in_over}`;
  if (ball.is_wicket) {
    return `Over ${over}: wicket. ${ball.dismissed_batter ?? ball.striker} out.`;
  }
  if (ball.extra_type === "wide") {
    return `Over ${over}: wide, ${ball.extras} extra${ball.extras === 1 ? "" : "s"}.`;
  }
  if (ball.extra_type === "noball") {
    return `Over ${over}: no ball, ${ball.runs_off_bat + ball.extras} runs.`;
  }
  const total = ball.runs_off_bat + ball.extras;
  if (total === 4 && ball.runs_off_bat === 4) return `Over ${over}: four.`;
  if (total === 6 && ball.runs_off_bat === 6) return `Over ${over}: six.`;
  if (total === 0) return `Over ${over}: dot ball.`;
  return `Over ${over}: ${total} run${total === 1 ? "" : "s"}.`;
}

export interface MatchState {
  matchId: string;
  scoreboard: Scoreboard | null;
  predictionWindow: PredictionWindow | null;
  balls: BallEvent[];
  chatMessages: ChatMessage[];
  leaderboard: LeaderboardEntry[];
  connectionStatus: ConnectionStatus;
  isSyncing: boolean;
  lastUpdatedAt: string | null;
  user: User | null;
  token: string | null;
  lastDeliveryAnnouncement: string;
  setAuth: (token: string, user: User) => void;
  clearAuthState: () => void;
  setConnectionStatus: (status: ConnectionStatus) => void;
  hydrateSnapshot: (snapshot: MatchSnapshot, cached: boolean) => void;
  applyBall: (ball: LiveBall) => void;
  applyCommentary: (seq: number, commentary: string) => void;
  addChatMessage: (message: ChatMessage) => void;
  setChatMessages: (messages: ChatMessage[]) => void;
  clearChatMessages: () => void;
  setLeaderboard: (entries: LeaderboardEntry[]) => void;
}

export const useMatchStore = create<MatchState>((set, get) => ({
  matchId: "demo",
  scoreboard: null,
  predictionWindow: null,
  balls: [],
  chatMessages: [],
  leaderboard: [],
  connectionStatus: "reconnecting",
  isSyncing: false,
  lastUpdatedAt: null,
  user: null,
  token: null,
  lastDeliveryAnnouncement: "",

  setAuth: (token, user) => set({ token, user }),

  clearAuthState: () => set({ token: null, user: null }),

  setConnectionStatus: (connectionStatus) => set({ connectionStatus }),

  hydrateSnapshot: ({ matchId, scoreboard, predictionWindow, balls, updatedAt }, cached) => {
    set({
      matchId, scoreboard, predictionWindow,
      // Older offline snapshots can contain deliveries from previous games.
      balls: balls.filter(ball => ball.game_id === scoreboard?.game_id),
      lastUpdatedAt: updatedAt,
      isSyncing: false,
    });
    if (!cached) persistFromState(get());
  },

  applyBall: ({ scoreboard, prediction_window, result_text, ...ball }) => {
    const state = get();
    const last = state.scoreboard?.last_seq ?? 0;
    if (ball.seq <= last) {
      if (ball.commentary) state.applyCommentary(ball.seq, ball.commentary);
      return;
    }
    // Never save a cursor beyond a gap. Reconnect replays from the last good ball.
    if (ball.seq !== last + 1) {
      set({ isSyncing: true });
      return;
    }
    set({
      balls: state.scoreboard?.game_id === ball.game_id ? [ball, ...state.balls] : [ball],
      scoreboard: { ...scoreboard, result_text },
      predictionWindow: prediction_window,
      lastUpdatedAt: new Date().toISOString(),
      lastDeliveryAnnouncement: deliverySummary(ball),
      isSyncing: false,
    });
    persistFromState(get());
  },

  applyCommentary: (seq, commentary) => {
    const { balls } = get();
    const index = balls.findIndex(ball => ball.seq === seq);
    if (index < 0 || balls[index].commentary === commentary) return;
    const updated = balls.slice();
    updated[index] = { ...balls[index], commentary };
    set({ balls: updated });
    persistFromState(get());
  },

  addChatMessage: (message) => get().setChatMessages([message]),

  setChatMessages: (messages) => {
    // A slow history response can arrive after live chat or a send acknowledgment.
    const merged = new Map([...get().chatMessages, ...messages].map(m => [m.id, m]));
    set({ chatMessages: [...merged.values()].sort((a, b) => a.id - b.id).slice(-50) });
  },

  clearChatMessages: () => set({ chatMessages: [] }),

  setLeaderboard: (leaderboard) => set({ leaderboard }),
}));
