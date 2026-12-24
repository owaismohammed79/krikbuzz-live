import { useMutation } from "@tanstack/react-query";
import { ApiError, submitPrediction } from "../../api/client";
import { useMatchStore } from "../../stores/matchStore";
import type { PredictionBucket, PredictionWindow } from "../../types";

const BUCKETS: PredictionBucket[] = ["0-5", "6-10", "11+"];

export function PredictionsPanel() {
  const window = useMatchStore((s) => s.predictionWindow);
  const user = useMatchStore((s) => s.user);
  return (
    <section aria-labelledby="predict-heading" className="shrink-0 rounded-xl bg-charcoal-800 p-3">
      <h2 id="predict-heading" className="heading-6">Predict the over</h2>
      {window ? (
        <Pick
          key={`${user?.id}-${window.game_id}-${window.innings}-${window.over}`}
          target={window}
        />
      ) : (
        <p className="body-6 mt-2 text-slate-400">Waiting for the next over…</p>
      )}
    </section>
  );
}

function Pick({ target }: { target: PredictionWindow }) {
  const matchId = useMatchStore((s) => s.matchId);
  const user = useMatchStore((s) => s.user);
  const live = useMatchStore((s) => s.connectionStatus === "live" && !s.isSyncing);
  const pick = useMutation({
    mutationFn: (bucket: PredictionBucket) =>
      submitPrediction(matchId, { innings: target.innings, over: target.over, bucket }),
  });

  const locked = !target.open || pick.isSuccess || (pick.error instanceof ApiError && pick.error.status === 409);

  return (
    <>
      <p className="body-6 mt-1 text-slate-300">
        Innings {target.innings} · Over {target.over} · Runs
      </p>
      <div className="mt-3 grid grid-cols-3 gap-2">
        {BUCKETS.map((bucket) => (
          <button
            key={bucket}
            type="button"
            disabled={!user || !live || locked || pick.isPending}
            onClick={() => pick.mutate(bucket)}
            className={`button-sm rounded-lg py-3 disabled:cursor-not-allowed ${
              pick.isSuccess && pick.variables === bucket
                ? "bg-emerald-400 text-charcoal-900"
                : "bg-slate-700 text-slate-100 disabled:opacity-60"
            }`}
          >
            {bucket}
          </button>
        ))}
      </div>
      <p className="body-6 mt-2 min-h-5 text-slate-300" role="status">
        {pick.isSuccess ? `Locked in · ${pick.variables} runs`
          : pick.isPending ? "Saving your pick…"
          : pick.isError ? (pick.error instanceof ApiError ? pick.error.detail : "Could not save your pick.")
          : locked ? "Predictions closed"
          : !live ? "Waiting for live updates…"
          : !user ? "Sign in to predict." : "Pick before the first ball."}
      </p>
    </>
  );
}
