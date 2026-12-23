export type UserRole = "fan" | "admin";

export type ExtraType = "none" | "wide" | "noball" | "bye" | "legbye";

export type WicketType = "bowled" | "caught" | "lbw" | "run_out" | "stumped";

export type PredictionBucket = "0-5" | "6-10" | "11+";

export type ConnectionStatus = "live" | "reconnecting" | "offline";

export interface User {
  id: number;
  email: string;
  name: string;
  role: UserRole;
}

export interface Scoreboard {
  runs: number;
  wickets: number;
  overs: string;
  run_rate: number;
  target: number | null;
  rrr: number | null;
  last_seq: number;
  game_id?: number;
  innings?: number;
  batting_team?: string;
  bowling_team?: string;
  team_a?: string;
  team_b?: string;
  striker?: string | null;
  non_striker?: string | null;
  bowler?: string | null;
  striker_runs?: number;
  striker_balls?: number;
  non_striker_runs?: number;
  non_striker_balls?: number;
  bowler_figures?: string;
  last_six?: string[];
  status?: string;
  result_text?: string | null;
}

export interface PredictionWindow {
  game_id: number;
  innings: number;
  over: number;
  open: boolean;
}

export interface BallEvent {
  type?: "ball";
  id?: number;
  match_id?: string;
  game_id: number;
  seq: number;
  innings: number;
  over_num: number;
  ball_in_over: number;
  is_legal: boolean;
  runs_off_bat: number;
  extras: number;
  extra_type: ExtraType;
  is_wicket: boolean;
  wicket_type: WicketType | string | null;
  dismissed_batter: string | null;
  striker: string;
  non_striker: string;
  bowler: string;
  commentary: string | null;
  created_at?: string;
  scoreboard?: Scoreboard;
  prediction_window?: PredictionWindow;
}

export interface MatchSummary {
  id: string;
  title: string;
  team_a: string;
  team_b: string;
  status: "live" | "completed" | string;
  overs_limit: number;
  game_id: number;
  current_game_id?: number;
  last_seq: number;
  scoreboard: Scoreboard;
  prediction_window: PredictionWindow;
}

export interface LeaderboardEntry {
  user_id: number;
  name: string;
  points: number;
  predictions_count: number;
  exact_hits: number;
}

export interface ChatMessage {
  id: number;
  match_id: string;
  user_id: number;
  user_name: string;
  text: string;
  created_at: string;
}

export interface AuthResponse {
  token: string;
  user: User;
}

export interface BallsSnapshot {
  balls: BallEvent[];
  last_seq: number;
  scoreboard: Scoreboard;
  prediction_window?: PredictionWindow;
}

export interface MatchSnapshot {
  matchId: string;
  scoreboard: Scoreboard | null;
  predictionWindow: PredictionWindow | null;
  balls: BallEvent[];
  lastSeq: number;
  updatedAt: string;
}

export interface CommentaryEvent {
  type: "commentary";
  seq: number;
  commentary: string;
}

export interface ChatEvent extends ChatMessage {
  type: "chat";
}

export interface LeaderboardEvent {
  type: "leaderboard";
  leaderboard: LeaderboardEntry[];
}

export type WsMessage =
  | (BallEvent & { type: "ball" })
  | CommentaryEvent
  | ChatEvent
  | LeaderboardEvent;
