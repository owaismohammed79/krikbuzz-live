import { FormEvent, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Send } from "lucide-react";
import { ApiError, getChat, sendChat } from "../../api/client";
import { useMatchStore } from "../../stores/matchStore";

const RATE_LIMIT_FALLBACK_SECONDS = 10;

export function FanChat() {
  const matchId = useMatchStore((s) => s.matchId);
  const messages = useMatchStore((s) => s.chatMessages);
  const setChatMessages = useMatchStore((s) => s.setChatMessages);
  const addChatMessage = useMatchStore((s) => s.addChatMessage);
  const user = useMatchStore((s) => s.user);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  // Epoch ms when the 429 window closes; 0 means "no cooldown".
  const [cooldownUntil, setCooldownUntil] = useState(0);
  const [secondsLeft, setSecondsLeft] = useState(0);

  const inputRef = useRef<HTMLInputElement>(null);

  const query = useQuery({
    queryKey: ["chat", matchId],
    queryFn: () => getChat(matchId),
  });

  useEffect(() => {
    if (query.data) setChatMessages(query.data);
  }, [query.data, setChatMessages]);

  // Drive the countdown off a deadline so it can't drift or double-decrement.
  useEffect(() => {
    if (cooldownUntil === 0) {
      setSecondsLeft(0);
      return;
    }
    const tick = () => {
      const remaining = Math.ceil((cooldownUntil - Date.now()) / 1000);
      if (remaining <= 0) {
        setSecondsLeft(0);
        setCooldownUntil(0);
        setError(null);
        return;
      }
      setSecondsLeft(remaining);
    };
    tick();
    const timer = window.setInterval(tick, 250);
    return () => window.clearInterval(timer);
  }, [cooldownUntil]);

  const cooldown = secondsLeft;

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!user) {
      setError("Sign in to join the chat.");
      inputRef.current?.focus();
      return;
    }
    const trimmed = text.trim();
    if (!trimmed || sending || cooldown > 0) return;

    inputRef.current?.focus();
    setSending(true);
    setError(null);
    try {
      const message = await sendChat(matchId, trimmed);
      // Only append after the server accepted it — never optimistically.
      if (message?.id) addChatMessage(message);
      setText((draft) => draft === text ? "" : draft);
      setCooldownUntil(0);
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        const seconds = err.retryAfter ?? RATE_LIMIT_FALLBACK_SECONDS;
        const wait = Math.max(1, Math.ceil(seconds));
        setCooldownUntil(Date.now() + wait * 1000);
        setSecondsLeft(wait);
      } else if (err instanceof ApiError && err.status === 422) {
        setError(err.detail || "That message was blocked by moderation.");
      } else if (err instanceof ApiError) {
        setError(err.detail || "Could not send message.");
      } else {
        setError("Could not send message.");
      }
    } finally {
      setSending(false);
    }
  };

  const locked = !user || sending || cooldown > 0;

  return (
    <section
      aria-labelledby="chat-heading"
      className="flex h-full min-h-0 flex-col rounded-xl bg-charcoal-800 p-3"
    >
      <div className="shrink-0">
        <h2 id="chat-heading" className="heading-6">
          Fan chat
        </h2>
      </div>

      <div className="mt-2 flex min-h-0 flex-1 flex-col-reverse overflow-y-auto rounded-lg bg-charcoal-900 px-3">
        <div className="shrink-0 space-y-2 py-3">
          {!messages.length && (
            <p className="body-6 text-center text-slate-400">
              {query.isError ? "Could not load chat history." : query.isLoading ? "Loading chat…" : "No messages yet."}
            </p>
          )}
          {messages.map((message) => (
            <article key={message.id} className="body-6 break-words">
              <span className="mr-2 font-medium text-emerald-300">{message.user_name}</span>
              {message.text}
            </article>
          ))}
        </div>
      </div>

      <div className="shrink-0">
        {cooldown > 0 && (
          <div
            className="mt-3 flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-2 text-amber-200"
            role="alert"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <p className="body-6">
              5 messages per 10s. Try again in{" "}
              <span className="font-semibold tabular-nums">{cooldown}s</span>.
            </p>
          </div>
        )}

        {error && cooldown === 0 && (
          <p
            className="body-6 mt-3 rounded-lg border border-red-500/30 bg-red-500/15 px-3 py-2 text-red-300"
            role="alert"
          >
            {error}
          </p>
        )}

        <form className="mt-3 flex items-center gap-2" onSubmit={onSubmit}>
          <label className="sr-only" htmlFor="chat-input">
            Chat message
          </label>
          <input
            id="chat-input"
            ref={inputRef}
            value={text}
            onChange={(event) => setText(event.target.value)}
            maxLength={500}
            placeholder={
              !user ? "Sign in to chat" : cooldown > 0 ? `Wait ${cooldown}s…` : "Write a message"
            }
            disabled={!user}
            autoComplete="off"
            enterKeyHint="send"
            className="min-w-0 flex-1 lg:text-sm rounded-lg border border-slate-700 bg-charcoal-900 px-3 py-2 text-slate-100 disabled:opacity-60"
          />
          <button
            type="submit"
            disabled={locked || text.trim().length === 0}
            aria-label="Send message"
            className="button-sm inline-flex h-10 shrink-0 items-center gap-1.5 rounded-lg bg-emerald-500 px-3 py-2 text-charcoal-900 disabled:opacity-50"
          >
            <Send className="h-4 w-4" aria-hidden="true" />
            <span className="hidden sm:inline">Send</span>
          </button>
        </form>
      </div>
    </section>
  );
}
