import {
  FormEvent,
  KeyboardEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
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
  const listRef = useRef<HTMLDivElement>(null);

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

  // Keep the newest message in view.
  useEffect(() => {
    const node = listRef.current;
    if (!node) return;
    node.scrollTop = node.scrollHeight;
  }, [messages]);

  const send = useCallback(async () => {
    if (!user) {
      setError("Sign in to join the chat.");
      inputRef.current?.focus();
      return;
    }
    const trimmed = text.trim();
    if (!trimmed || sending || cooldown > 0) return;

    setSending(true);
    setError(null);
    try {
      const message = await sendChat(matchId, trimmed);
      // Only append after the server accepted it — never optimistically.
      if (message?.id) addChatMessage(message);
      setText("");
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
      // Keep the caret in the box so fans can keep typing.
      inputRef.current?.focus();
    }
  }, [addChatMessage, cooldown, matchId, sending, text, user]);

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    void send();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    // Enter sends; Shift+Enter is reserved for a newline-ish escape hatch.
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send();
    }
  };

  const locked = !user || sending || cooldown > 0;

  return (
    <section
      aria-labelledby="chat-heading"
      className="flex h-full min-h-0 flex-col rounded-2xl bg-charcoal-800 p-4"
    >
      <div className="shrink-0">
        <h2 id="chat-heading" className="heading-6">
          Fan chat
        </h2>
        <p className="body-6 mt-1 text-slate-400">
          Keep it civil. Abuse is blocked automatically.
        </p>
      </div>

      <div
        ref={listRef}
        className="mt-3 min-h-0 flex-1 space-y-2 overflow-y-auto rounded-xl bg-charcoal-900 p-3 scrollbar-none"
      >
        {query.isLoading && messages.length === 0 && (
          <div className="space-y-2" aria-hidden="true">
            {Array.from({ length: 4 }).map((_, index) => (
              <div key={index} className="h-12 animate-pulse rounded-lg bg-slate-800" />
            ))}
          </div>
        )}
        {!query.isLoading && messages.length === 0 && (
          <p className="body-6 py-8 text-center text-slate-500">
            No messages yet. Start the conversation.
          </p>
        )}
        {messages.map((message) => (
          <article key={message.id} className="rounded-lg bg-slate-800/70 px-3 py-2">
            <p className="caption-4 text-emerald-300">{message.user_name}</p>
            <p className="body-6 mt-1 break-words text-slate-100">{message.text}</p>
          </article>
        ))}
      </div>

      <div className="shrink-0">
        {cooldown > 0 && (
          <div
            className="mt-3 flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-2 text-amber-200"
            role="alert"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <p className="body-6">
              Slow down! Limit is 5 messages per 10s. Try again in{" "}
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
            onKeyDown={onKeyDown}
            maxLength={500}
            placeholder={
              !user ? "Sign in to chat" : cooldown > 0 ? `Wait ${cooldown}s…` : "Message the stands"
            }
            disabled={!user}
            autoComplete="off"
            enterKeyHint="send"
            className="body-6 min-w-0 flex-1 rounded-lg border border-slate-700 bg-charcoal-900 px-3 py-2 text-slate-100 disabled:opacity-60"
          />
          <button
            type="submit"
            disabled={locked || text.trim().length === 0}
            aria-label="Send message"
            className="button-sm inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-emerald-500 px-3 py-2 text-charcoal-900 disabled:opacity-50"
          >
            <Send className="h-4 w-4" aria-hidden="true" />
            <span className="hidden sm:inline">Send</span>
          </button>
        </form>
      </div>
    </section>
  );
}
