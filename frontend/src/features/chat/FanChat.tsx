import { FormEvent, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ApiError, getChat, sendChat } from "../../api/client";
import { useMatchStore } from "../../stores/matchStore";

export function FanChat() {
  const matchId = useMatchStore((s) => s.matchId);
  const messages = useMatchStore((s) => s.chatMessages);
  const setChatMessages = useMatchStore((s) => s.setChatMessages);
  const addChatMessage = useMatchStore((s) => s.addChatMessage);
  const user = useMatchStore((s) => s.user);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  const query = useQuery({
    queryKey: ["chat", matchId],
    queryFn: () => getChat(matchId),
  });

  useEffect(() => {
    if (query.data) setChatMessages(query.data);
  }, [query.data, setChatMessages]);

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!user) {
      setError("Sign in to join the chat.");
      return;
    }
    const trimmed = text.trim();
    if (!trimmed) return;
    setSending(true);
    setError(null);
    try {
      const message = await sendChat(matchId, trimmed);
      if (message?.id) addChatMessage(message);
      setText("");
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        const wait = err.retryAfter ? ` Try again in ${err.retryAfter}s.` : "";
        setError(`You are sending messages too quickly.${wait}`);
      } else if (err instanceof ApiError && err.status === 422) {
        setError(err.detail || "That message was blocked by moderation.");
      } else if (err instanceof ApiError) {
        setError(err.detail);
      } else {
        setError("Could not send message.");
      }
    } finally {
      setSending(false);
    }
  };

  return (
    <section aria-labelledby="chat-heading" className="flex h-full min-h-[24rem] flex-col rounded-2xl bg-charcoal-800 p-4">
      <h2 id="chat-heading" className="heading-6">
        Fan chat
      </h2>
      <p className="body-6 mt-1 text-slate-400">Keep it civil. Abuse is blocked automatically.</p>

      <div className="mt-4 flex-1 space-y-2 overflow-y-auto rounded-xl bg-charcoal-900 p-3">
        {query.isLoading && messages.length === 0 && (
          <div className="space-y-2" aria-hidden="true">
            {Array.from({ length: 4 }).map((_, index) => (
              <div key={index} className="h-12 animate-pulse rounded-lg bg-slate-800" />
            ))}
          </div>
        )}
        {!query.isLoading && messages.length === 0 && (
          <p className="body-6 py-8 text-center text-slate-500">No messages yet. Start the conversation.</p>
        )}
        {messages.map((message) => (
          <article key={message.id} className="rounded-lg bg-slate-800/70 px-3 py-2">
            <p className="caption-4 text-emerald-300">{message.user_name}</p>
            <p className="body-6 mt-1 text-slate-100">{message.text}</p>
          </article>
        ))}
      </div>

      {error && (
        <p className="body-6 mt-3 rounded-lg bg-red-500/15 px-3 py-2 text-red-300" role="alert">
          {error}
        </p>
      )}

      <form className="mt-3 flex gap-2" onSubmit={(event) => void onSubmit(event)}>
        <label className="sr-only" htmlFor="chat-input">
          Chat message
        </label>
        <input
          id="chat-input"
          value={text}
          onChange={(event) => setText(event.target.value)}
          maxLength={500}
          placeholder={user ? "Message the stands" : "Sign in to chat"}
          disabled={!user || sending}
          className="body-6 min-w-0 flex-1 rounded-lg border border-slate-700 bg-charcoal-900 px-3 py-2 text-slate-100 disabled:opacity-60"
        />
        <button
          type="submit"
          disabled={!user || sending || text.trim().length === 0}
          className="button-sm rounded-lg bg-emerald-500 px-3 py-2 text-charcoal-900 disabled:opacity-50"
        >
          Send
        </button>
      </form>
    </section>
  );
}
