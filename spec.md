# Krikbuzz Live — Technical Specification (`spec.md`)

## 1. Overview & Architecture

**Krikbuzz Live** is a mobile-first, real-time cricket match centre engineered for sub-second ball fan-out, gap-free reconnect catch-up, over-by-over fan predictions with a live leaderboard, moderated realtime fan chat, grounded AI commentary and Q&A, and an offline-capable PWA scorecard.

### Tech Stack
- **Backend:** Python 3.11+, FastAPI, Uvicorn, SQLAlchemy 2.0 (async) + `asyncpg`, Argon2id (`argon2-cffi`)
- **Database:** PostgreSQL 16 (source of truth for users, matches, games, sequenced balls, predictions, chat)
- **Cache / Pub-Sub / Rate Limiting:** Redis 7 (`redis.asyncio`, atomic Lua sliding-window rate limiter)
- **Simulator:** Dedicated Python process (`python -m app.simulator`, sharing the backend codebase) with a monotonic-clock scheduler
- **Frontend:** React, Vite, TypeScript, Tailwind CSS, TanStack Query (server/snapshot state), Zustand (live WS state), IndexedDB + `vite-plugin-pwa` (Offline PWA scorecard bonus)
- **AI / LLM:** Multi-provider free-tier `AIProvider` router (**Gemini AI Studio Free Tier** + **Groq Free Tier** + **OpenRouter `:free`**) with automatic fallback so zero billing charges are ever incurred and rate limits never stall the live match
- **Infrastructure:** Docker Compose (Postgres, Redis, FastAPI API, Simulator, React Frontend) + PaaS-ready Dockerfiles

### Core Architectural Principle
**The live match must continue functioning even when every AI service is unavailable.** Scoreboard updates, WebSocket fan-out, reconnect replay, and predictions are completely decoupled from LLM latency or quota exhaustion.

---

## 2. Directory Layout

```text
.
├── spec.md
├── .env.example
├── docker-compose.yml
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── app/
│   │   ├── main.py              # FastAPI app, lifespan (init_db, Redis), routers
│   │   ├── config.py            # Pydantic settings
│   │   ├── db.py                # Async SQLAlchemy engine, session factory, init_db
│   │   ├── models.py            # ORM models (users, matches, games, balls, predictions, chat_messages)
│   │   ├── schemas.py           # Pydantic request/response schemas
│   │   ├── auth.py              # Argon2id hashing (threadpool), JWT encode/decode, RBAC dependencies
│   │   ├── simulator.py         # Dedicated always-live 'demo' simulator process (python -m app.simulator)
│   │   ├── routers/
│   │   │   ├── health.py        # GET /api/health
│   │   │   ├── auth.py          # POST /api/auth/signup, POST /api/auth/login
│   │   │   ├── matches.py       # GET /api/matches, GET /api/matches/:id/balls, POST /api/matches/:id/simulate
│   │   │   ├── predictions.py   # POST /api/matches/:id/predictions, GET /api/matches/:id/leaderboard
│   │   │   ├── chat.py          # POST /api/matches/:id/chat, GET /api/matches/:id/chat
│   │   │   ├── ask.py           # POST /api/matches/:id/ask
│   │   │   └── ws.py            # WS /ws?matchId=<id>&since=<seq>
│   │   └── services/
│   │       ├── cricket_engine.py # Pure Python cricket math, state derivation, scoreboard & stats
│   │       ├── match_ops.py     # Transactional ball insertion (FOR UPDATE + seq), over-end scoring
│   │       ├── pubsub.py        # Redis Pub/Sub manager & gap-free reconnect replay hub
│   │       ├── predictions.py   # Eligible over validation, locking, idempotent scoring (10/3/0)
│   │       ├── ratelimit.py     # Atomic Redis Lua sliding-window rate limiter (5 msgs / 10s)
│   │       └── ai.py            # Multi-provider AI router: async commentary, moderation (422), hybrid Ask
│   └── tests/
│       ├── conftest.py
│       ├── test_contract.py     # All required REST/WS endpoints & status codes
│       ├── test_unit.py         # Cricket engine, prediction locking/scoring, rate limit, AI grounding
│       └── test_realtime.py     # 50-client <1s fan-out + disconnect/reconnect replay
└── frontend/
    ├── Dockerfile
    ├── package.json
    ├── vite.config.ts           # Includes vite-plugin-pwa configuration
    ├── index.html
    └── src/
        ├── main.tsx
        ├── App.tsx
        ├── api/client.ts        # Typed REST client + Bearer token handling
        ├── stores/matchStore.ts # Zustand store for live scoreboard, balls, lastSeq, chat, status
        ├── hooks/useMatchWs.ts  # Snapshot-first + auto-reconnecting WS hook tracking lastSeq
        ├── offline/storage.ts   # IndexedDB snapshot persistence for Offline PWA scorecard
        ├── types.ts
        └── features/
            ├── auth/AuthModal.tsx
            ├── match/Scoreboard.tsx
            ├── match/BallFeed.tsx
            ├── predictions/PredictionsPanel.tsx
            ├── leaderboard/Leaderboard.tsx
            ├── chat/FanChat.tsx
            └── ask/AskMatch.tsx
```

---

## 3. PostgreSQL Database Schema

Schema initialized via SQLAlchemy `Base.metadata.create_all` in `init_db` (Alembic deferred until persistent production migrations are needed). All timestamps use `TIMESTAMPTZ DEFAULT NOW()` standardized on UTC.

### `users`
- `id`: `SERIAL PRIMARY KEY`
- `email`: `VARCHAR(255) NOT NULL UNIQUE`
- `password_hash`: `VARCHAR(255) NOT NULL` (Argon2id)
- `name`: `VARCHAR(120) NOT NULL`
- `role`: `VARCHAR(20) NOT NULL DEFAULT 'fan'` (`CHECK (role IN ('fan', 'admin'))`)
- `created_at`: `TIMESTAMPTZ NOT NULL DEFAULT NOW()`

### `matches` (Permanent Live Channel, e.g., `'demo'`)
- `id`: `VARCHAR(64) PRIMARY KEY`
- `title`: `VARCHAR(255) NOT NULL`
- `team_a`: `VARCHAR(100) NOT NULL`
- `team_b`: `VARCHAR(100) NOT NULL`
- `status`: `VARCHAR(32) NOT NULL DEFAULT 'live'` (`'live' | 'completed'`)
- `overs_limit`: `INTEGER NOT NULL DEFAULT 5`
- `current_game_id`: `INTEGER` (FK to active `games.id`)
- `last_seq`: `INTEGER NOT NULL DEFAULT 0` (atomic per-match monotonically increasing sequence counter, updated under `SELECT ... FOR UPDATE`)
- `created_at`: `TIMESTAMPTZ NOT NULL DEFAULT NOW()`

### `games` (Individual Cricket Game Inside a Looping Channel)
Separates the permanent channel (`match_id = 'demo'`) from each individual looping match so `seq` increases forever while scorecards, player stats, and predictions reset cleanly per game.
- `id`: `SERIAL PRIMARY KEY`
- `match_id`: `VARCHAR(64) NOT NULL REFERENCES matches(id) ON DELETE CASCADE`
- `game_number`: `INTEGER NOT NULL DEFAULT 1`
- `current_innings`: `INTEGER NOT NULL DEFAULT 1`
- `status`: `VARCHAR(32) NOT NULL DEFAULT 'live'` (`'live' | 'completed'`)
- `result_text`: `VARCHAR(255)` (nullable)
- `created_at`: `TIMESTAMPTZ NOT NULL DEFAULT NOW()`

### `balls`
- `id`: `SERIAL PRIMARY KEY`
- `match_id`: `VARCHAR(64) NOT NULL REFERENCES matches(id) ON DELETE CASCADE`
- `game_id`: `INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE`
- `seq`: `INTEGER NOT NULL`
- `innings`: `INTEGER NOT NULL` (`1` or `2`)
- `over_num`: `INTEGER NOT NULL` (1-indexed: `1..overs_limit`)
- `ball_in_over`: `INTEGER NOT NULL` (legal delivery count within the over `0..6`)
- `is_legal`: `BOOLEAN NOT NULL DEFAULT TRUE`
- `runs_off_bat`: `INTEGER NOT NULL DEFAULT 0`
- `extras`: `INTEGER NOT NULL DEFAULT 0`
- `extra_type`: `VARCHAR(16) NOT NULL DEFAULT 'none'` (`'none' | 'wide' | 'noball' | 'bye' | 'legbye'`)
- `is_wicket`: `BOOLEAN NOT NULL DEFAULT FALSE`
- `wicket_type`: `VARCHAR(32)` (nullable: `'bowled' | 'caught' | 'lbw' | 'run_out' | 'stumped' | null`)
- `dismissed_batter`: `VARCHAR(100)` (nullable; identifies exact dismissed batter, including non-striker run-outs)
- `striker`: `VARCHAR(100) NOT NULL`
- `non_striker`: `VARCHAR(100) NOT NULL`
- `bowler`: `VARCHAR(100) NOT NULL`
- `commentary`: `TEXT` (nullable; populated asynchronously after ball fan-out)
- `created_at`: `TIMESTAMPTZ NOT NULL DEFAULT NOW()`
- **Constraints & Indexes:**
  - `UNIQUE (match_id, seq)` *(automatically creates the B-tree index on `(match_id, seq)`)*
  - `INDEX idx_balls_game_innings_over ON balls (game_id, innings, over_num)`

### `predictions`
- `id`: `SERIAL PRIMARY KEY`
- `match_id`: `VARCHAR(64) NOT NULL REFERENCES matches(id) ON DELETE CASCADE`
- `game_id`: `INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE`
- `user_id`: `INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE`
- `innings`: `INTEGER NOT NULL`
- `over_num`: `INTEGER NOT NULL`
- `bucket`: `VARCHAR(10) NOT NULL` (`CHECK (bucket IN ('0-5', '6-10', '11+'))`)
- `points_awarded`: `INTEGER` (nullable until scored)
- `created_at`: `TIMESTAMPTZ NOT NULL DEFAULT NOW()`
- **Constraints & Indexes:**
  - `UNIQUE (game_id, user_id, innings, over_num)`
  - `INDEX idx_predictions_scoring ON predictions (game_id, innings, over_num)`

### `chat_messages`
- `id`: `SERIAL PRIMARY KEY`
- `match_id`: `VARCHAR(64) NOT NULL REFERENCES matches(id) ON DELETE CASCADE`
- `user_id`: `INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE`
- `user_name`: `VARCHAR(120) NOT NULL`
- `text`: `TEXT NOT NULL`
- `created_at`: `TIMESTAMPTZ NOT NULL DEFAULT NOW()`
- **Indexes:**
  - `INDEX idx_chat_history ON chat_messages (match_id, created_at DESC, id DESC)`

---

## 4. Required REST & WebSocket API Contracts

Protected endpoints require `Authorization: Bearer <jwt>`. Missing or invalid token returns `401 Unauthorized`.

### Health
- **`GET /api/health`** -> `200 {"status": "ok"}`

### Auth & Roles (M1)
- **`POST /api/auth/signup`** `{email, password, name}`
  - Server-enforced `role = "fan"` (ignores any client-supplied role). Argon2id hashed off the event loop (`asyncio.to_thread`).
  - Duplicate email -> `409 Conflict`.
  - Response `200`/`201`: `{"token": "<jwt>", "user": {"id", "email", "name", "role"}}`
- **`POST /api/auth/login`** `{email, password}`
  - Invalid creds -> `401 Unauthorized`.
  - Response `200`: `{"token": "<jwt>", "user": {"id", "email", "name", "role"}}`
- **Admin RBAC:** `require_admin` verifies the JWT and confirms `role == "admin"` against PostgreSQL. Non-admins receive `403 Forbidden`. Seeded admin credentials are read from `ADMIN_EMAIL` / `ADMIN_PASSWORD` env vars.

### Matches & Live Feed (M2)
- **`GET /api/matches`** -> `200 {"matches": [...]}` including active `game_id`, derived `scoreboard` (runs, wickets, overs, run_rate, target/RRR if innings 2, last_seq), and `prediction_window` (`{game_id, innings, over, open}`).
- **`GET /api/matches/:id/balls?since=<seq>`**
  - Default `since=0`. Returns `{"balls": [...]}` for `match_id = :id` with `seq > since` ordered `seq ASC`, plus `last_seq` and `scoreboard` for consistent snapshot hydration. Unknown match -> `404`.
- **`POST /api/matches/:id/simulate`** (**Admin only:** `401` unauth, `403` fan)
  - Triggers immediate ball emission (or accepts custom ball payload for deterministic testing) under the same `SELECT ... FOR UPDATE` match lock used by the simulator.

### WebSocket Realtime Hub (M3)
- **`WS /ws?matchId=<id>&since=<seq>`**
  - Every ball message has `"type": "ball"` and strictly increasing integer `"seq"`, plus `game_id`, delivery fields, and updated `scoreboard` & `prediction_window`.
  - Follow-up events on the same socket: `type: "commentary"` (updates ball `seq` in place without moving `lastSeq`), `type: "chat"`, `type: "chat_clear"`, `type: "leaderboard"`.

### Predictions & Leaderboard (M4)
- **`POST /api/matches/:id/predictions`** `{innings, over, bucket}` (Bearer auth)
  - Valid buckets: `"0-5"`, `"6-10"`, `"11+"` (invalid -> `422`).
  - Coordinates with ball insertion via `SELECT ... FOR UPDATE` on `matches` row.
  - Validates that `(innings, over)` is open (not yet started — first delivery including wide/no-ball locks the over -> `409 Conflict`) and is the eligible next over.
  - Duplicate `(game_id, user_id, innings, over_num)` -> `409 Conflict`.
- **`GET /api/matches/:id/leaderboard`**
  - Public. Aggregates points for the match (or active game + cumulative), ordered by `points DESC, exact_hits DESC, user_id ASC`.
  - Response `200`: `{"leaderboard": [{"user_id", "name", "points", "predictions_count", "exact_hits"}]}`.

### Fan Chat (M5)
- **`POST /api/matches/:id/chat`** `{text}` (Bearer auth)
  - Trimmed, `1..500` chars (`422` otherwise).
  - Atomic Redis Lua sliding-window rate limit: **5 messages per 10 seconds** per `(match_id, user_id)` -> `429 Too Many Requests` with `Retry-After`.
  - Synchronous async-I/O AI moderation -> `422 Unprocessable Entity` on abuse.
  - Persists to `chat_messages` and publishes `type: "chat"` over Redis Pub/Sub.
- **`GET /api/matches/:id/chat`** -> last 50 messages chronologically.
- When a game ends, delete that match's `chat_messages` and publish `type: "chat_clear"`.

### Ask the Match (M6b)
- **`POST /api/matches/:id/ask`** `{question}` -> `200 {"answer": "..."}`.

---

## 5. Gap-Free Reconnect Replay & Realtime Fan-Out (M3)

1. **Subscribe First:** On WS connect with `matchId` and `since`, register a bounded per-connection `asyncio.Queue` on the Redis Pub/Sub channel `match:{matchId}` in **buffering mode** before querying Postgres.
2. **DB Replay:** Query Postgres `SELECT * FROM balls WHERE match_id = :id AND seq > :since ORDER BY seq ASC` and flush as `type: "ball"` frames, updating `last_sent_seq`.
3. **Drain & Deduplicate:** Drain buffered frames: discard any `ball` with `seq <= last_sent_seq`; send any `ball` with `seq > last_sent_seq` (and if a gap `seq > last_sent_seq + 1` is ever detected after a Redis hiccup, auto-fetch the missing range from Postgres before continuing).
4. **Slow-Client Protection:** Pre-serialize each broadcast frame once; send with per-client write timeout / bounded queue so one stalled client never blocks fan-out to other clients.

---

## 6. Cricket Engine & Always-Live Demo Simulator (M2)

- **Pure Python `cricket_engine.py`** (zero FastAPI/DB/Redis imports, easily unit-tested):
  - `is_legal = extra_type not in ("wide", "noball")`
  - `overs = f"{legal_balls // 6}.{legal_balls % 6}"`
  - `run_rate = round(total_runs * 6 / legal_balls, 2)` if `legal_balls > 0` else `0.0`
  - `byes` / `legbyes` count toward team runs, not batter or bowler runs; `run_out` credits `dismissed_batter` as out without crediting the bowler; chase completes immediately when innings 2 runs surpass innings 1 total.
- **Dedicated Simulator Process (`python -m app.simulator`):**
  - Uses a **monotonic clock** targeting `2.0s` per ball (`<= 3.0s` hard requirement guaranteed).
  - **Zero pause** between games: when a game concludes (target chased, overs complete, or all out), immediately opens a new `games` row on `match_id = "demo"` and continues emitting balls with strictly increasing `seq`.

---

## 7. Prediction Locking & Scoring Rules (M4)

- **Concurrency:** Both `POST /api/matches/:id/predictions` and ball insertion acquire `SELECT * FROM matches WHERE id = :match_id FOR UPDATE` inside the DB transaction.
- **Locking:** First delivery of an over (even a wide or no-ball) locks predictions for that over (`409 Conflict`). Only the next eligible over is open.
- **Idempotent Scoring (`10` / `3` / `0`):**
  - Buckets mapped to `{"0-5": 0, "6-10": 1, "11+": 2}`.
  - Distance `0` (exact) -> **`10` pts**; distance `1` (adjacent) -> **`3` pts**; distance `2` -> **`0` pts**.
  - Scored on the 6th legal ball of the over (or mid-over innings end) using `UPDATE predictions SET points_awarded = :pts WHERE game_id = :gid AND innings = :inn AND over_num = :ov AND points_awarded IS NULL`. Broadcasts updated `type: "leaderboard"`.

---

## 8. Multi-Provider Free-Tier AI Architecture (M5 & M6)

Because Groq's Free Plan is capped at **10 RPM / 100 RPD** per model (Dec 2026) and OpenRouter `:free` is **20 RPM / 50 RPD**, we abstract all LLM calls behind `AIProvider` with automatic rotation and zero billing risk:
- **Ball Commentary (M6a — Non-Blocking):**
  - Triggered via `asyncio.create_task` with bounded concurrency semaphore + short timeout + 1 retry *after* ball commit and WS broadcast.
  - Input strictly limited to the single ball's fields (never invents shot types or external trivia).
  - Provider chain: **Gemini AI Studio Free Tier** (`gemini-2.5-flash-lite` / `gemma`) -> **Groq Free Tier** (`openai/gpt-oss-20b` / `qwen/qwen3.8-27b`) -> **OpenRouter `:free`** -> concise factual fallback if all free quotas return `429`.
- **Chat Moderation (M5 — Synchronous `HTTP 422`):**
  - Fast local English + Hinglish abuse pre-filter blocks clear abuse instantly at 0 quota cost.
  - Remaining messages checked via async HTTP call to **Groq (`openai/gpt-oss-20b`)** -> Gemini Free Tier fallback. Returns `422` on abuse.
- **Ask the Match (M6b — Hybrid Intent + Deterministic SQL):**
  1. Cache lookup in Redis: `ask:{match_id}:{game_id}:{last_seq}:{normalized_question}`.
  2. LLM intent classification into validated intents (`TOP_SCORER`, `MOST_WICKETS`, `CURRENT_SCORE`, `RUN_RATE`, `OVER_RUNS`, `PLAYER_STATS`, `FALL_OF_WICKETS`, `GENERAL_MATCH_QUERY`, `UNSUPPORTED`).
  3. Primary intents execute **deterministic SQL/Python queries** and format verified answers—making prompt injection and invented numbers impossible.
  4. `UNSUPPORTED` (weather, career stats, future outcomes, other matches) returns an explicit refusal.
  5. `GENERAL_MATCH_QUERY` uses a compact Verified Match Facts JSON at `temperature = 0.0` with strict refusal instructions.

---

## 9. Mobile-First Frontend & Offline PWA Bonus (M7 + Bonus)

- **State Architecture:**
  - **TanStack Query:** REST queries (`GET /api/matches`, initial ball/scoreboard snapshot, leaderboard, chat history).
  - **Zustand (`matchStore`):** Live scoreboard, deliveries list, `lastSeq`, connection state (`live` / `reconnecting` / `offline`), live chat.
  - **IndexedDB (`offline/storage.ts`):** Persists latest `{scoreboard, balls, lastSeq, updatedAt}` snapshot on every update.
- **Refresh & Reconnect Flow:** Fetch consistent snapshot (`scoreboard`, `balls`, `last_seq`) -> hydrate Zustand -> connect `/ws?matchId=demo&since=<last_seq>`. Never advance `lastSeq` on `commentary`, `chat`, or `leaderboard` events.
- **Offline PWA Bonus (`vite-plugin-pwa`):** Web app manifest + service worker precaching app shell; when offline (including full page refresh while offline), renders the cached IndexedDB scorecard with an explicit **Offline + Last Updated** indicator, then seamlessly replays missed deliveries upon reconnect.
- **UI & Accessibility:** Clean dark charcoal broadcast theme with emerald live accents and red wicket badges; sticky scoreboard, last-6-balls strip, concise screen-reader live region for deliveries (without flooding SR), loading/empty/error states, and full keyboard navigation.

---

## 10. Testing & Verification Matrix

- **Contract Tests (`test_contract.py`):** All required endpoints and status codes (`200`, `201`, `401`, `403`, `409`, `422`, `429`), RBAC enforcement, prediction locking/duplicates, chat rate limit & moderation, Ask the Match.
- **Unit & Concurrency Tests (`test_unit.py`):** Cricket engine edge cases (wides, no-balls, byes, run-outs, mid-over chase), `10`/`3`/`0` idempotent scoring, concurrent prediction vs ball-start race, multiple `demo` game loops with zero stat contamination, atomic Lua rate limit, AI grounding & prompt-injection refusal.
- **Realtime Load & Reconnect Tests (`test_realtime.py`):** 50 concurrent WS clients verifying 100% delivery, 0 gaps/duplicates, and max latency `< 1.0s`; disconnect/reconnect replay; slow-client isolation.

---

## 11. Walkthrough Notes

- **Reconnect Replay:** Monotonic per-match `seq` + subscribe-before-replay buffering + DB gap recovery.
- **Anti-Hallucination:** Hybrid intent classification -> deterministic SQL/Python calculations + `UNSUPPORTED` refusal + ball-only async commentary.
- **100,000 Concurrent Fans:** Rather than guessing blindly, we would profile actual CPU, bandwidth, memory, and DB load under realistic traffic—noting that unsharded fan chat broadcast amplification ($O(N \times M)$) is often a major pressure point that can be mitigated by sharding chat into smaller rooms ("stands"), alongside gateway horizontal scaling and recent-ball caching if reconnect storms pressure Postgres.

---

## 12. Running & Verifying Locally

```sh
test -f .env || cp .env.example .env
docker compose up --build -d
docker compose ps
curl -fsS http://localhost:3000/api/health
```

- **UI:** [http://localhost:3000](http://localhost:3000) (mobile-first and desktop layouts)
- **API Docs:** [http://localhost:8000/docs](http://localhost:8000/docs)
- **Trace Simulator → DB → UI:** `docker compose logs -f simulator api` alongside `curl -s http://localhost:3000/api/matches/demo/balls?current=true`
- **Backend Tests:** `docker compose run --rm --no-deps api python -m pytest -q`
- **Frontend Tests & Build:** `cd frontend && npm ci && node --test tests/*.test.mjs && npm run build`
- **50-Client Postgres/Redis Probe:**
  ```sh
  PROBE_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:28432/krik_probe \
  PROBE_REDIS_URL=redis://127.0.0.1:28379/0 python -m tests.probe_realtime
  ```
