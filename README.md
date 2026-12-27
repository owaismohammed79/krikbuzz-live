# Krikbuzz Live

**Live app:** [https://krikbuzz-live-production-7b9db532.up.railway.app](https://krikbuzz-live-production-7b9db532.up.railway.app)

Krikbuzz Live is a mobile-first, real-time cricket match centre. A simulator keeps an always-live `demo` match (India vs Australia, 5 overs) looping, and fans follow the scoreboard, predict each over, chat, and ask grounded questions about the current game. Locally that simulator is a Compose service. On Railway it runs inside the API when `RUN_EMBEDDED_SIMULATOR=true`.

This repository is an India AI Open Round 2 submission. The design notes live in [`spec.md`](spec.md). The implemented system is described in [`ARCHITECTURE.md`](ARCHITECTURE.md). This README describes what the code actually implements.

## Feature status

| Item | Status | What the code does |
| --- | --- | --- |
| **M1 Auth** | Implemented | Signup and login with Argon2id password hashes and JWTs. Signup always creates a `fan`. An admin user is seeded from `ADMIN_EMAIL` / `ADMIN_PASSWORD`. |
| **M2 Live feed** | Implemented | `GET /api/matches`, sequenced ball history, and an admin-only simulate endpoint. The simulator writes a delivery about every 2 seconds and starts the next game as soon as one finishes. |
| **M3 Realtime** | Implemented | WebSocket fan-out of balls, commentary, chat, `chat_clear`, and leaderboard updates. Reconnect with `?since=<seq>` replays missed balls from Postgres. |
| **M4 Predictions** | Implemented | Authenticated fans pick `0-5`, `6-10`, or `11+` for the next over. The first delivery of that over locks the pick. Scoring is 10 / 3 / 0. |
| **M5 Chat** | Implemented | Authenticated chat, last 50 messages, 5 messages per 10 seconds per user, local abuse filter, optional LLM moderation. Chat is cleared when a game ends. |
| **M6 AI** | Implemented | Non-blocking ball commentary and grounded text **Ask the Match**. Answers are computed from recorded match facts. |
| **M7 UI** | Implemented | React match centre with live scoreboard, ball feed, predictions, leaderboard, chat, and Ask. |
| **G1 Redis Pub/Sub** | Implemented | Match events publish on Redis channel `match:{matchId}` so more than one API process can fan out the same feed. If Redis is unreachable, a single process falls back to in-memory fan-out. |
| **Offline PWA bonus** | Implemented | Installable PWA (`vite-plugin-pwa`) plus an IndexedDB snapshot of the latest scorecard. Offline, the UI shows the cached score and a last-updated time, then reconnects and catches up. |
| **G2 AI innings summary** | Not implemented | There is no innings-summary generator or endpoint. |
| **Wicket push notifications** | Not implemented | Wickets appear on the live feed and scoreboard only. The app does not send browser or mobile push notifications. |
| **Voice "Ask the match"** | Not implemented | Ask the Match is a typed text question. There is no speech input or spoken answer. |

## Setup

Two supported ways to run the app: local Docker Compose, and a single-container Railway deploy. Environment variable names and local defaults are listed in [`.env.example`](.env.example).

### Local: `docker compose up`

Requirements: Docker Engine and Docker Compose v2.24 or newer (`env_file.required` is used so a missing `.env` does not block startup).

```sh
git clone https://github.com/owaismohammed79/krikbuzz-live.git
cd krikbuzz-live
cp .env.example .env   # recommended; Compose also starts if this file is absent
docker compose up --build
```

Then open:

- UI: [http://localhost:3000](http://localhost:3000)
- API: [http://localhost:8000](http://localhost:8000)
- Interactive API docs: [http://localhost:8000/docs](http://localhost:8000/docs)
- Health: `curl -fsS http://localhost:3000/api/health` or `curl -fsS http://localhost:8000/api/health`

The frontend container proxies `/api` and `/ws` to the API.

### Default ports

| Service | Host port |
| --- | --- |
| Frontend (nginx) | `3000` |
| API (Uvicorn) | `8000` |
| PostgreSQL | `5432` |
| Redis | `6379` |

Vite's local dev server, when run outside Compose, listens on `5173` and proxies `/api` and `/ws` to `localhost:8000`.

### Credentials and environment

Copy [`.env.example`](.env.example) to `.env` to override defaults. Copying is optional for a first boot. Compose supplies the same defaults when `.env` is missing, and values in `.env` override those defaults. Do not commit `.env`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `postgres` / `postgres` / `krikbuzz` | Database |
| `JWT_SECRET` | `change-me-in-production` | Token signing |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | `admin@krikbuzz.live` / `admin123456` | Seeded admin |
| `GEMINI_API_KEY` / `GROQ_API_KEY` / `OPENROUTER_API_KEY` | empty | Optional free-tier LLM keys |
| `SIMULATOR_INTERVAL_SEC` | `2.0` | Seconds between simulated deliveries |
| `RUN_EMBEDDED_SIMULATOR` | `false` | When `true`, the API process runs the simulator in-process. Leave this off for Compose and pytest. |

`POST /api/matches/:id/simulate` is admin-only. The Compose `simulator` service already drives the `demo` match.

## Test logins

| Account | How to sign in |
| --- | --- |
| Seeded admin | `admin@krikbuzz.live` / `admin123456` |
| Fan | Create any fan account with `POST /api/auth/signup` or the UI signup form. There is no pre-seeded fan user. |

Fans can watch without signing in. Predictions and chat require a JWT from login or signup.

## With and without LLM API keys

The live match does not depend on an LLM.

**Without keys** (the default):

- Scoreboard, simulator, WebSocket feed, reconnect replay, predictions, and leaderboard keep running.
- Commentary uses a short factual sentence built from that delivery's recorded fields.
- Chat still applies the local English/Hinglish abuse filter. Messages that pass the filter are allowed.
- Ask the Match still answers keyword-matched questions (score, run rate, top scorer, wickets, a named player, an over, fall of wickets, boundaries) from verified facts. Unrecognized wording is refused.

**With one or more of `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`:**

- Commentary may be rewritten by a model, using only that ball's fields, then falls back to the factual sentence if every provider fails.
- Chat messages that pass the local filter are also checked by a model. A `BLOCK` verdict returns HTTP 422. If every provider fails, the message is allowed.
- Ask the Match may use a model only to classify unrecognized wording into a fixed intent. The answer text is still produced from match facts. The model is never asked to invent a score.

## Railway single-container deployment

The live URL above is a single Railway service built from the root [`Dockerfile`](Dockerfile). [`railway.toml`](railway.toml) selects that Dockerfile, health-checks `GET /api/health`, and restarts on failure.

The image builds the Vite PWA, installs the backend, and starts Uvicorn on Railway's `$PORT`. FastAPI serves `/api`, `/ws`, and the static frontend from one origin. Set at least:

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Railway Postgres URL. The API rewrites `postgres://` and `postgresql://` to `postgresql+asyncpg://` and maps `sslmode` to asyncpg SSL. |
| `REDIS_URL` | Railway Redis URL for pub/sub, chat rate limiting, and the Ask cache. |
| `RUN_EMBEDDED_SIMULATOR` | `true` so the single web process also drives the `demo` match. |
| `JWT_SECRET` | Token signing secret. |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | Seeded admin account. |
| `GEMINI_API_KEY` / `GROQ_API_KEY` / `OPENROUTER_API_KEY` | Optional free-tier LLM keys. |
| `SIMULATOR_INTERVAL_SEC` | Seconds between simulated deliveries. Default `2.0`. |

Do not set `RUN_EMBEDDED_SIMULATOR=true` in local Compose: that stack already runs a separate `simulator` service.

## Verified Live Checks

These checks were run against [the Railway deployment](https://krikbuzz-live-production-7b9db532.up.railway.app):

- `GET /api/health` returns `{"status":"ok"}`.
- The PWA shell is served from the same origin: `/`, `/manifest.webmanifest`, and `/sw.js`.
- The live simulator advances `demo` at about 2 seconds per ball.
- Fan signup and login succeed and return a JWT.
- Ask the Match answers grounded questions from the current game and refuses out-of-scope questions instead of inventing facts.
- Abusive chat is rejected with HTTP 422. A sixth message inside 10 seconds returns HTTP 429.
- 50/50 simultaneous WebSocket clients received live balls with a 10–22 ms p95 fan-out spread (18–43 ms max across 4 live balls). 10/10 reconnect replay checks passed with zero missed sequences.

## Architecture

Five Compose services run together: Postgres, Redis, the FastAPI API, the simulator, and the nginx frontend. The Railway deploy uses the same API and data stores in one container, with the built PWA served by FastAPI. See [`ARCHITECTURE.md`](ARCHITECTURE.md) for the data model, reconnect replay, AI grounding, offline PWA, and the 100,000-fan scaling notes.

### Live simulator and looping `demo` match

On startup the API (and the simulator) create tables, seed the admin user, and ensure match `demo` exists. `python -m app.simulator` then records one delivery at a time on a monotonic clock (`SIMULATOR_INTERVAL_SEC`, default 2 seconds). Each ball is committed under a match-row lock, assigned the next `seq`, published to Redis, and only then handed to commentary generation.

A finished game (chase completed, overs exhausted, or all out) is marked completed. Fan chat for that match is deleted and a `chat_clear` frame is published so connected clients drop the old messages. The next delivery opens a new `games` row on the same `demo` channel. `seq` keeps increasing across games so reconnect replay stays monotonic. Scorecards and predictions belong to the current game.

### Realtime fan-out, Redis, and reconnect replay

Clients load the current game with `GET /api/matches/demo/balls?current=true`, then open `WS /ws?matchId=demo&since=<last_seq>`.

The API subscribes to Redis **before** reading Postgres, replays balls with `seq` greater than `since`, then drains anything that arrived during that replay. Duplicate `seq` values are dropped. If a gap appears, the missing range is read back from Postgres. Commentary, chat, `chat_clear`, and leaderboard frames do not advance `last_seq`. A slow socket is disconnected instead of stalling everyone else.

Redis pub/sub is what lets a second API instance see balls written by the simulator or by another API process. Postgres remains the source of truth.

### Grounded Ask, commentary, and moderation

Ask the Match builds a verified facts object from the cricket engine and the current game's balls. Keyword rules (and, when a key is present, a constrained intent label) choose a calculation: current score, run rate, top scorer, most wickets, player figures, over runs, fall of wickets, or boundaries. Weather, career stats, future results, and prompt-injection attempts are refused. Answers can be cached in Redis for 60 seconds under `ask:{match_id}:{game_id}:{last_seq}:{question}`.

Commentary is scheduled after the ball is already on the wire, with a small concurrency limit, so LLM latency cannot delay the next delivery.

### What breaks first at 100,000 concurrent fans

This Compose file runs one API process, one simulator, one Postgres, and one Redis. That is enough for local review. At 100,000 concurrent fans the first limits are connection and broadcast cost, not the cricket rules:

1. **WebSocket file descriptors and the asyncio fan-out loop.** Each connected fan holds a socket on one process. Every chat line is published once and then written to every subscriber of that match, so unsharded chat is O(fans × messages). Redis Pub/Sub and serialize-once broadcast already exist. The next step is several API replicas behind a TLS/WebSocket gateway, with chat split into smaller rooms.
2. **Reconnect storms against Postgres.** `?since=<seq>` replay reads ball rows and rebuilds scoreboard prefixes. After a mass disconnect, that can exhaust the database pool. A later design would add a Redis Stream or sorted-set replay buffer, client reconnect jitter, and PgBouncer. Those pieces are not implemented here.
3. **Wicket-spike chat and Ask bursts.** Moderation currently runs on the request after the local pre-filter. Ask already caches answers per match, game, `last_seq`, and question. At stadium scale, moderation should move to an async queue so a model timeout cannot occupy request workers.

Ball insertion is serialized on the match row, which is the correct lock for `seq`. Scale sockets and reads first; the writer only needs to stay ahead of the 2-second delivery interval. Free-tier LLM quotas will rate-limit long before the match feed does.

## API contract

Protected routes expect `Authorization: Bearer <jwt>`. Missing or invalid tokens return `401`.

| Method | Path | Auth | Notes |
| --- | --- | --- | --- |
| `GET` | `/api/health` | No | `{"status":"ok"}` |
| `POST` | `/api/auth/signup` | No | Body `{email, password, name}`. `201` with `{token, user}`. Duplicate email `409`. Password minimum 6 characters. |
| `POST` | `/api/auth/login` | No | Body `{email, password}`. `200` with `{token, user}`. Bad credentials `401`. |
| `GET` | `/api/matches` | No | `{matches:[...]}` including scoreboard, `last_seq`, and `prediction_window`. |
| `GET` | `/api/matches/:id/balls?since=<seq>` | No | Balls with `seq > since`, plus `last_seq` and `scoreboard`. `current=true` returns the current game only. Unknown match `404`. |
| `POST` | `/api/matches/:id/simulate` | Admin | Optional delivery body. Fan `403`, anonymous `401`. |
| `POST` | `/api/matches/:id/predictions` | Fan/admin | Body `{innings, over, bucket}` with bucket `0-5`, `6-10`, or `11+`. Locked or duplicate over `409`. |
| `GET` | `/api/matches/:id/leaderboard` | No | `{leaderboard:[{user_id, name, points, predictions_count, exact_hits}]}`. |
| `GET` | `/api/matches/:id/chat` | No | Last 50 messages, oldest first. Empty after a game ends. |
| `POST` | `/api/matches/:id/chat` | Fan/admin | Body `{text}` (1–500 chars). Rate limit `429` with `Retry-After`. Moderation block `422`. |
| `POST` | `/api/matches/:id/ask` | No | Body `{question}` (1–500 chars). `200 {"answer":"..."}`. |
| `WS` | `/ws?matchId=<id>&since=<seq>` | No | Frames: `ball`, `commentary`, `chat`, `chat_clear`, `leaderboard`. Default `matchId=demo`, `since=0`. |

## Tests

Backend tests use in-memory SQLite and do not need Postgres, Redis, or API keys:

```sh
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q
```

With the Compose stack built:

```sh
docker compose run --rm --no-deps api python -m pytest -q
```

Frontend unit tests and production build:

```sh
cd frontend
npm ci
node --test tests/*.test.mjs
npm run build
```

`node --test tests/*.test.mjs` imports the TypeScript store. Node 22 can load that file directly.

Optional live probe (needs empty Postgres and Redis; see `backend/tests/probe_realtime.py`):

```sh
cd backend
PROBE_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:28432/krik_probe \
PROBE_REDIS_URL=redis://127.0.0.1:28379/0 \
python -m tests.probe_realtime
```

## Local processes without Compose

Postgres and Redis must already be reachable at the URLs in `.env`.

```sh
# API
cd backend
uvicorn app.main:app --reload --port 8000

# Simulator (second terminal)
cd backend
python -m app.simulator

# Frontend (third terminal)
cd frontend
npm ci
npm run dev
```

Open [http://localhost:5173](http://localhost:5173).

## AI Usage Log

| Stage | Tools / Models Used | How It Was Used | Human Verification & Fixes |
| --- | --- | --- | --- |
| Architecture & planning | Gemini 4 Neon, 6.3 Astra | Designed the FastAPI + WebSocket + Postgres + Redis split, ball sequence model, and PWA offline strategy. | Reviewed against M1–M7 contract and cut unbuilt scope before deploying. |
| Core implementation | DeepSeek 4.1 | Built backend endpoints, cricket engine, simulator loop, React/Vite frontend, and offline PWA caching. | Tested live locally; found and fixed game-loop UI state mixing and chase RRR bugs. |
| Audit, fixes & docs | Grok Build (Grok 4.7 medium), local coding agent | Audited against M1–M7, fixed AI moderation fail-open and first-innings score bugs, added Railway single-container Docker config, `README.md`, and `ARCHITECTURE.md`. | Reviewed PRs before merging, verified live Railway deployment in incognito, and ran 50-client WS fanout and reconnect-replay tests. |
