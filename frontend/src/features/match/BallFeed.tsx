import { Fragment } from "react";
import { useMatchStore } from "../../stores/matchStore";
import type { BallEvent } from "../../types";

function outcome(ball: BallEvent) {
  const runs = ball.runs_off_bat + ball.extras;
  if (ball.is_wicket) return `Wicket · ${ball.dismissed_batter ?? ball.striker} out`;
  if (ball.extra_type === "wide") return `Wide · ${runs}`;
  if (ball.extra_type === "noball") return `No ball · ${runs}`;
  if (ball.extra_type === "bye") return `${runs} bye${runs === 1 ? "" : "s"}`;
  if (ball.extra_type === "legbye") return `${runs} leg bye${runs === 1 ? "" : "s"}`;
  return runs === 0 ? "Dot ball" : `${runs} run${runs === 1 ? "" : "s"}`;
}

function groupByOver(balls: BallEvent[]) {
  const groups: BallEvent[][] = [];
  for (const ball of balls) {
    const group = groups[groups.length - 1];
    if (group && group[0].innings === ball.innings && group[0].over_num === ball.over_num) {
      group.push(ball);
    } else {
      groups.push([ball]);
    }
  }
  return groups;
}

export function BallFeed() {
  const balls = useMatchStore((s) => s.balls);
  const status = useMatchStore((s) => s.connectionStatus);
  const groups = groupByOver(balls);

  return (
    <section aria-labelledby="feed-heading" className="flex h-full min-h-0 flex-col rounded-xl bg-charcoal-800 p-3">
      <h2 id="feed-heading" className="heading-6">Ball-by-ball</h2>
      {!balls.length && (
        <p className="body-6 mt-4 text-slate-400">
          {status === "offline" ? "No deliveries saved." : status === "live" ? "Waiting for the first ball…" : "Loading deliveries…"}
        </p>
      )}
      <ol className="mt-2 min-h-0 flex-1 overflow-y-auto pr-3" aria-label="Newest deliveries first">
        {groups.map((group, i) => {
          const latest = group[0];
          const runs = group.reduce((sum, b) => sum + b.runs_off_bat + b.extras, 0);
          const wickets = group.filter((b) => b.is_wicket).length;
          const end = group.filter((b) => b.is_legal).length === 6;
          return (
            <Fragment key={`${latest.game_id}-${latest.innings}-${latest.over_num}`}>
              {i > 0 && groups[i - 1][0].innings !== latest.innings && (
                <li className="title-4 py-3 text-center text-emerald-300">End of innings {latest.innings}</li>
              )}
              {end && (
                <li className="caption-4 flex justify-between rounded-md bg-slate-700 px-3 py-2 text-slate-100">
                  <span>End of over {latest.over_num}</span>
                  <span>{runs} run{runs === 1 ? "" : "s"} · {wickets} wkt{wickets === 1 ? "" : "s"}</span>
                </li>
              )}
              {group.map((ball) => (
                <li key={ball.seq} className="border-b border-slate-800 py-3">
                  <div className="title-4 flex items-baseline justify-between gap-2">
                    <span className="shrink-0 tabular-nums text-slate-300">
                      {ball.is_legal ? `Over ${ball.over_num} · Ball ${ball.ball_in_over}` : `Over ${ball.over_num}`}
                    </span>
                    <span className={ball.is_wicket ? "text-red-300" : "text-emerald-300"}>{outcome(ball)}</span>
                  </div>
                  <p className="title-4 mt-1">{ball.bowler} to {ball.striker}</p>
                  <p className="body-6 mt-1 text-slate-400">{ball.commentary || "Commentary pending…"}</p>
                </li>
              ))}
            </Fragment>
          );
        })}
      </ol>
    </section>
  );
}
