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

/** Newest delivery first. Always sort with this — never trust delivery order. */
function sortBallsDesc(balls: BallEvent[]): BallEvent[] {
  return [...balls].sort((a, b) => b.seq - a.seq);
}

/**
 * Deduplicate by `seq`, newest first. Earlier entries in `balls` win, so pass
 * authoritative (server) payloads before cached ones.
 */
function dedupeBySeq(balls: BallEvent[]): BallEvent[] {
  const seen = new Set<number>();
  const result: BallEvent[] = [];
  for (const ball of sortBallsDesc(balls)) {
    if (seen.has(ball.seq)) continue;
    seen.add(ball.seq);
    result.push(ball);
  }
  return result;
}

/**
 * True when the local feed has a hole: the newest known ball is behind
 * `lastSeq`, or two consecutive deliveries are not exactly one seq apart.
 */
function hasSequenceGap(balls: BallEvent[], lastSeq: number): boolean {
  if (lastSeq <= 0) return false;
  const desc = sortBallsDesc(balls);
  if (desc.length === 0) return true;
  if (lastSeq > desc[0].seq) return true;
  for (let index = 1; index < desc.length; index += 1) {
    if (desc[index - 1].seq - desc[index].seq > 1) return true;
  }
  return false;
}

/**
 * Lowest `since` value that would fill the first hole in the feed, or `null`
 * when the feed is already contiguous.
 */
export function catchUpSince(balls: BallEvent[], lastSeq: number): number | null {
  if (lastSeq <= 0) return null;
  const desc = sortBallsDesc(balls);
  if (desc.length === 0) return 0;
  if (desc[0].seq < lastSeq) return desc[0].seq;
  for (let index = 1; index < desc.length; index += 1) {
    if (desc[index - 1].seq - desc[index].seq > 1) return desc[index].seq;
  }
  return null;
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
  isSyncing: boolean;
  lastUpdatedAt: string | null;
  user: User | null;
  token: string | null;
  lastDeliveryAnnouncement: string;
  setMatchId: (matchId: string) => void;
  setAuth: (token: string, user: User) => void;
  clearAuthState: () => void;
  setConnectionStatus: (status: ConnectionStatus) => void;
  setSyncing: (isSyncing: boolean) => void;
  hydrateSnapshot: (payload: {
    scoreboard: Scoreboard | null;
    predictionWindow: PredictionWindow | null;
    balls: BallEvent[];
    lastSeq: number;
    updatedAt?: string | null;
    fromCache?: boolean;
  }) => void;
  applyBall: (ball: BallEvent) => void;
  applyCatchUp: (payload: {
    balls: BallEvent[];
    lastSeq: number;
    scoreboard?: Scoreboard | null;
    predictionWindow?: PredictionWindow | null;
  }) => void;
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
  isSyncing: false,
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
      isOfflineCached:
        connectionStatus === "offline" ? state.isOfflineCached || Boolean(state.scoreboard) : false,
    })),

  setSyncing: (isSyncing) => set({ isSyncing }),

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
      balls: dedupeBySeq(balls),
      lastSeq,
      lastUpdatedAt: nextUpdated,
      isOfflineCached: fromCache,
      // A fresh snapshot is authoritative; cached snapshots are not "syncing".
      isSyncing: false,
    });
    persistFromState(get());
  },

  applyBall: (ball) => {
    const state = get();

    if (state.balls.some((existing) => existing.seq === ball.seq)) {
      // Duplicate delivery: keep the existing entry, but a re-delivery can be
      // what closes a hole in the feed, so re-evaluate the sync flag.
      if (state.isSyncing && !hasSequenceGap(state.balls, state.lastSeq)) {
        set({ isSyncing: false });
      }
      return;
    }

    // A delayed older delivery (e.g. seq 3.4 arriving while 4.5 is live) must
    // land in its chronological slot and must NEVER overwrite the newer
    // scoreboard / prediction window.
    const isNewest = ball.seq >= state.lastSeq;
    const nextBalls = dedupeBySeq([ball, ...state.balls]);
    const nextScoreboard = isNewest && ball.scoreboard ? ball.scoreboard : state.scoreboard;
    const nextWindow =
      isNewest && ball.prediction_window ? ball.prediction_window : state.predictionWindow;
    const nextSeq = Math.max(state.lastSeq, ball.seq);
    const updatedAt = new Date().toISOString();

    set({
      balls: nextBalls,
      scoreboard: nextScoreboard,
      predictionWindow: nextWindow,
      lastSeq: nextSeq,
      lastUpdatedAt: isNewest ? updatedAt : state.lastUpdatedAt ?? updatedAt,
      lastDeliveryAnnouncement: isNewest ? deliverySummary(ball) : state.lastDeliveryAnnouncement,
      isOfflineCached: false,
      isSyncing: hasSequenceGap(nextBalls, nextSeq),
    });
    persistFromState(get());
  },

  applyCatchUp: ({ balls, lastSeq, scoreboard, predictionWindow }) => {
    const state = get();
    // Server payloads win over anything already cached locally.
    const nextBalls = dedupeBySeq([...balls, ...state.balls]);
    const nextSeq = Math.max(state.lastSeq, lastSeq);
    const authoritative = lastSeq >= state.lastSeq;

    set({
      balls: nextBalls,
      scoreboard: authoritative && scoreboard ? scoreboard : state.scoreboard,
      predictionWindow:
        authoritative && predictionWindow ? predictionWindow : state.predictionWindow,
      lastSeq: nextSeq,
      lastUpdatedAt: authoritative ? new Date().toISOString() : state.lastUpdatedAt,
      isOfflineCached: false,
      isSyncing: hasSequenceGap(nextBalls, nextSeq),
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
