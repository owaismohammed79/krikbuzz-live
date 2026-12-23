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
    <div className="min-h-screen bg-charcoal-900 pb-24 lg:pb-8">
      <header className="border-b border-slate-800 px-4 py-4">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3">
          <div>
            <p className="caption-4 uppercase tracking-wide text-emerald-300">Krikbuzz Live</p>
            <h1 className="heading-6">{match?.title ?? "Demo Match Centre"}</h1>
            <p className="body-6 text-slate-400">
              {match ? `${match.team_a} vs ${match.team_b}` : "Always-on demo channel"}
            </p>
          </div>
          <AuthModal />
        </div>
      </header>

      <Scoreboard />

      <main className="mx-auto max-w-6xl px-4 py-4">
        <div className="hidden gap-4 lg:grid lg:grid-cols-3">
          <BallFeed />
          <div className="space-y-4">
            <PredictionsPanel />
            <Leaderboard />
          </div>
          <div className="space-y-4">
            <FanChat />
            <AskMatch />
          </div>
        </div>

        <div className="lg:hidden">
          {tab === "feed" && <BallFeed />}
          {tab === "predict" && (
            <div className="space-y-4">
              <PredictionsPanel />
              <Leaderboard />
            </div>
          )}
          {tab === "chat" && <FanChat />}
          {tab === "ask" && <AskMatch />}
        </div>
      </main>

      <nav
        aria-label="Match centre"
        className="fixed inset-x-0 bottom-0 z-40 border-t border-slate-800 bg-charcoal-900/95 px-2 py-2 backdrop-blur lg:hidden"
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
                  className={`flex w-full flex-col items-center gap-1 rounded-lg px-2 py-2 ${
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
