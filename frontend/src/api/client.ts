import type {
  AuthResponse,
  BallsSnapshot,
  ChatMessage,
  LeaderboardEntry,
  MatchSummary,
  PredictionBucket,
  User,
} from "../types";

const TOKEN_KEY = "krikbuzz_token";
const USER_KEY = "krikbuzz_user";

export class ApiError extends Error {
  status: number;
  /** Seconds to wait before retrying, parsed from `Retry-After` (null if absent). */
  retryAfter: number | null;
  detail: string;

  constructor(status: number, detail: string, retryAfter: number | null = null) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.retryAfter = retryAfter;
  }
}

/**
 * `Retry-After` is either a delta-seconds value ("7") or an HTTP-date. Normalize
 * both into whole seconds so the UI can drive a countdown.
 */
export function parseRetryAfter(header: string | null): number | null {
  if (!header) return null;
  const trimmed = header.trim();
  if (!trimmed) return null;
  const seconds = Number(trimmed);
  if (Number.isFinite(seconds)) return Math.max(0, Math.ceil(seconds));
  const date = Date.parse(trimmed);
  if (!Number.isNaN(date)) {
    return Math.max(0, Math.ceil((date - Date.now()) / 1000));
  }
  return null;
}

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function getStoredUser(): User | null {
  const raw = localStorage.getItem(USER_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as User;
  } catch {
    return null;
  }
}

export function persistAuth(token: string, user: User): void {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(USER_KEY, JSON.stringify(user));
}

export function clearAuth(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}

function detailFromBody(body: unknown, fallback: string): string {
  if (!body || typeof body !== "object") return fallback;
  const detail = (body as { detail?: unknown }).detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object" && "msg" in item) {
          return String((item as { msg: unknown }).msg);
        }
        return "";
      })
      .filter(Boolean)
      .join(" ");
  }
  return fallback;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (!headers.has("Content-Type") && init.body) {
    headers.set("Content-Type", "application/json");
  }
  const token = getStoredToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(path, { ...init, headers });
  const retryAfter = parseRetryAfter(response.headers.get("Retry-After"));

  if (response.status === 204) {
    return undefined as T;
  }

  const text = await response.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = text;
    }
  }

  if (!response.ok) {
    throw new ApiError(
      response.status,
      detailFromBody(body, response.statusText || "Request failed"),
      retryAfter,
    );
  }

  return body as T;
}

export async function signup(payload: {
  email: string;
  password: string;
  name: string;
}): Promise<AuthResponse> {
  return request<AuthResponse>("/api/auth/signup", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function login(payload: {
  email: string;
  password: string;
}): Promise<AuthResponse> {
  return request<AuthResponse>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getMatches(): Promise<MatchSummary[]> {
  const data = await request<{ matches: MatchSummary[] } | MatchSummary[]>("/api/matches");
  return Array.isArray(data) ? data : data.matches;
}

export async function getBalls(matchId: string, since = 0): Promise<BallsSnapshot> {
  return request<BallsSnapshot>(
    `/api/matches/${encodeURIComponent(matchId)}/balls?since=${since}`,
  );
}

export async function submitPrediction(
  matchId: string,
  payload: { innings: number; over: number; bucket: PredictionBucket },
): Promise<unknown> {
  return request(`/api/matches/${encodeURIComponent(matchId)}/predictions`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getLeaderboard(matchId: string): Promise<LeaderboardEntry[]> {
  const data = await request<{ leaderboard: LeaderboardEntry[] } | LeaderboardEntry[]>(
    `/api/matches/${encodeURIComponent(matchId)}/leaderboard`,
  );
  return Array.isArray(data) ? data : data.leaderboard;
}

export async function getChat(matchId: string): Promise<ChatMessage[]> {
  const data = await request<
    { messages?: ChatMessage[]; chat?: ChatMessage[] } | ChatMessage[]
  >(`/api/matches/${encodeURIComponent(matchId)}/chat`);
  if (Array.isArray(data)) return data;
  return data.messages ?? data.chat ?? [];
}

export async function sendChat(matchId: string, text: string): Promise<ChatMessage> {
  return request<ChatMessage>(`/api/matches/${encodeURIComponent(matchId)}/chat`, {
    method: "POST",
    body: JSON.stringify({ text }),
  });
}

export async function askMatch(matchId: string, question: string): Promise<string> {
  const data = await request<{ answer: string }>(
    `/api/matches/${encodeURIComponent(matchId)}/ask`,
    {
      method: "POST",
      body: JSON.stringify({ question }),
    },
  );
  return data.answer;
}

export async function triggerSimulate(matchId = "demo"): Promise<unknown> {
  return request(`/api/matches/${encodeURIComponent(matchId)}/simulate`, {
    method: "POST",
  });
}
