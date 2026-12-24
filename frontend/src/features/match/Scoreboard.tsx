import { useMatchStore } from "../../stores/matchStore";

function chipColor(label: string) {
  if (label === "W") return "bg-red-400 text-charcoal-900";
  if (label === "4") return "bg-sky-300 text-charcoal-900";
  if (label === "6") return "bg-emerald-300 text-charcoal-900";
  if (/Wd|Nb/i.test(label)) return "bg-amber-300 text-charcoal-900";
  return "bg-slate-700 text-slate-100";
}

export function Scoreboard() {
  const score = useMatchStore((s) => s.scoreboard);
  const connection = useMatchStore((s) => s.connectionStatus);
  const syncing = useMatchStore((s) => s.isSyncing);
  const updated = useMatchStore((s) => s.lastUpdatedAt);
  const announcement = useMatchStore((s) => s.lastDeliveryAnnouncement);
  const status = connection === "offline" ? "Offline"
    : connection === "reconnecting" ? "Reconnecting" : syncing ? "Syncing…" : "Live";

  return (
    <section aria-label="Live scoreboard" className="shrink-0 border-y border-slate-700 bg-slate-800/60">
      <div className="mx-auto grid max-w-7xl items-center gap-x-6 gap-y-2 px-3 py-3 tabular-nums lg:grid-cols-[1fr_1fr_auto] lg:px-4">
        <div>
          <div className="flex items-center justify-between gap-2 text-xs font-medium text-slate-300 lg:justify-start">
            <span>
              {score ? `${score.batting_team} vs ${score.bowling_team} · Innings ${score.innings}`
                : connection === "offline" ? "No saved score" : "Connecting to match…"}
            </span>
            <span role="status" className={status === "Live" ? "text-emerald-300" : "text-amber-300"}>
              ● {status}
            </span>
          </div>
          <div className="mt-1 flex items-baseline gap-3">
            <strong className="text-3xl font-bold tracking-tight">
              {score ? `${score.runs}/${score.wickets}` : "—"}
            </strong>
            <span className="title-4">{score?.overs ?? "—"} ov</span>
            <span className="body-6 text-slate-300">RR {score?.run_rate.toFixed(2) ?? "—"}</span>
          </div>
        </div>
        <div className="space-y-1 text-sm">
          <p className="font-medium">
            {score?.striker ?? "—"}<span className="text-emerald-300"> *</span>
            <span className="ml-3 text-slate-300">{score?.non_striker}</span>
          </p>
          <p className="text-xs text-slate-300">Bowling · {score?.bowler ?? "—"}</p>
          <p className="min-h-4 text-xs font-medium text-emerald-300" role="status">
            {score?.result_text ?? (score?.target != null
              ? `Need ${score.required_runs} · Target ${score.target} · Required RR ${score.required_run_rate?.toFixed(2) ?? "—"}`
              : "Setting the target")}
          </p>
        </div>
        <div className="flex items-center justify-between gap-2 lg:flex-col lg:items-end">
          <span className="caption-5 text-slate-300">Last 6</span>
          <ol className="flex min-h-6 gap-1" aria-label="Last six deliveries">
            {score?.last_six?.map((label, i) => (
              <li key={i} className={`caption-4 grid h-6 min-w-6 place-items-center rounded-md px-1 ${chipColor(label)}`}>
                {label}
              </li>
            ))}
            {!score?.last_six?.length && <li className="caption-5 self-center text-slate-400">No balls yet</li>}
          </ol>
        </div>
        {connection !== "live" && score && updated && (
          <p className="caption-5 text-amber-200 lg:col-span-full">
            Last updated {new Date(updated).toLocaleTimeString()}
          </p>
        )}
      </div>
      <div className="sr-only" aria-live="polite" aria-atomic="true">{announcement}</div>
    </section>
  );
}
