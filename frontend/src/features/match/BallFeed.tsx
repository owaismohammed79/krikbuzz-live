import { useMatchStore } from "../../stores/matchStore";
import type { BallEvent } from "../../types";

function badgeFor(ball: BallEvent): { label: string; className: string } | null {
  if (ball.is_wicket) return { label: "W", className: "bg-red-500 text-white" };
  if (ball.extra_type === "wide") return { label: "WD", className: "bg-amber-500 text-charcoal-900" };
  if (ball.extra_type === "noball") return { label: "NB", className: "bg-amber-500 text-charcoal-900" };
  if (ball.runs_off_bat === 6) return { label: "6", className: "bg-emerald-500 text-charcoal-900" };
  if (ball.runs_off_bat === 4) return { label: "4", className: "bg-sky-500 text-white" };
  return null;
}

function outcomeText(ball: BallEvent): string {
  if (ball.is_wicket) {
    return `Wicket${ball.wicket_type ? ` (${ball.wicket_type.replace("_", " ")})` : ""}`;
  }
  if (ball.extra_type === "wide") return `Wide · ${ball.extras}`;
  if (ball.extra_type === "noball") return `No ball · ${ball.runs_off_bat + ball.extras}`;
  const total = ball.runs_off_bat + ball.extras;
  if (total === 0) return "Dot ball";
  return `${total} run${total === 1 ? "" : "s"}`;
}

export function BallFeed() {
  const balls = useMatchStore((s) => s.balls);
  const lastUpdatedAt = useMatchStore((s) => s.lastUpdatedAt);
  const loading = lastUpdatedAt === null && balls.length === 0;

  return (
    <section aria-labelledby="feed-heading" className="rounded-2xl bg-charcoal-800 p-4">
      <h2 id="feed-heading" className="heading-6">
        Ball-by-ball
      </h2>
      <p className="body-6 mt-1 text-slate-400">Newest deliveries first.</p>

      {loading && (
        <ul className="mt-4 space-y-3" aria-hidden="true">
          {Array.from({ length: 5 }).map((_, index) => (
            <li key={index} className="h-16 animate-pulse rounded-xl bg-slate-800" />
          ))}
        </ul>
      )}

      {!loading && balls.length === 0 && (
        <p className="body-6 mt-6 rounded-xl bg-charcoal-900 px-4 py-6 text-center text-slate-400">
          No balls yet. The live feed will appear as soon as the first delivery lands.
        </p>
      )}

      {!loading && balls.length > 0 && (
        <ol className="mt-4 space-y-3">
          {balls.map((ball) => {
            const badge = badgeFor(ball);
            return (
              <li key={ball.seq} className="rounded-xl bg-charcoal-900 p-3">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <p className="title-4">
                      {ball.over_num}.{ball.ball_in_over} · {ball.bowler} to {ball.striker}
                    </p>
                    <p className="body-6 mt-1 text-slate-300">{outcomeText(ball)}</p>
                  </div>
                  {badge && (
                    <span className={`caption-4 rounded-md px-2 py-1 ${badge.className}`}>
                      {badge.label}
                    </span>
                  )}
                </div>
                <p className="body-6 mt-2 text-slate-400">
                  {ball.commentary ? ball.commentary : "Generating commentary..."}
                </p>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
