import { Radio, RefreshCw, WifiOff } from "lucide-react";
import { useMatchStore } from "../../stores/matchStore";
import type { BallEvent } from "../../types";

function formatUpdated(iso: string | null): string {
  if (!iso) return "Waiting for first update";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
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

const CHIP_BASE =
  "caption-4 flex h-6 min-w-6 items-center justify-center rounded-md px-1.5 tabular-nums";

export function Scoreboard() {
  const scoreboard = useMatchStore((s) => s.scoreboard);
  const balls = useMatchStore((s) => s.balls);
  const connectionStatus = useMatchStore((s) => s.connectionStatus);
  const isOfflineCached = useMatchStore((s) => s.isOfflineCached);
  const isSyncing = useMatchStore((s) => s.isSyncing);
  const lastUpdatedAt = useMatchStore((s) => s.lastUpdatedAt);
  const announcement = useMatchStore((s) => s.lastDeliveryAnnouncement);

  const chasing = Boolean(scoreboard && (scoreboard.innings === 2 || scoreboard.target != null));
  const latestBalls = [...balls].sort((a, b) => a.seq - b.seq).slice(-6);
  const lastSixChips =
    latestBalls.length > 0
      ? latestBalls.map(ballChip)
      : (scoreboard?.last_six ?? []).slice(-6).map(chipFromLabel);

  const syncing = connectionStatus === "live" && isSyncing;
  const statusLabel = syncing
    ? "Syncing…"
    : connectionStatus === "live"
      ? "Live"
      : connectionStatus === "reconnecting"
        ? "Reconnecting"
        : "Offline";

  const pillTone = syncing
    ? "bg-amber-500/15 text-amber-300 ring-amber-500/40"
    : connectionStatus === "live"
      ? "bg-emerald-500/15 text-emerald-300 ring-emerald-500/40"
      : connectionStatus === "reconnecting"
        ? "bg-amber-500/15 text-amber-300 ring-amber-500/40"
        : "bg-red-500/15 text-red-300 ring-red-500/40";

  const pillPulse = syncing || connectionStatus === "reconnecting";

  return (
    <section
      aria-label="Live scoreboard"
      className="sticky top-0 z-30 shrink-0 border-b border-slate-800 bg-charcoal-900/95 backdrop-blur"
    >
      <div className="mx-auto w-full max-w-7xl px-3 py-1.5 lg:px-4">
        <div className="rounded-xl border border-slate-800 bg-charcoal-800 px-3 py-1.5">
          {/* Row 1 — status · teams/innings · score · rates · updated */}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2 md:flex-nowrap">
            <span
              className={`caption-4 inline-flex shrink-0 items-center gap-1.5 rounded-full px-2 py-1 uppercase tracking-wide ring-1 ring-inset ${pillTone}`}
            >
              <span className="relative flex h-1.5 w-1.5" aria-hidden="true">
                {pillPulse && (
                  <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-current opacity-70" />
                )}
                <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-current" />
              </span>
              {connectionStatus === "offline" ? (
                <WifiOff className="h-3 w-3" aria-hidden="true" />
              ) : syncing ? (
                <RefreshCw className="h-3 w-3 animate-spin" aria-hidden="true" />
              ) : (
                <Radio className="h-3 w-3" aria-hidden="true" />
              )}
              {statusLabel}
            </span>

            <div className="min-w-0 flex-1">
              {!scoreboard ? (
                <div className="flex items-center gap-3" aria-hidden="true">
                  <span className="h-6 w-24 animate-pulse rounded-md bg-slate-700" />
                  <span className="h-4 w-32 animate-pulse rounded-md bg-slate-800" />
                </div>
              ) : (
                <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                  <p className="caption-4 truncate text-slate-400">
                    {scoreboard.batting_team ?? "Batting"} · Inns {scoreboard.innings ?? 1}
                    {scoreboard.bowling_team ? (
                      <span className="hidden sm:inline"> v {scoreboard.bowling_team}</span>
                    ) : null}
                  </p>
                  <p className="text-lg font-semibold leading-6 tabular-nums text-slate-50 lg:text-xl lg:leading-7">
                    {scoreboard.runs}/{scoreboard.wickets}
                    <span className="ml-2 text-sm font-medium text-slate-300">
                      ({scoreboard.overs} ov)
                    </span>
                  </p>
                </div>
              )}
            </div>

            {scoreboard && (
              <dl className="flex shrink-0 items-center gap-3 text-right">
                <div>
                  <dt className="caption-5 text-slate-500">RR</dt>
                  <dd className="title-4 tabular-nums text-slate-100">
                    {scoreboard.run_rate.toFixed(2)}
                  </dd>
                </div>
                {chasing && (
                  <>
                    <div>
                      <dt className="caption-5 text-slate-500">Target</dt>
                      <dd className="title-4 tabular-nums text-slate-100">
                        {scoreboard.target ?? "—"}
                      </dd>
                    </div>
                    <div>
                      <dt className="caption-5 text-slate-500">RRR</dt>
                      <dd className="title-4 tabular-nums text-amber-300">
                        {scoreboard.rrr != null ? scoreboard.rrr.toFixed(2) : "—"}
                      </dd>
                    </div>
                  </>
                )}
              </dl>
            )}

            <p className="caption-5 hidden shrink-0 text-slate-500 md:block">
              Updated {formatUpdated(lastUpdatedAt)}
            </p>
          </div>

          {/* Row 2 — batters · bowler · last six, one horizontal broadcast bar */}
          {scoreboard && (
            <div className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-1.5 border-t border-slate-800 pt-1.5 text-slate-300 md:grid-cols-3">
              <div className="min-w-0">
                <p className="caption-5 text-slate-500">Batters</p>
                <p className="caption-4 truncate text-slate-100">
                  {scoreboard.striker ?? "—"}
                  {scoreboard.striker_runs != null ? ` ${scoreboard.striker_runs}` : ""}
                  {scoreboard.striker_balls != null ? ` (${scoreboard.striker_balls})` : ""}
                  <span className="text-emerald-300"> *</span>
                  <span className="ml-2 text-slate-400">
                    {scoreboard.non_striker ?? "—"}
                    {scoreboard.non_striker_runs != null ? ` ${scoreboard.non_striker_runs}` : ""}
                    {scoreboard.non_striker_balls != null
                      ? ` (${scoreboard.non_striker_balls})`
                      : ""}
                  </span>
                </p>
              </div>
              <div className="min-w-0">
                <p className="caption-5 text-slate-500">Bowler</p>
                <p className="caption-4 truncate text-slate-100">
                  {scoreboard.bowler ?? "—"}
                  {scoreboard.bowler_figures && (
                    <span className="ml-2 text-slate-400">{scoreboard.bowler_figures}</span>
                  )}
                </p>
              </div>
              <div className="col-span-2 min-w-0 md:col-span-1 md:justify-self-end md:text-right">
                <p className="caption-5 text-slate-500">Last 6</p>
                <ol
                  className="mt-1 flex flex-wrap gap-1 md:justify-end"
                  aria-label="Last six deliveries"
                >
                  {lastSixChips.map((chip, index) => (
                    <li key={`${chip.label}-${index}`} className={`${CHIP_BASE} ${chip.tone}`}>
                      {chip.label}
                    </li>
                  ))}
                  {lastSixChips.length === 0 && (
                    <li className="caption-5 text-slate-500">No deliveries yet</li>
                  )}
                </ol>
              </div>
            </div>
          )}

          {(isOfflineCached || connectionStatus === "offline") && (
            <p className="caption-5 mt-1.5 flex items-center gap-1.5 text-amber-200/90">
              <WifiOff className="h-3 w-3 shrink-0" aria-hidden="true" />
              Showing cached data · last updated {formatUpdated(lastUpdatedAt)}
            </p>
          )}
        </div>

        <div className="sr-only" aria-live="polite" aria-atomic="true">
          {announcement}
        </div>
      </div>
    </section>
  );
}
