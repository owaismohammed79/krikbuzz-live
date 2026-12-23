import { FormEvent, useState } from "react";
import { ApiError, askMatch } from "../../api/client";
import { useMatchStore } from "../../stores/matchStore";

export function AskMatch() {
  const matchId = useMatchStore((s) => s.matchId);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || loading) return;
    setLoading(true);
    setError(null);
    try {
      const result = await askMatch(matchId, trimmed);
      setAnswer(result);
    } catch (err) {
      setAnswer(null);
      setError(err instanceof ApiError ? err.detail : "Could not answer that question.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-labelledby="ask-heading" className="rounded-2xl bg-charcoal-800 p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id="ask-heading" className="heading-6">
            Ask the match
          </h2>
          <p className="body-6 mt-1 text-slate-400">
            Grounded in live data — scores, players, this game.
          </p>
        </div>
      </div>

      <form className="mt-3 flex items-end gap-2" onSubmit={(event) => void onSubmit(event)}>
        <label className="sr-only" htmlFor="ask-input">
          Question
        </label>
        <input
          id="ask-input"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          maxLength={300}
          placeholder="Who is scoring fastest?"
          className="body-6 min-w-0 flex-1 rounded-lg border border-slate-700 bg-charcoal-900 px-3 py-2 text-slate-100"
        />
        <button
          type="submit"
          disabled={loading || question.trim().length === 0}
          className="button-sm shrink-0 rounded-lg bg-emerald-500 px-3 py-2 text-charcoal-900 disabled:opacity-50"
        >
          {loading ? "Asking…" : "Ask"}
        </button>
      </form>

      {loading && (
        <p className="body-6 mt-2 text-slate-400" role="status">
          Looking up verified match facts…
        </p>
      )}

      {error && (
        <p className="body-6 mt-2 rounded-lg bg-red-500/15 px-3 py-2 text-red-300" role="alert">
          {error}
        </p>
      )}

      {answer && !loading && (
        <article className="mt-2 rounded-xl bg-charcoal-900 p-3">
          <p className="caption-4 text-emerald-300">Answer</p>
          <p className="body-6 mt-1 break-words text-slate-100">{answer}</p>
        </article>
      )}
    </section>
  );
}
