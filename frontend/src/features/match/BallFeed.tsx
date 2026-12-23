import { Fragment } from "react";
import { useMatchStore } from "../../stores/matchStore";
import type { BallEvent } from "../../types";

const CHIP_BASE =
  "caption-4 flex h-6 min-w-6 items-center justify-center rounded-md px-1.5 tabular-nums";

function badgeFor(ball: BallEvent): { label: string; className: string } | null {
  if (ball.is_wicket) return { label: "W", className: "bg-red-500 text-white" };
  if (ball.extra_type === "wide")
    return { label: "WD", className: "bg-amber-500 text-charcoal-900" };
  if (ball.extra_type === "noball")
    return { label: "NB", className: "bg-amber-500 text-charcoal-900" };
  if (ball.runs_off_bat === 6) return { label: "6", className: "bg-emerald-500 text-charcoal-900" };
  if (ball.runs_off_bat === 4) return { label: "4", className: "bg-sky-500 text-white" };
  return null;
}

function chipTone(ball: BallEvent): string {
  if (ball.is_wicket) return "bg-red-500/90 text-white";
  if (ball.extra_type === "wide" || ball.extra_type === "noball")
    return "bg-amber-500/90 text-charcoal-900";
  if (ball.runs_off_bat === 6) return "bg-emerald-500/90 text-charcoal-900";
  if (ball.runs_off_bat === 4) return "bg-sky-500/90 text-white";
  return "bg-slate-700 text-slate-100";
}

function chipLabel(ball: BallEvent): string {
  if (ball.is_wicket) return "W";
  if (ball.extra_type === "wide") return "WD";
  if (ball.extra_type === "noball") return "NB";
  return String(ball.runs_off_bat + ball.extras);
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

function isIllegalExtra(ball: BallEvent): boolean {
  return ball.extra_type === "wide" || ball.extra_type === "noball";
}

/**
 * `4.0` is nonsense for the first delivery of an over — a wide or no-ball at
 * `ball_in_over === 0` is still the first ball, so label it that way.
 */
function deliveryLabel(ball: BallEvent): string {
  if (isIllegalExtra(ball) && ball.ball_in_over === 0) {
    return `Over ${ball.over_num} · ${ball.extra_type === "wide" ? "Wide" : "No ball"}`;
  }
  return `${ball.over_num}.${ball.ball_in_over}`;
}

/** Compact position tag, e.g. `4.1 (WD)` when an illegal ball lands mid-over. */
function deliveryTag(ball: BallEvent): string | null {
  if (!isIllegalExtra(ball)) return null;
  // At `ball_in_over === 0` the label already says "Over 5 · Wide", so a tag
  // would just repeat itself.
  if (ball.ball_in_over === 0) return null;
  return `(${ball.extra_type === "wide" ? "WD" : "NB"})`;
}

function overRuns(balls: BallEvent[]): number {
  return balls.reduce((sum, ball) => sum + ball.runs_off_bat + ball.extras, 0);
}

function overWickets(balls: BallEvent[]): number {
  return balls.filter((ball) => ball.is_wicket).length;
}

function legalCount(balls: BallEvent[]): number {
  return balls.filter((ball) => ball.is_legal).length;
}

interface BallGroup {
  innings: number;
  overNum: number;
  balls: BallEvent[];
}

/** Walk the DESC feed and collect consecutive same-over runs. */
function groupByOver(balls: BallEvent[]): BallGroup[] {
  const groups: BallGroup[] = [];
  for (const ball of balls) {
    const current = groups[groups.length - 1];
    if (current && current.innings === ball.innings && current.overNum === ball.over_num) {
      current.balls.push(ball);
    } else {
      groups.push({ innings: ball.innings, overNum: ball.over_num, balls: [ball] });
    }
  }
  return groups;
}

function OverDivider({ group }: { group: BallGroup }) {
  // Mini chips read left-to-right in the order the balls were bowled.
  const chronological = [...group.balls].sort((a, b) => a.seq - b.seq);
  const runs = overRuns(group.balls);
  const wickets = overWickets(group.balls);

  return (
    <li className="list-none">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-slate-700/80 bg-slate-800/40 px-2.5 py-1.5">
        <span className="caption-4 uppercase tracking-wide text-slate-300">
          End of over {group.overNum}
        </span>
        <span className="caption-5 text-slate-500" aria-hidden="true">
          ·
        </span>
        <span className="caption-4 tabular-nums text-emerald-300">
          {runs} run{runs === 1 ? "" : "s"}
        </span>
        {wickets > 0 && (
          <>
            <span className="caption-5 text-slate-500" aria-hidden="true">
              ·
            </span>
            <span className="caption-4 tabular-nums text-red-300">
              {wickets} wkt{wickets === 1 ? "" : "s"}
            </span>
          </>
        )}
        <ol className="ml-auto flex flex-wrap gap-1" aria-label={`Over ${group.overNum} balls`}>
          {chronological.map((ball) => (
            <li key={ball.seq} className={`${CHIP_BASE} ${chipTone(ball)}`}>
              {chipLabel(ball)}
            </li>
          ))}
        </ol>
      </div>
    </li>
  );
}

function InningsBreakDivider({ finishedInnings, nextInnings }: { finishedInnings: number; nextInnings: number }) {
  return (
    <li className="list-none">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-2">
        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-400" aria-hidden="true" />
        <span className="caption-4 uppercase tracking-wide text-emerald-200">Innings break</span>
        <span className="caption-5 text-emerald-300/70">
          Innings {finishedInnings} complete · innings {nextInnings} begins
        </span>
      </div>
    </li>
  );
}

export function BallFeed() {
  const balls = useMatchStore((s) => s.balls);
  const lastUpdatedAt = useMatchStore((s) => s.lastUpdatedAt);
  const isSyncing = useMatchStore((s) => s.isSyncing);
  const loading = lastUpdatedAt === null && balls.length === 0;

  // `balls` is already stored seq DESC; sort defensively so dividers are right.
  const ordered = [...balls].sort((a, b) => b.seq - a.seq);
  const groups = groupByOver(ordered);

  return (
    <section
      aria-labelledby="feed-heading"
      className="flex h-full min-h-0 flex-col rounded-2xl bg-charcoal-800 p-4"
    >
      <div className="shrink-0">
        <div className="flex items-center justify-between gap-2">
          <h2 id="feed-heading" className="heading-6">
            Ball-by-ball
          </h2>
          {isSyncing && (
            <span className="caption-4 inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2 py-1 text-amber-300">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-400" aria-hidden="true" />
              Syncing…
            </span>
          )}
        </div>
        <p className="body-6 mt-1 text-slate-400">Newest deliveries first.</p>
      </div>

      {loading && (
        <ul className="mt-4 space-y-3" aria-hidden="true">
          {Array.from({ length: 5 }).map((_, index) => (
            <li key={index} className="h-16 animate-pulse rounded-xl bg-slate-800" />
          ))}
        </ul>
      )}

      {!loading && ordered.length === 0 && (
        <p className="body-6 mt-6 rounded-xl bg-charcoal-900 px-4 py-6 text-center text-slate-400">
          No balls yet. The live feed will appear as soon as the first delivery lands.
        </p>
      )}

      {!loading && ordered.length > 0 && (
        <ol className="mt-3 min-h-0 flex-1 space-y-2 overflow-y-auto scrollbar-none">
          {groups.map((group, groupIndex) => {
            const newer = groups[groupIndex - 1];
            const older = groups[groupIndex + 1];
            // Finished when 6 legal balls have landed, or when later balls
            // already belong to a following over of the same innings.
            const overFinished =
              legalCount(group.balls) >= 6 ||
              (Boolean(newer) && newer!.innings === group.innings && newer!.overNum !== group.overNum);
            const inningsChanged = Boolean(older) && older!.innings !== group.innings;

            return (
              <Fragment key={`over-${group.innings}-${group.overNum}`}>
                {group.balls.map((ball) => {
                  const badge = badgeFor(ball);
                  const tag = deliveryTag(ball);
                  return (
                    <li key={ball.seq} className="rounded-xl bg-charcoal-900 p-3">
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <p className="title-4">
                            {deliveryLabel(ball)} · {ball.bowler} to {ball.striker}
                            {tag && (
                              <span className="caption-5 ml-2 text-slate-500">{tag}</span>
                            )}
                          </p>
                          <p className="body-6 mt-1 text-slate-300">{outcomeText(ball)}</p>
                        </div>
                        {badge && (
                          <span
                            className={`caption-4 shrink-0 rounded-md px-2 py-1 ${badge.className}`}
                          >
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
                {overFinished && <OverDivider group={group} />}
                {inningsChanged && (
                  <InningsBreakDivider
                    finishedInnings={older!.innings}
                    nextInnings={group.innings}
                  />
                )}
              </Fragment>
            );
          })}
        </ol>
      )}
    </section>
  );
}
