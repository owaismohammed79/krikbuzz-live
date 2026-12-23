import { Radio, WifiOff } from "lucide-react";
import { useMatchStore } from "../../stores/matchStore";
import type { BallEvent } from "../../types";

function formatUpdated(iso: string | null): string {
  if (!iso) return "Waiting for first update";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString();
}

function ballChip(ball: BallEvent): { label: string; tone: string } {
  if (ball.is_wicket) return { label: "W", tone: "bg-red-500 text-white" };
  if (ball.extra_type === "wide") return { label: "WD", tone: "bg-amber-500 text-charcoal-900" };
  if (ball.extra_type === "noball") return { label: "NB", tone: "bg-amber-500 text-charcoal-900" };
  const total = ball.runs_off_bat + ball.extras;
  if (ball.runs_off_bat === 6) return { label: "6", tone: "bg-emerald-500 text-charcoal-900" };
  if (ball.runs_off_bat === 4) return { label: "4", tone: "bg-sky-500 text-white" };
  return { label: String(total), tone: "bg-slate-700 text-slate-100" };
}

function chipFromLabel(label: string): { label: string; tone: string } {
  if (label === "W") return { label, tone: "bg-red-500 text-white" };
  if (label === "4") return { label, tone: "bg-sky-500 text-white" };
  if (label === "6") return { label, tone: "bg-emerald-500 text-charcoal-900" };
  if (label === "WD" || label === "NB") return { label, tone: "bg-amber-500 text-charcoal-900" };
  return { label, tone: "bg-slate-700 text-slate-100" };
}

export function Scoreboard() {
  const scoreboard = useMatchStore((s) => s.scoreboard);
  const balls = useMatchStore((s) => s.balls);
  const connectionStatus = useMatchStore((s) => s.connectionStatus);
  const isOfflineCached = useMatchStore((s) => s.isOfflineCached);
  const lastUpdatedAt = useMatchStore((s) => s.lastUpdatedAt);
  const announcement = useMatchStore((s) => s.lastDeliveryAnnouncement);

  const chasing = Boolean(scoreboard && (scoreboard.innings === 2 || scoreboard.target != null));
  const latestBalls = [...balls].sort((a, b) => a.seq - b.seq).slice(-6);
  const lastSixChips =
    latestBalls.length > 0
      ? latestBalls.map(ballChip)
      : (scoreboard?.last_six ?? []).slice(-6).map(chipFromLabel);

  const statusLabel =
    connectionStatus === "live"
      ? "Live"
      : connectionStatus === "reconnecting"
        ? "Reconnecting"
        : "Offline";

  return (
    <section
      aria-label="Live scoreboard"
      className="sticky top-0 z-30 border-b border-slate-800 bg-charcoal-900/95 px-4 py-4 backdrop-blur"
    >
      <div className="mx-auto max-w-6xl rounded-2xl bg-charcoal-800 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <span
              className={`h-2.5 w-2.5 rounded-full ${
                connectionStatus === "live" ? "bg-emerald-400" : "bg-slate-500"
              }`}
              aria-hidden="true"
            />
            <span className="caption-4 inline-flex items-center gap-1 uppercase tracking-wide text-emerald-300">
              {connectionStatus === "offline" ? (
                <WifiOff className="h-3.5 w-3.5 text-amber-300" aria-hidden="true" />
              ) : (
                <Radio className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {statusLabel}
            </span>
            {(isOfflineCached || connectionStatus === "offline") && (
              <span className="caption-4 rounded-md bg-amber-500/20 px-2 py-1 text-amber-200">
                Offline · Last Updated {formatUpdated(lastUpdatedAt)}
              </span>
            )}
          </div>
          <p className="caption-5 text-slate-400">Last updated {formatUpdated(lastUpdatedAt)}</p>
        </div>

        {!scoreboard ? (
          <div className="mt-4 space-y-3" aria-hidden="true">
            <div className="h-8 w-40 animate-pulse rounded-lg bg-slate-700" />
            <div className="h-4 w-56 animate-pulse rounded-lg bg-slate-800" />
          </div>
        ) : (
          <>
            <div className="mt-4 flex flex-wrap items-end justify-between gap-4">
              <div>
                <p className="caption-4 text-slate-400">
                  {scoreboard.batting_team ?? "Batting"} · Innings {scoreboard.innings ?? 1}
                </p>
                <p className="heading-5 mt-1 tabular-nums">
                  {scoreboard.runs}/{scoreboard.wickets}
                  <span className="title-2 ml-3 text-slate-300">({scoreboard.overs} ov)</span>
                </p>
              </div>
              <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-right sm:grid-cols-3">
                <div>
                  <dt className="caption-5 text-slate-400">Run rate</dt>
                  <dd className="title-3 tabular-nums">{scoreboard.run_rate.toFixed(2)}</dd>
                </div>
                {chasing && (
                  <>
                    <div>
                      <dt className="caption-5 text-slate-400">Target</dt>
                      <dd className="title-3 tabular-nums">{scoreboard.target ?? "—"}</dd>
                    </div>
                    <div>
                      <dt className="caption-5 text-slate-400">RRR</dt>
                      <dd className="title-3 tabular-nums">
                        {scoreboard.rrr != null ? scoreboard.rrr.toFixed(2) : "—"}
                      </dd>
                    </div>
                  </>
                )}
              </dl>
            </div>

            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <div className="rounded-xl bg-charcoal-900 p-3">
                <p className="caption-5 text-slate-400">Batters</p>
                <p className="title-4 mt-1">
                  {scoreboard.striker ?? "—"}
                  {scoreboard.striker_runs != null ? ` ${scoreboard.striker_runs}` : ""}
                  {scoreboard.striker_balls != null ? ` (${scoreboard.striker_balls})` : ""} *
                </p>
                <p className="body-6 text-slate-300">
                  {scoreboard.non_striker ?? "—"}
                  {scoreboard.non_striker_runs != null ? ` ${scoreboard.non_striker_runs}` : ""}
                  {scoreboard.non_striker_balls != null ? ` (${scoreboard.non_striker_balls})` : ""}
                </p>
              </div>
              <div className="rounded-xl bg-charcoal-900 p-3">
                <p className="caption-5 text-slate-400">Bowler</p>
                <p className="title-4 mt-1">{scoreboard.bowler ?? "—"}</p>
                {scoreboard.bowler_figures && (
                  <p className="body-6 text-slate-300">{scoreboard.bowler_figures}</p>
                )}
              </div>
            </div>

            <div className="mt-4">
              <p className="caption-5 mb-2 text-slate-400">Last 6 balls</p>
              <ol className="flex flex-wrap gap-2" aria-label="Last six deliveries">
                {lastSixChips.map((chip, index) => (
                  <li
                    key={`${chip.label}-${index}`}
                    className={`caption-4 flex h-8 min-w-8 items-center justify-center rounded-lg px-2 ${chip.tone}`}
                  >
                    {chip.label}
                  </li>
                ))}
                {lastSixChips.length === 0 && (
                  <li className="caption-5 text-slate-500">No deliveries yet</li>
                )}
              </ol>
            </div>
          </>
        )}

        <div className="sr-only" aria-live="polite" aria-atomic="true">
          {announcement}
        </div>
      </div>
    </section>
  );
}
