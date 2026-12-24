import { useEffect, useState } from "react";
import { MessageCircle, Radio, Search, Target } from "lucide-react";
import { getStoredToken, getStoredUser } from "./api/client";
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
  { id: "ask", label: "Ask", icon: Search },
];

export default function App() {
  const [tab, setTab] = useState<TabId>("feed");
  const setAuth = useMatchStore((s) => s.setAuth);
  useMatchWs("demo");

  useEffect(() => {
    const token = getStoredToken();
    const user = getStoredUser();
    if (token && user) setAuth(token, user);
  }, [setAuth]);

  return (
    <div className="flex h-[100dvh] flex-col overflow-y-auto">
      <header className="mx-auto flex w-full max-w-7xl shrink-0 items-center justify-between gap-2 px-3 py-2 lg:px-4">
        <h1 className="shrink-0 text-lg font-bold tracking-tight">
          Krikbuzz <span className="text-emerald-300">Live</span>
          <span className="caption-5 block tracking-normal text-slate-400 sm:ml-3 sm:inline">Simulated match</span>
        </h1>
        <AuthModal />
      </header>

      <Scoreboard />

      <main className="mx-auto grid min-h-56 w-full max-w-7xl flex-1 lg:min-h-[390px] grid-rows-[minmax(0,1fr)] gap-3 px-3 py-2 lg:grid-cols-[1.2fr_0.9fr_1fr] lg:grid-rows-[minmax(0,1fr)_clamp(148px,22dvh,200px)] lg:px-4 lg:py-3">
        <div className={`min-h-0 min-w-0 lg:row-span-2 lg:block ${tab === "feed" ? "" : "hidden"}`}>
          <BallFeed />
        </div>
        <div className={`min-h-0 min-w-0 flex-col gap-3 overflow-y-auto lg:row-span-2 lg:flex ${tab === "predict" ? "flex" : "hidden"}`}>
          <PredictionsPanel />
          <Leaderboard />
        </div>
        <div className={`min-h-0 min-w-0 lg:block ${tab === "chat" ? "" : "hidden"}`}>
          <FanChat />
        </div>
        <div className={`min-h-0 min-w-0 lg:block ${tab === "ask" ? "" : "hidden"}`}>
          <AskMatch />
        </div>
      </main>

      <nav
        aria-label="Match centre"
        className="sticky bottom-0 z-40 shrink-0 border-t border-slate-800 bg-charcoal-900/95 px-2 py-2 backdrop-blur lg:hidden"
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
