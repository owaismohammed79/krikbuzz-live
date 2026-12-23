import { create } from "zustand";
import { saveSnapshot } from "../offline/storage";
import type {
  BallEvent,
  ChatMessage,
  ConnectionStatus,
  LeaderboardEntry,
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
    lastSeq: state.lastSeq,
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

function sortBallsDesc(balls: BallEvent[]): BallEvent[] {
  return [...balls].sort((a, b) => b.seq - a.seq);
}

export interface MatchState {
  matchId: string;
  scoreboard: Scoreboard | null;
  predictionWindow: PredictionWindow | null;
  balls: BallEvent[];
  lastSeq: number;
  chatMessages: ChatMessage[];
  leaderboard: LeaderboardEntry[];
  connectionStatus: ConnectionStatus;
  isOfflineCached: boolean;
  lastUpdatedAt: string | null;
  user: User | null;
  token: string | null;
  lastDeliveryAnnouncement: string;
  setMatchId: (matchId: string) => void;
  setAuth: (token: string, user: User) => void;
  clearAuthState: () => void;
  setConnectionStatus: (status: ConnectionStatus) => void;
  hydrateSnapshot: (payload: {
    scoreboard: Scoreboard | null;
    predictionWindow: PredictionWindow | null;
    balls: BallEvent[];
    lastSeq: number;
    updatedAt?: string | null;
    fromCache?: boolean;
  }) => void;
  applyBall: (ball: BallEvent) => void;
  applyCommentary: (seq: number, commentary: string) => void;
  addChatMessage: (message: ChatMessage) => void;
  setChatMessages: (messages: ChatMessage[]) => void;
  setLeaderboard: (entries: LeaderboardEntry[]) => void;
  setPredictionWindow: (window: PredictionWindow | null) => void;
}

export const useMatchStore = create<MatchState>((set, get) => ({
  matchId: "demo",
  scoreboard: null,
  predictionWindow: null,
  balls: [],
  lastSeq: 0,
  chatMessages: [],
  leaderboard: [],
  connectionStatus: "reconnecting",
  isOfflineCached: false,
  lastUpdatedAt: null,
  user: null,
  token: null,
  lastDeliveryAnnouncement: "",

  setMatchId: (matchId) => set({ matchId }),

  setAuth: (token, user) => set({ token, user }),

  clearAuthState: () => set({ token: null, user: null }),

  setConnectionStatus: (connectionStatus) =>
    set((state) => ({
      connectionStatus,
      isOfflineCached: connectionStatus === "offline" ? state.isOfflineCached || Boolean(state.scoreboard) : false,
    })),

  hydrateSnapshot: ({
    scoreboard,
    predictionWindow,
    balls,
    lastSeq,
    updatedAt,
    fromCache = false,
  }) => {
    const nextUpdated = updatedAt ?? new Date().toISOString();
    set({
      scoreboard,
      predictionWindow,
      balls: sortBallsDesc(balls),
      lastSeq,
      lastUpdatedAt: nextUpdated,
      isOfflineCached: fromCache,
    });
    persistFromState(get());
  },

  applyBall: (ball) => {
    const state = get();
    if (state.balls.some((existing) => existing.seq === ball.seq)) {
      return;
    }

    const nextBalls = sortBallsDesc([ball, ...state.balls]);
    const nextScoreboard = ball.scoreboard ?? state.scoreboard;
    const nextWindow = ball.prediction_window ?? state.predictionWindow;
    const nextSeq = Math.max(state.lastSeq, ball.seq);
    const updatedAt = new Date().toISOString();

    set({
      balls: nextBalls,
      scoreboard: nextScoreboard,
      predictionWindow: nextWindow,
      lastSeq: nextSeq,
      lastUpdatedAt: updatedAt,
      lastDeliveryAnnouncement: deliverySummary(ball),
      isOfflineCached: false,
    });
    persistFromState(get());
  },

  applyCommentary: (seq, commentary) => {
    set((state) => ({
      balls: state.balls.map((ball) => (ball.seq === seq ? { ...ball, commentary } : ball)),
    }));
    persistFromState(get());
  },

  addChatMessage: (message) => {
    set((state) => {
      if (state.chatMessages.some((existing) => existing.id === message.id)) {
        return state;
      }
      return { chatMessages: [...state.chatMessages, message] };
    });
  },

  setChatMessages: (messages) => set({ chatMessages: messages }),

  setLeaderboard: (leaderboard) => set({ leaderboard }),

  setPredictionWindow: (predictionWindow) => {
    set({ predictionWindow });
    persistFromState(get());
  },
}));
