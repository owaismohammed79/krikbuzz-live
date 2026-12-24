import { FormEvent, useEffect, useId, useRef, useState } from "react";
import { LogIn, LogOut, Shield, UserRound, Zap } from "lucide-react";
import {
  ApiError,
  clearAuth,
  login,
  persistAuth,
  signup,
  triggerSimulate,
} from "../../api/client";
import { useMatchStore } from "../../stores/matchStore";

type Mode = "login" | "signup";

export function AuthModal() {
  const user = useMatchStore((s) => s.user);
  const setAuth = useMatchStore((s) => s.setAuth);
  const clearAuthState = useMatchStore((s) => s.clearAuthState);
  const matchId = useMatchStore((s) => s.matchId);

  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<Mode>("login");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [simBusy, setSimBusy] = useState(false);
  const [simMessage, setSimMessage] = useState<string | null>(null);

  const titleId = useId();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const firstFieldRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    dialogRef.current?.showModal();
    firstFieldRef.current?.focus();
  }, [open, mode]);

  const close = () => {
    dialogRef.current?.close();
    setOpen(false);
    setPassword("");
    setError(null);
  };

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result =
        mode === "signup"
          ? await signup({ email, password, name })
          : await login({ email, password });
      persistAuth(result.token, result.user);
      setAuth(result.token, result.user);
      close();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to authenticate. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const onSignOut = () => {
    clearAuth();
    clearAuthState();
    setSimMessage(null);
  };

  const onSimulate = async () => {
    setSimBusy(true);
    setSimMessage(null);
    try {
      await triggerSimulate(matchId);
      setSimMessage("Ball simulated.");
    } catch (err) {
      setSimMessage(err instanceof ApiError ? err.detail : "Simulate failed.");
    } finally {
      setSimBusy(false);
    }
  };

  if (user) {
    return (
      <div className="flex flex-wrap items-center justify-end gap-2">
        <span className="hidden min-w-0 items-center gap-2 rounded-lg bg-slate-800 px-3 py-2 sm:inline-flex">
          <UserRound className="h-4 w-4 text-slate-300" aria-hidden="true" />
          <span className="title-4 max-w-40 truncate text-slate-100">{user.name}</span>
          <span
            className={`caption-4 rounded-md px-2 py-1 uppercase tracking-wide ${
              user.role === "admin"
                ? "bg-amber-500/20 text-amber-300"
                : "bg-emerald-500/20 text-emerald-300"
            }`}
          >
            {user.role}
          </span>
        </span>
        {user.role === "admin" && (
          <button
            type="button"
            onClick={() => void onSimulate()}
            disabled={simBusy}
            aria-label="Simulate ball"
            className="button-sm inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-3 py-2 text-charcoal-900 disabled:opacity-60"
          >
            <Zap className="h-4 w-4" aria-hidden="true" />
            <span className="hidden sm:inline">{simBusy ? "Simulating…" : "Simulate Ball"}</span>
          </button>
        )}
        <button
          type="button"
          onClick={onSignOut}
          className="button-sm inline-flex items-center gap-2 rounded-lg bg-slate-800 px-3 py-2 text-slate-100"
        >
          <LogOut className="h-4 w-4" aria-hidden="true" />
          Sign Out
        </button>
        {simMessage && (
          <p className="caption-5 w-full text-right text-slate-400" role="status">
            {simMessage}
          </p>
        )}
      </div>
    );
  }

  return (
    <>
      <button
        type="button"
        onClick={() => {
          setMode("login");
          setOpen(true);
        }}
        className="button-sm inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-3 py-2 text-charcoal-900"
      >
        <LogIn className="h-4 w-4" aria-hidden="true" />
        Sign In
      </button>

      {open && (
        <dialog
          ref={dialogRef}
          aria-labelledby={titleId}
          className="m-auto w-[calc(100%-2rem)] max-w-md rounded-2xl bg-charcoal-800 text-slate-100 shadow-xl backdrop:bg-black/70"
          onCancel={close}
          onClick={(event) => { if (event.target === event.currentTarget) close(); }}
        >
          <div className="p-4 sm:p-6">
            <div className="mb-4 flex items-start justify-between gap-4">
              <div>
                <h2 id={titleId} className="heading-6">
                  {mode === "login" ? "Log in" : "Create account"}
                </h2>
                <p className="body-6 mt-1 text-slate-400">
                  Sign in to predict overs and join fan chat.
                </p>
              </div>
              <button
                type="button"
                onClick={close}
                className="button-sm rounded-lg bg-slate-800 px-3 py-2 text-slate-200"
              >
                Close
              </button>
            </div>

            <div className="mb-4 grid grid-cols-2 gap-2 rounded-xl bg-charcoal-900 p-1">
              <button
                type="button"
                onClick={() => setMode("login")}
                className={`button-sm rounded-lg px-3 py-2 ${
                  mode === "login" ? "bg-slate-700 text-white" : "text-slate-400"
                }`}
              >
                Log In
              </button>
              <button
                type="button"
                onClick={() => setMode("signup")}
                className={`button-sm rounded-lg px-3 py-2 ${
                  mode === "signup" ? "bg-slate-700 text-white" : "text-slate-400"
                }`}
              >
                Sign Up
              </button>
            </div>

            <form className="space-y-3" onSubmit={(event) => void onSubmit(event)}>
              {mode === "signup" && (
                <label className="block">
                  <span className="title-4 mb-1 block text-slate-300">Name</span>
                  <input
                    ref={firstFieldRef}
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    required
                    maxLength={120}
                    autoComplete="name"
                    className="w-full rounded-lg border lg:text-sm border-slate-700 bg-charcoal-900 px-3 py-2 text-slate-100"
                  />
                </label>
              )}
              <label className="block">
                <span className="title-4 mb-1 block text-slate-300">Email</span>
                <input
                  ref={mode === "login" ? firstFieldRef : undefined}
                  type="email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  required
                  autoComplete="email"
                  className="w-full rounded-lg border lg:text-sm border-slate-700 bg-charcoal-900 px-3 py-2 text-slate-100"
                />
              </label>
              <label className="block">
                <span className="title-4 mb-1 block text-slate-300">Password</span>
                <input
                  type="password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  required
                  minLength={6}
                  autoComplete={mode === "login" ? "current-password" : "new-password"}
                  className="w-full rounded-lg border lg:text-sm border-slate-700 bg-charcoal-900 px-3 py-2 text-slate-100"
                />
              </label>

              {error && (
                <p className="body-6 rounded-lg bg-red-500/15 px-3 py-2 text-red-300" role="alert">
                  {error}
                </p>
              )}

              <button
                type="submit"
                disabled={busy}
                className="button-md inline-flex w-full items-center justify-center gap-2 rounded-lg bg-emerald-500 px-3 py-2 text-charcoal-900 disabled:opacity-60"
              >
                <Shield className="h-4 w-4" aria-hidden="true" />
                {busy ? "Please wait…" : mode === "login" ? "Log In" : "Sign Up"}
              </button>
            </form>
          </div>
        </dialog>
      )}
    </>
  );
}
