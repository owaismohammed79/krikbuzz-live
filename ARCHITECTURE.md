# Krikbuzz Live architecture

This document describes the system that is actually implemented in this repository. Design notes that were never built are listed only as future scaling work, and they are labeled as such.

## System overview

Krikbuzz Live is a mobile-first cricket match centre. One always-live `demo` match (India vs Australia, 5 overs) loops forever. Fans watch the scoreboard, predict the next over, chat, and ask grounded questions about the current game.

Two deploy shapes share the same backend package:

- **Local Docker Compose** runs five services: Postgres, Redis, the FastAPI API, a standalone simulator (`python -m app.simulator`), and an nginx frontend.
- **Railway** builds the root `Dockerfile` into one container. FastAPI serves `/api`, `/ws`, and the built PWA from `/app/static`. Setting `RUN_EMBEDDED_SIMULATOR=true` starts `run_simulator()` inside the API process. `RUN_EMBEDDED_SIMULATOR` defaults to `false`, so Compose and pytest do not start a second simulator.

Postgres is the source of truth. Redis carries match pub/sub, the chat rate limiter, and the Ask cache. If Redis is unreachable, a single API process falls back to in-memory fan-out and an in-memory rate limiter. The live score does not depend on any LLM.

```mermaid
flowchart LR
  PWA["React / Vite Offline PWA"]
  API["FastAPI REST, WebSockets, static files"]
  SIM["Simulator"]
  PG["PostgreSQL"]
  REDIS["Redis Pub/Sub and rate limiting"]
  AI["Gemini / Groq / OpenRouter"]

  PWA -->|"HTTPS and WSS"| API
  SIM -->|"record_delivery"| PG
  SIM -->|"publish match events"| REDIS
  API -->|"read and write"| PG
  API -->|"subscribe, rate limit, Ask cache"| REDIS
  API -->|"commentary, moderation, Ask intent"| AI
```

On Compose, the simulator is its own container and the browser talks to nginx, which proxies `/api` and `/ws` to the API. On Railway, the browser talks to the single FastAPI container, and the simulator runs in-process when `RUN_EMBEDDED_SIMULATOR=true`.

`DATABASE_URL` values from hosted Postgres (`postgres://` or `postgresql://`, including `sslmode`) are rewritten to `postgresql+asyncpg://` before the engine starts. Console and process logs redact API keys.

## Data model and match lifecycle

| Table | Role |
| --- | --- |
| `users` | Fans and the seeded admin. Signup always creates a `fan`. Passwords are Argon2id hashes. Sessions are JWTs. |
| `matches` | Channel such as `demo`. Holds `overs_limit`, `current_game_id`, and monotonic `last_seq`. |
| `games` | One innings pair on a match. Status is `live` or `completed`. A finished game stores `result_text`. |
| `balls` | One delivery. Unique `(match_id, seq)`. `seq` increases across games so reconnect replay stays ordered. |
| `predictions` | One pick per `(game_id, user_id, innings, over_num)` in buckets `0-5`, `6-10`, or `11+`. |
| `chat_messages` | Fan chat for a match. History returns the last 50 rows. Rows are deleted when a game ends. |

Lifecycle of the looping `demo` match:

1. `init_db()` creates tables, seeds the admin user, and ensures match `demo` and game 1 exist.
2. The simulator (or `POST /api/matches/:id/simulate`) calls `record_delivery()`. The match row is locked, `last_seq` increments, and the ball is committed.
3. After commit, the ball is published on Redis channel `match:{matchId}`. Commentary is scheduled only after that publish.
4. When an over ends, predictions for that over are scored 10 / 3 / 0 and a `leaderboard` frame is published.
5. When innings 2 ends (chase completed, overs exhausted, or all out), the game is marked `completed`. Chat for the match is deleted and a `chat_clear` frame is published.
6. The next delivery opens a new `games` row on the same match. Scorecards and predictions belong to the current game. `seq` does not reset.

A prediction is accepted only while that over is still open. The first delivery of the over locks the window and later picks return HTTP 409.

## Real-time fan-out and reconnect replay

Clients load the current game with `GET /api/matches/demo/balls?current=true`, then open `WS /ws?matchId=demo&since=<last_seq>`.

The server path in `backend/app/routers/ws.py` is:

1. Subscribe first. A bounded queue is registered on `match:{matchId}` in buffering mode **before** Postgres is read, so a ball published during replay is not lost.
2. Replay from Postgres: `balls WHERE match_id = :id AND seq > :since ORDER BY seq ASC`, sent as `type: "ball"` frames. `last_sent_seq` advances only after a ball is sent.
3. Drain the buffer. A live `ball` with `seq <= last_sent_seq` is dropped. A gap (`seq > last_sent_seq + 1`) is back-filled from Postgres before the live frame is accepted.
4. Commentary, chat, `chat_clear`, and leaderboard frames do not advance `last_seq`.

Each payload is serialized once in `serialize_event()` before it reaches subscriber queues. Queues are capped at 256 frames. A slow socket is disconnected instead of stalling the rest of the match. Each socket write is bounded by a 2 second timeout.

Redis Pub/Sub is what lets a second API instance see balls written by the simulator or by another API process. Each instance still owns its own WebSocket connections.

```mermaid
sequenceDiagram
  participant Fan
  participant API as FastAPI instance
  participant Redis
  participant PG as PostgreSQL
  participant Other as Other API instance

  Fan->>API: GET /api/matches/demo/balls?current=true
  API->>PG: Load current game snapshot
  PG-->>API: balls, scoreboard, last_seq
  API-->>Fan: Snapshot
  Fan->>API: WS /ws?matchId=demo&since=last_seq
  API->>Redis: Subscribe match:demo
  Note over API: Queue is registered before the DB replay
  API->>PG: SELECT balls WHERE seq > since ORDER BY seq
  PG-->>API: Missed balls in seq order
  API-->>Fan: Replay ball frames with no gaps
  Other->>PG: Commit next delivery
  Other->>Redis: PUBLISH match:demo
  Redis-->>API: Live ball frame
  alt seq is last_sent_seq + 1
    API-->>Fan: Forward live ball
  else seq is duplicate
    API-->>API: Drop frame
  else seq skipped ahead
    API->>PG: Back-fill missing seq range
    API-->>Fan: Replay gap, then continue
  end
```

On the client, `useMatchWs` applies a ball only when `seq` is contiguous. A gap sets `isSyncing` and closes the socket so reconnect replay starts from the last good `last_seq`.

## AI design

The live match never waits on a model. Provider calls rotate through configured keys only: Gemini, Groq, and OpenRouter `:free` models. Commentary prefers Gemini first. Moderation and Ask intent prefer Groq first. A 429 rotates to the next provider. If every provider fails, the feature falls back without blocking the feed.

### Non-blocking commentary

After a ball is already committed and published, `schedule_commentary()` starts a background task. Concurrency is capped at 4. The prompt contains only that delivery's recorded fields. The model may rewrite one short sentence. If no key is set or every provider fails, the cricket engine's factual fallback sentence is stored instead. The result is written only when `commentary` is still null, then published as `type: "commentary"`.

### Grounded Ask the Match

`POST /api/matches/:id/ask` builds a verified facts object from the current game's balls. Keyword rules choose a calculation: current score, innings score, run rate, top scorer, most wickets, player figures, over runs, fall of wickets, or boundaries. Weather, career stats, future results, and prompt-injection attempts are refused with a fixed answer.

When a key is present and the wording is unrecognized, a model may return only one of a fixed intent label. The answer text is still produced from match facts. The model is never asked to invent a score. Answers are cached in Redis for 60 seconds under `ask:{match_id}:{game_id}:{last_seq}:{question}`.

### Chat moderation and rate limiting

`POST /api/matches/:id/chat` requires a JWT. The handler:

1. Rejects empty or over-long text with HTTP 422.
2. Applies the per-user sliding window of **5 messages / 10 seconds**. The sixth message returns HTTP 429 and `Retry-After`. Redis runs an atomic Lua script; if Redis is down, an in-memory window is used.
3. Runs the local English/Hinglish abuse and threat filter. A hit returns HTTP 422 and is never stored.
4. If a provider key is set, asks a model for `ALLOW` or `BLOCK`. `BLOCK` returns HTTP 422. If every provider fails, the message is allowed.
5. Persists the message and publishes `type: "chat"`.

## Offline PWA

The production frontend is a Vite build with `vite-plugin-pwa` (`registerType: "autoUpdate"`). The service worker precaches JS, CSS, HTML, SVG, and related static assets, and uses `/index.html` as the navigation fallback. The built files served by FastAPI include `/manifest.webmanifest`, `/sw.js`, and `/registerSW.js`.

Score state is separate from the service worker cache:

- After a live snapshot or ball, the Zustand store writes `{matchId, scoreboard, predictionWindow, balls, updatedAt}` to IndexedDB (`krikbuzz-live` / `snapshots`).
- On load, `useMatchWs` reads that snapshot in parallel with the network request. A cached snapshot hydrates the UI only if the live snapshot has not already arrived, so a slow cache cannot replace a live score.
- `offline` closes the socket and sets connection status to `offline`. The scoreboard keeps the last score and shows **Last updated** with the snapshot time.
- `online` reconnects: fetch the current game, then open `/ws` with `since=<last_seq>`. Status moves `offline` → `reconnecting` → `live`. A gap during catch-up shows `Syncing…`.

## Scaling to 100,000 concurrent fans

The current deploy is one API process, one simulator, one Postgres, and one Redis. That is enough for local review and the live Railway demo. At 100,000 concurrent fans the first limits are connection and replay cost, not the cricket rules.

1. **WebSocket file descriptors and the asyncio fan-out loop.** Each connected fan holds a socket on one process. Chat and ball frames are written to every subscriber of that match, so unsharded chat is O(fans × messages). Redis Pub/Sub and serialize-once broadcast already exist and are the cross-instance bus. The next step is several API replicas behind a TLS/WebSocket gateway, with chat split into smaller rooms.

2. **Reconnect thundering herd against Postgres.** `?since=<seq>` replay reads ball rows and rebuilds a scoreboard prefix for each missed delivery. After a mass disconnect, thousands of clients can exhaust the SQLAlchemy/asyncpg pool at once. The implemented replay is correct but uncached. A later design would keep a Redis Stream or sorted-set window of recent balls, add client reconnect jitter, and put PgBouncer in front of Postgres. Those pieces are not in this repository today.

3. **Wicket-spike chat and Ask bursts.** A wicket produces a chat spike and a burst of Ask traffic. Moderation currently runs inline on the request after the local pre-filter. Ask already caches by match, game, `last_seq`, and question, which absorbs repeated identical questions until the next ball. At stadium scale, moderation should move to an async queue so a model timeout cannot occupy request workers, while the local pre-filter stays on the request path.

Ball insertion is already serialized on the match row. That lock is the correct way to assign `seq`. Scale sockets and reads first. The single writer only needs to stay ahead of the 2-second delivery interval. Free-tier LLM quotas will rate-limit long before the score feed does; commentary and Ask already degrade without stopping the match.

## Trade-offs

These are the choices the current code actually makes, and what they cost.

### Embedded simulator on Railway vs a separate Compose container

Local Compose runs `python -m app.simulator` as its own service. That keeps ball writing off the API process, matches the original five-service layout, and lets pytest and `docker compose up` leave `RUN_EMBEDDED_SIMULATOR` at the default `false`.

Railway is one web container. Setting `RUN_EMBEDDED_SIMULATOR=true` starts `run_simulator(manage_resources=False)` inside the FastAPI lifespan so the live `demo` match still advances without a second Railway service. The cost is coupling: a simulator crash or CPU spike shares the same process as HTTP and WebSocket traffic, and a second replica would start a second writer unless the flag stays on only one instance. Compose should keep the flag off so the dedicated simulator is not duplicated.

### Postgres `?since=<seq>` replay vs a Redis Streams / sorted-set buffer

Reconnect replay reads `balls WHERE match_id = :id AND seq > :since ORDER BY seq` from Postgres. That keeps one source of truth, survives Redis restarts, and stays correct for a demo-scale feed. After a mass disconnect, every client can hit the same SQL range and scoreboard rebuild at once, which is the first database limit at 100,000 fans.

A Redis Stream or sorted-set window of recent balls would absorb that herd and leave Postgres for durable writes. That buffer is not implemented. Adding it would introduce a second replay path that must stay consistent with `seq`, plus eviction rules for long matches.

### Multi-provider AI fallback and graceful degradation

Commentary, moderation, and Ask intent rotate through Gemini, Groq, and OpenRouter when those keys are set. A 429 or provider error moves to the next configured provider. If every key is empty or every call fails:

- the live score, WebSocket feed, predictions, and reconnect replay continue;
- commentary stores the cricket engine's factual sentence;
- Ask still answers from verified match facts, and unrecognized wording is refused;
- chat still applies the local abuse filter. If the model check cannot run, a message that passed the local filter is allowed.

The trade-off is availability over strict model review: a provider outage does not stall the match, and it also means LLM moderation is best-effort after the local filter.

### In-memory Redis fallback vs a strict Redis dependency

If Redis is missing or unreachable, one API process falls back to in-memory pub/sub and an in-memory chat rate limiter. Local tests and a single-process demo keep working without Redis.

That fallback is per process. A second API instance would not see the first instance's balls, chat, or rate-limit counts. Multi-instance fan-out therefore depends on Redis Pub/Sub being up. The current Railway demo runs one web process, so the fallback is safe there; a horizontally scaled deploy must treat Redis as required.
