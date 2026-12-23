import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { ApiError, submitPrediction } from "../../api/client";
import { useMatchStore } from "../../stores/matchStore";
import type { PredictionBucket } from "../../types";

const BUCKETS: PredictionBucket[] = ["0-5", "6-10", "11+"];

export function PredictionsPanel() {
  const matchId = useMatchStore((s) => s.matchId);
  const windowState = useMatchStore((s) => s.predictionWindow);
  const user = useMatchStore((s) => s.user);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [selected, setSelected] = useState<PredictionBucket | null>(null);

  const mutation = useMutation({
    mutationFn: (bucket: PredictionBucket) => {
      if (!windowState) throw new Error("No prediction window");
      return submitPrediction(matchId, {
        innings: windowState.innings,
        over: windowState.over,
        bucket,
      });
    },
    onSuccess: (_data, bucket) => {
      setSelected(bucket);
      setFeedback(`Prediction locked in: ${bucket} runs.`);
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        setFeedback(error.detail || "This over is locked or you already predicted.");
        return;
      }
      if (error instanceof ApiError && error.status === 401) {
        setFeedback("Sign in to submit a prediction.");
        return;
      }
      setFeedback(error instanceof ApiError ? error.detail : "Could not submit prediction.");
    },
  });

  const open = Boolean(windowState?.open);

  return (
    <section
      aria-labelledby="predict-heading"
      className="rounded-2xl bg-charcoal-800 p-4"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id="predict-heading" className="heading-6">
            Predict the over
          </h2>
          <p className="body-6 mt-1 text-slate-400">
            {windowState
              ? `Next eligible over: innings ${windowState.innings}, over ${windowState.over}`
              : "Waiting for the prediction window."}
          </p>
        </div>
        <span
          className={`caption-4 shrink-0 rounded-md px-2 py-1 ${
            open ? "bg-emerald-500/20 text-emerald-300" : "bg-slate-700 text-slate-300"
          }`}
        >
          {open ? "Open" : "Locked"}
        </span>
      </div>

      {!user && (
        <p className="body-6 mt-3 rounded-lg bg-slate-800 px-3 py-2 text-slate-300">
          Sign in to lock a prediction for the next over.
        </p>
      )}

      <div className="mt-3 grid grid-cols-3 gap-2">
        {BUCKETS.map((bucket) => (
          <button
            key={bucket}
            type="button"
            disabled={!user || !open || mutation.isPending}
            onClick={() => {
              setFeedback(null);
              mutation.mutate(bucket);
            }}
            className={`button-sm rounded-lg px-3 py-2 ${
              selected === bucket
                ? "bg-emerald-500 text-charcoal-900"
                : "bg-slate-800 text-slate-100"
            } disabled:cursor-not-allowed disabled:opacity-50`}
          >
            {bucket}
          </button>
        ))}
      </div>

      {feedback && (
        <p className="body-6 mt-3 rounded-lg bg-slate-800 px-3 py-2 text-slate-200" role="status">
          {feedback}
        </p>
      )}
    </section>
  );
}
