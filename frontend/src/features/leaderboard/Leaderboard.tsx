import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { getLeaderboard } from "../../api/client";
import { useMatchStore } from "../../stores/matchStore";

export function Leaderboard() {
  const matchId = useMatchStore((s) => s.matchId);
  const entries = useMatchStore((s) => s.leaderboard);
  const setLeaderboard = useMatchStore((s) => s.setLeaderboard);

  const query = useQuery({
    queryKey: ["leaderboard", matchId],
    queryFn: () => getLeaderboard(matchId),
  });

  useEffect(() => {
    if (query.data) setLeaderboard(query.data);
  }, [query.data, setLeaderboard]);

  return (
    <section
      aria-labelledby="leaderboard-heading"
      className="flex flex-col rounded-xl bg-charcoal-800 p-3 lg:min-h-0 lg:flex-1 lg:overflow-y-auto"
    >
      <div className="shrink-0">
        <h2 id="leaderboard-heading" className="heading-6">
          Leaderboard
        </h2>
        <p className="body-6 mt-1 text-slate-400">
          10 points for an exact pick, 3 for one range off.
        </p>
      </div>

      {query.isLoading && entries.length === 0 && (
        <ul className="mt-4 space-y-2" aria-hidden="true">
          {Array.from({ length: 4 }).map((_, index) => (
            <li key={index} className="h-12 animate-pulse rounded-xl bg-slate-800" />
          ))}
        </ul>
      )}

      {query.isError && entries.length === 0 && (
        <p className="body-6 mt-4 rounded-lg bg-red-500/15 px-3 py-2 text-red-300" role="alert">
          Could not load the leaderboard.
        </p>
      )}

      {!query.isLoading && entries.length === 0 && !query.isError && (
        <p className="body-6 mt-4 rounded-xl bg-charcoal-900 px-4 py-6 text-center text-slate-400">
          No predictions scored yet.
        </p>
      )}

      {entries.length > 0 && (
        <ol className="mt-3 min-h-0 flex-1 space-y-2 overflow-y-auto scrollbar-none">
          {entries.map((entry, index) => (
            <li
              key={entry.user_id}
              className="flex items-center justify-between gap-3 rounded-xl bg-charcoal-900 px-3 py-2.5"
            >
              <div className="flex min-w-0 items-center gap-3">
                <span className="caption-4 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-slate-800 text-slate-200">
                  {index + 1}
                </span>
                <div className="min-w-0">
                  <p className="title-4 truncate">{entry.name}</p>
                  <p className="caption-5 text-slate-400">
                    {entry.exact_hits} exact · {entry.predictions_count} prediction{entry.predictions_count === 1 ? "" : "s"}
                  </p>
                </div>
              </div>
              <p className="title-3 shrink-0 tabular-nums text-emerald-300">{entry.points}</p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
