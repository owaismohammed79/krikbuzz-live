import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { MessageCircle, Radio, Sparkles, Target } from "lucide-react";
import { getMatches, getStoredToken, getStoredUser } from "./api/client";
import { AuthModal } from "./features/auth/AuthModal";
import { AskMatch } from "./features/ask/AskMatch";
import { FanChat } from "./features/chat/FanChat";
import { Leaderboard } from "./features/leaderboard/Leaderboard";
import { BallFeed } from "./features/match/BallFeed";
import { Scoreboard } from "./features/match/Scoreboard";
import { PredictionsPanel } from "./features/predictions/PredictionsPanel";
import { useMatchWs } from "./hooks/useMatchWs";
import { useMatchStore } from "./stores/matchStore";

type TabId = "feed" | "predict" | "chat" | "ask";

const TABS: { id: TabId; label: string; icon: typeof Radio }[] = [
  { id: "feed", label: "Feed", icon: Radio },
  { id: "predict", label: "Predict", icon: Target },
  { id: "chat", label: "Chat", icon: MessageCircle },
  { id: "ask", label: "Ask", icon: Sparkles },
];

export default function App() {
  const [tab, setTab] = useState<TabId>("feed");
  const setAuth = useMatchStore((s) => s.setAuth);
  const setMatchId = useMatchStore((s) => s.setMatchId);
  const setPredictionWindow = useMatchStore((s) => s.setPredictionWindow);
  const matchId = useMatchStore((s) => s.matchId);

  useEffect(() => {
    const token = getStoredToken();
    const user = getStoredUser();
    if (token && user) setAuth(token, user);
  }, [setAuth]);

  const matchesQuery = useQuery({
    queryKey: ["matches"],
    queryFn: getMatches,
  });

  const match = matchesQuery.data?.find((item) => item.id === "demo") ?? matchesQuery.data?.[0];

  useEffect(() => {
    if (match?.id) setMatchId(match.id);
    if (match?.prediction_window) setPredictionWindow(match.prediction_window);
  }, [match, setMatchId, setPredictionWindow]);

  useMatchWs(match?.id ?? matchId);

  return (
    <div className="flex h-[100dvh] flex-col overflow-hidden bg-charcoal-900">
      <header className="shrink-0 border-b border-slate-800 px-3 py-2.5 lg:px-4">
        <div className="mx-auto flex w-full max-w-7xl items-center justify-between gap-3">
          <div className="min-w-0">
            <p className="caption-4 uppercase tracking-wide text-emerald-300">Krikbuzz Live</p>
            <h1 className="title-3 truncate lg:heading-6">{match?.title ?? "Demo Match Centre"}</h1>
            <p className="caption-5 truncate text-slate-400 lg:body-6">
              {match ? `${match.team_a} vs ${match.team_b}` : "Always-on demo channel"}
            </p>
          </div>
          <div className="shrink-0">
            <AuthModal />
          </div>
        </div>
      </header>

      <Scoreboard />

      {/* Desktop: fixed broadcast dashboard. Mobile: the active tab owns the scroll. */}
      <main className="mx-auto w-full min-h-0 max-w-7xl flex-1 overflow-hidden px-3 pt-3 lg:grid lg:min-h-0 lg:grid-cols-3 lg:gap-4 lg:overflow-hidden lg:px-4 lg:pb-3">
        {/* Column 1 — ball-by-ball, scrolls internally. */}
        <div className="hidden min-h-0 flex-col lg:flex">
          <BallFeed />
        </div>

        {/* Column 2 — compact predictions on top, leaderboard takes the rest. */}
        <div className="hidden min-h-0 flex-col gap-3 lg:flex">
          <div className="shrink-0">
            <PredictionsPanel />
          </div>
          <div className="min-h-0 flex-1">
            <Leaderboard />
          </div>
        </div>

        {/* Column 3 — chat fills, Ask the Match stays visible at the bottom. */}
        <div className="hidden min-h-0 flex-col gap-3 lg:flex">
          <div className="min-h-0 flex-1">
            <FanChat />
          </div>
          <div className="max-h-[38%] shrink-0 overflow-y-auto scrollbar-none">
            <AskMatch />
          </div>
        </div>

        {/* Mobile — one panel per tab. Chat gets the exact remaining height so
            its input bar is always visible above the bottom nav. */}
        <div className="h-full min-h-0 lg:hidden">
          {tab === "feed" && (
            <div className="h-full min-h-0 pb-2">
              <BallFeed />
            </div>
          )}
          {tab === "predict" && (
            <div className="h-full min-h-0 space-y-3 overflow-y-auto pb-2 scrollbar-none">
              <PredictionsPanel />
              <Leaderboard />
            </div>
          )}
          {tab === "chat" && (
            <div className="h-full min-h-0 pb-2">
              <FanChat />
            </div>
          )}
          {tab === "ask" && (
            <div className="h-full min-h-0 overflow-y-auto pb-2 scrollbar-none">
              <AskMatch />
            </div>
          )}
        </div>
      </main>

      <nav
        aria-label="Match centre"
        className="z-40 shrink-0 border-t border-slate-800 bg-charcoal-900/95 px-2 py-2 backdrop-blur lg:hidden"
      >
        <ul className="mx-auto grid max-w-6xl grid-cols-4 gap-1">
          {TABS.map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => setTab(item.id)}
                  aria-current={active ? "page" : undefined}
                  className={`flex w-full flex-col items-center gap-1 rounded-lg px-2 py-1.5 ${
                    active ? "bg-slate-800 text-emerald-300" : "text-slate-400"
                  }`}
                >
                  <Icon className="h-5 w-5" aria-hidden="true" />
                  <span className="caption-4">{item.label}</span>
                </button>
              </li>
            );
          })}
        </ul>
      </nav>
    </div>
  );
}
