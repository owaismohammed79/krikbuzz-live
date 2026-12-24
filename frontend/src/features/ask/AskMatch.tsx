import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { ApiError, askMatch } from "../../api/client";
import { useMatchStore } from "../../stores/matchStore";

export function AskMatch() {
  const matchId = useMatchStore((s) => s.matchId);
  const [question, setQuestion] = useState("");
  const gameId = useMatchStore((s) => s.scoreboard?.game_id);
  const ask = useMutation({
    mutationFn: ({ text }: { text: string; gameId: number }) => askMatch(matchId, text),
  });
  const current = ask.variables?.gameId === gameId;
  const loading = current && ask.isPending;

  return (
    <section aria-labelledby="ask-heading" className="flex h-full min-h-0 flex-col rounded-xl bg-charcoal-800 p-3">
      <h2 id="ask-heading" className="title-3">Ask the match</h2>
      <form className="mt-2 flex items-center gap-2" onSubmit={(event) => {
        event.preventDefault();
        if (gameId && !loading && question.trim()) ask.mutate({ gameId, text: question.trim() });
      }}>
        <label className="sr-only" htmlFor="ask-input">Question</label>
        <input
          id="ask-input"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          maxLength={300}
          placeholder="Who is the top scorer?"
          className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-charcoal-900 px-3 py-2 lg:text-sm"
        />
        <button
          type="submit"
          disabled={!gameId || loading || !question.trim()}
          className="button-sm h-10 w-16 shrink-0 rounded-lg bg-emerald-400 text-charcoal-900 disabled:opacity-60"
        >
          {loading ? "…" : "Ask"}
        </button>
      </form>
      <div className="body-6 mt-2 min-h-0 overflow-y-auto break-words" role="status">
        {current && (loading ? "Checking the scorecard…" : ask.error ? (
          <p className="text-red-300">{ask.error instanceof ApiError ? ask.error.detail : "Could not answer that question."}</p>
        ) : ask.data)}
      </div>
    </section>
  );
}
