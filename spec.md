# Krikbuzz Live — Technical Specification (`spec.md`)

## 1. Overview & Governance

**Krikbuzz Live** is a mobile-first, real-time cricket match centre engineered for sub-second ball fan-out, gap-free reconnect catch-up, over-by-over fan predictions with a live leaderboard, moderated realtime fan chat, and grounded AI commentary and Q&A.

### Tech Stack
- **Backend:** Python 3.11+, FastAPI, Uvicorn, SQLAlchemy 2.0 (async) + `asyncpg`
- **Database:** PostgreSQL 16 (source of truth for users, matches, sequenced balls, predictions, chat, innings summaries)
- **Cache / Pub-Sub / Locking / Rate Limiting:** Redis 7 (`redis.asyncio`)
- **Frontend:** React 18, Vite, TypeScript, Tailwind CSS (mobile-first, accessible)
- **AI / LLM:** Groq API (fast inference for ball commentary, chat moderation, "Ask the match", and Phase 2 innings summaries)
- **Infrastructure:** Docker Compose, Nginx (WebSocket-aware reverse proxy for Phase 2 G1), PaaS-ready Dockerfiles

### Agent & Execution Governance
- **Orchestrator:** Gemini Neon (media/medium mode)
- **Sub-Agents:** DeepSeek 4.1 Flash 1017 (medium mode), executed **sequentially** (one track at a time, never in parallel) to conserve API credits.
- **Execution Order:**
  1. **Phase 0:** `spec.md` (this document — single source of truth)
  2. **Phase 1 (Mandatory M1–M7):** Five sequential sub-agent tracks + full contract, unit, reconnect-replay, and 50-client `< 1s` load tests.
  3. **Phase 2 (Good-to-Have — strictly after Phase 1 passes all tests):**
     - **First: G2** — AI Innings Summary (3 highlights on innings end)
     - **Second: G1** — Scale WebSocket hub across 2 FastAPI instances behind Nginx with Redis Pub/Sub

---

## 2. Repository & Directory Layout

```text
.
├── spec.md
├── .env.example
├── docker-compose.yml
├── nginx/
│   └── nginx.conf
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── app/
│   │   ├── main.py              # FastAPI app, lifespan, simulator boot, routers
│   │   ├── config.py            # Pydantic settings (DATABASE_URL, REDIS_URL, GROQ_API_KEY, JWT_SECRET)
│   │   ├── db.py                # Async SQLAlchemy engine, session factory, init_db
│   │   ├── models.py            # ORM models (users, matches, balls, predictions, chat_messages, innings_summaries)
│   │   ├── schemas.py           # Pydantic request/response schemas
│   │   ├── auth.py              # Password hashing (bcrypt), JWT encode/decode, get_current_user, require_admin
│   │   ├── routers/
│   │   │   ├── health.py        # GET /api/health
│   │   │   ├── auth.py          # POST /api/auth/signup, POST /api/auth/login
│   │   │   ├── matches.py       # GET /api/matches, GET /api/matches/:id/balls, POST /api/matches/:id/simulate
│   │   │   ├── predictions.py   # POST /api/matches/:id/predictions, GET /api/matches/:id/leaderboard
│   │   │   ├── chat.py          # POST /api/matches/:id/chat, GET /api/matches/:id/chat
│   │   │   ├── ask.py           # POST /api/matches/:id/ask
│   │   │   └── ws.py            # WS /ws?matchId=<id>&since=<seq>
│   │   └── services/
│   │       ├── scoreboard.py    # Deterministic cricket math & scorecard aggregation
│   │       ├── simulator.py     # Always-live 'demo' ball simulator with Redis leader lock
│   │       ├── pubsub.py        # Redis Pub/Sub manager & gap-free reconnect replay hub
│   │       ├── predictions.py   # Over-start locking & end-of-over scoring (10/4/0)
│   │       ├── ratelimit.py     # Redis sliding-window rate limiter (5 msgs / 10s)
│   │       └── ai.py            # Groq commentary (async), moderation (422), grounded Ask, G2 summary
│   └── tests/
│       ├── conftest.py
│       ├── test_contract.py     # All required REST/WS endpoints & status codes
│       ├── test_unit.py         # Cricket math, prediction locking/scoring, rate limit, AI grounding
│       └── test_realtime.py     # 50-client <1s fan-out + disconnect/reconnect replay
└── frontend/
    ├── Dockerfile
    ├── package.json
    ├── vite.config.ts
    ├── index.html
    └── src/
        ├── main.tsx
        ├── App.tsx
        ├── api/client.ts        # Typed REST client + Bearer token handling
        ├── hooks/useMatchWs.ts  # Auto-reconnecting WS hook tracking lastSeq
        ├── types.ts
        └── components/
            ├── Scoreboard.tsx
            ├── BallFeed.tsx
            ├── PredictionsPanel.tsx
            ├── Leaderboard.tsx
            ├── FanChat.tsx
            ├── AskMatch.tsx
            └── AuthModal.tsx
```

---

## 3. PostgreSQL Database Schema

All timestamps use `TIMESTAMPTZ DEFAULT NOW()`.

### `users`
- `id`: `SERIAL PRIMARY KEY`
- `email`: `VARCHAR(255) NOT NULL UNIQUE`
- `password_hash`: `VARCHAR(255) NOT NULL`
- `name`: `VARCHAR(120) NOT NULL`
- `role`: `VARCHAR(20) NOT NULL DEFAULT 'fan'` (`CHECK (role IN ('fan', 'admin'))`)
- `created_at`: `TIMESTAMPTZ NOT NULL DEFAULT NOW()`

### `matches`
- `id`: `VARCHAR(64) PRIMARY KEY` (e.g., `'demo'`)
- `title`: `VARCHAR(255) NOT NULL`
- `team_a`: `VARCHAR(100) NOT NULL`
- `team_b`: `VARCHAR(100) NOT NULL`
- `status`: `VARCHAR(32) NOT NULL DEFAULT 'live'` (`'live' | 'innings_break' | 'completed'`)
- `current_innings`: `INTEGER NOT NULL DEFAULT 1`
- `overs_limit`: `INTEGER NOT NULL DEFAULT 5` (5 overs/innings for `'demo'` so over predictions, innings transitions, and match loops occur cleanly during demos)
- `created_at`: `TIMESTAMPTZ NOT NULL DEFAULT NOW()`

### `balls`
- `id`: `SERIAL PRIMARY KEY`
- `match_id`: `VARCHAR(64) NOT NULL REFERENCES matches(id) ON DELETE CASCADE`
- `seq`: `INTEGER NOT NULL`
- `innings`: `INTEGER NOT NULL` (`1` or `2`)
- `over_num`: `INTEGER NOT NULL` (1-indexed over number: `1, 2, ...`)
- `ball_in_over`: `INTEGER NOT NULL` (legal delivery index within the over `1..6`; for illegal deliveries like wide/noball, holds current legal count `0..5`)
- `is_legal`: `BOOLEAN NOT NULL DEFAULT TRUE`
- `runs_off_bat`: `INTEGER NOT NULL DEFAULT 0`
- `extras`: `INTEGER NOT NULL DEFAULT 0`
- `extra_type`: `VARCHAR(16) NOT NULL DEFAULT 'none'` (`'none' | 'wide' | 'noball' | 'bye' | 'legbye'`)
- `is_wicket`: `BOOLEAN NOT NULL DEFAULT FALSE`
- `wicket_type`: `VARCHAR(32)` (nullable: `'bowled' | 'caught' | 'lbw' | 'run_out' | 'stumped' | null`)
- `striker`: `VARCHAR(100) NOT NULL`
- `non_striker`: `VARCHAR(100) NOT NULL`
- `bowler`: `VARCHAR(100) NOT NULL`
- `commentary`: `TEXT` (nullable; populated asynchronously after ball fan-out)
- `created_at`: `TIMESTAMPTZ NOT NULL DEFAULT NOW()`
- **Constraints & Indexes:**
  - `UNIQUE (match_id, seq)`
  - `INDEX idx_balls_match_seq ON balls (match_id, seq)`
  - `INDEX idx_balls_match_innings_over ON balls (match_id, innings, over_num)`

**Sequence Allocation Rule:** Every ball insertion acquires `SELECT pg_advisory_xact_lock(hashtext(:match_id))` inside the DB transaction, computes `next_seq = COALESCE(MAX(seq), 0) + 1`, inserts the ball, and commits before publishing to Redis. This guarantees strictly increasing, gap-free `seq` values per match even under concurrent requests.

### `predictions`
- `id`: `SERIAL PRIMARY KEY`
- `match_id`: `VARCHAR(64) NOT NULL REFERENCES matches(id) ON DELETE CASCADE`
- `user_id`: `INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE`
- `innings`: `INTEGER NOT NULL`
- `over_num`: `INTEGER NOT NULL`
- `bucket`: `VARCHAR(10) NOT NULL` (`CHECK (bucket IN ('0-5', '6-10', '11+'))`)
- `points_awarded`: `INTEGER` (nullable until the over completes)
- `created_at`: `TIMESTAMPTZ NOT NULL DEFAULT NOW()`
- **Constraints & Indexes:**
  - `UNIQUE (match_id, user_id, innings, over_num)`
  - `INDEX idx_predictions_scoring ON predictions (match_id, innings, over_num)`

### `chat_messages`
- `id`: `SERIAL PRIMARY KEY`
- `match_id`: `VARCHAR(64) NOT NULL REFERENCES matches(id) ON DELETE CASCADE`
- `user_id`: `INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE`
- `user_name`: `VARCHAR(120) NOT NULL`
- `text`: `TEXT NOT NULL`
- `created_at`: `TIMESTAMPTZ NOT NULL DEFAULT NOW()`
- **Indexes:**
  - `INDEX idx_chat_match_created ON chat_messages (match_id, created_at DESC)`

### `innings_summaries` (Phase 2 — G2)
- `id`: `SERIAL PRIMARY KEY`
- `match_id`: `VARCHAR(64) NOT NULL REFERENCES matches(id) ON DELETE CASCADE`
- `innings`: `INTEGER NOT NULL`
- `summary`: `TEXT NOT NULL`
- `highlights`: `JSONB NOT NULL` (array of 3 concise highlight strings)
- `created_at`: `TIMESTAMPTZ NOT NULL DEFAULT NOW()`
- **Constraints:**
  - `UNIQUE (match_id, innings)`

---

## 4. Required REST & WebSocket API Contracts

All protected endpoints accept `Authorization: Bearer <jwt>`. Missing or invalid token returns `401 Unauthorized`.

### Health
- **`GET /api/health`**
  - Response `200`: `{"status": "ok"}`

### Auth & Roles (M1)
- **`POST /api/auth/signup`**
  - Body: `{"email": "fan@example.com", "password": "secret", "name": "Aarav"}`
  - Always creates `role = "fan"` (server-enforced; ignores any client-supplied role).
  - Duplicate email -> `409 Conflict`.
  - Response `200`/`201`:
    ```json
    {
      "token": "<jwt>",
      "user": { "id": 1, "email": "fan@example.com", "name": "Aarav", "role": "fan" }
    }
    ```
- **`POST /api/auth/login`**
  - Body: `{"email": "fan@example.com", "password": "secret"}`
  - Invalid credentials -> `401 Unauthorized`.
  - Response `200`: `{"token": "<jwt>", "user": {"id": 1, "email": "...", "name": "...", "role": "fan"|"admin"}}`
- **Seeded Admin:** On startup, `init_db` ensures an admin user exists (configured via `ADMIN_EMAIL` / `ADMIN_PASSWORD` env vars with sensible dev defaults) and ensures the `'demo'` match exists.

### Matches & Live Feed (M2)
- **`GET /api/matches`**
  - Public. Returns list of matches with live derived scoreboard summary.
  - Response `200`:
    ```json
    {
      "matches": [
        {
          "id": "demo",
          "title": "India vs Australia — Live Demo T5",
          "team_a": "India",
          "team_b": "Australia",
          "status": "live",
          "current_innings": 1,
          "overs_limit": 5,
          "scoreboard": {
            "innings": 1,
            "batting_team": "India",
            "runs": 42,
            "wickets": 1,
            "legal_balls": 18,
            "overs": "3.0",
            "run_rate": 14.0,
            "last_seq": 19
          }
        }
      ]
    }
    ```
- **`GET /api/matches/:id/balls?since=<seq>`**
  - Public. `since` defaults to `0`. Returns every ball for match `:id` with `seq > since`, strictly ordered by `seq ASC`.
  - Unknown match -> `404 Not Found`.
  - Response `200`: `{"balls": [ ... ]}` where each ball includes `seq`, `innings`, `over_num`, `ball_in_over`, `is_legal`, `runs_off_bat`, `extras`, `extra_type`, `is_wicket`, `wicket_type`, `striker`, `non_striker`, `bowler`, `commentary`, `created_at`.
- **`POST /api/matches/:id/simulate`**
  - **Admin only** (`401` if unauthenticated, `403` if `role != "admin"`).
  - Optional body: `{"action": "ball" | "start" | "pause" | "reset", "ball": {...}}` (defaults to emitting one realistic ball immediately when called with `{}` or no body).
  - Persists ball with next `seq`, triggers prediction scoring if over ended, publishes to Redis, and kicks off async commentary.
  - Response `200`: `{"ball": {...}, "scoreboard": {...}}`.

### WebSocket Realtime Hub (M3)
- **`WS /ws?matchId=<id>&since=<seq>`**
  - `since` defaults to `0` (if omitted or invalid, treated as `0`).
  - Every ball frame MUST contain `"type": "ball"` and an increasing integer `"seq"`:
    ```json
    {
      "type": "ball",
      "matchId": "demo",
      "seq": 20,
      "innings": 1,
      "over_num": 4,
      "ball_in_over": 1,
      "is_legal": true,
      "runs_off_bat": 4,
      "extras": 0,
      "extra_type": "none",
      "is_wicket": false,
      "wicket_type": null,
      "striker": "V. Kohli",
      "non_striker": "R. Sharma",
      "bowler": "M. Starc",
      "commentary": null,
      "scoreboard": { "innings": 1, "runs": 46, "wickets": 1, "legal_balls": 19, "overs": "3.1", "run_rate": 14.53, "last_seq": 20 },
      "created_at": "2026-12-23T12:00:00Z"
    }
    ```
  - Additional event types on the same socket:
    - `{"type": "commentary", "matchId": "demo", "seq": 20, "commentary": "Cracking cover drive through the gap for four!"}`
    - `{"type": "chat", "matchId": "demo", "id": 5, "user_id": 1, "user_name": "Aarav", "text": "What a shot!", "created_at": "..."}`
    - `{"type": "leaderboard", "matchId": "demo", "leaderboard": [...]}`
    - `{"type": "innings_summary", "matchId": "demo", "innings": 1, "summary": "...", "highlights": ["...", "...", "..."]}` (Phase 2 G2)

### Predictions & Leaderboard (M4)
- **`POST /api/matches/:id/predictions`**
  - Requires Bearer auth.
  - Body: `{"innings": 1, "over": 4, "bucket": "6-10"}` (`bucket` must be `"0-5"`, `"6-10"`, or `"11+"`; invalid bucket -> `422`).
  - Locked over -> `409 Conflict` (`{"detail": "Over has already started; predictions are locked"}`).
  - Duplicate prediction by same user for same `(match_id, innings, over)` -> `409 Conflict`.
  - Response `200`/`201`: `{"prediction": {"id": 1, "match_id": "demo", "innings": 1, "over": 4, "bucket": "6-10", "points_awarded": null}}`.
- **`GET /api/matches/:id/leaderboard`**
  - Public. Returns ranked fans ordered by `points DESC`, `exact_hits DESC`, `user_id ASC`.
  - Response `200`: `{"leaderboard": [{"user_id": 1, "name": "Aarav", "points": 14, "predictions_count": 2, "exact_hits": 1}]}`.

### Fan Chat (M5)
- **`POST /api/matches/:id/chat`**
  - Requires Bearer auth.
  - Body: `{"text": "Come on India!"}` (trimmed; empty or >500 chars -> `422`).
  - Rate limit exceeded (`> 5` messages in sliding 10s window per user per match) -> `429 Too Many Requests`.
  - Blocked by AI moderation -> `422 Unprocessable Entity` (`{"detail": "Message blocked by moderation"}`).
  - Otherwise persisted in `chat_messages` and published to Redis channel `match:{id}` as `type: "chat"`.
  - Response `200`/`201`: `{"message": {"id": 5, "match_id": "demo", "user_id": 1, "user_name": "Aarav", "text": "Come on India!", "created_at": "..."}}`.
- **`GET /api/matches/:id/chat`**
  - Public. Returns last 50 chat messages ordered chronologically for initial UI hydration.

### Ask the Match (M6b)
- **`POST /api/matches/:id/ask`**
  - Body: `{"question": "Who is the top scorer?"}` (non-empty string).
  - Response `200`: `{"answer": "..."}`.

---

## 5. Gap-Free Reconnect Replay & Realtime Fan-Out (M3)

To guarantee that a fan who disconnects at `seq = k` receives every missed ball `(k+1, k+2, ...)` in exact order with **zero gaps and zero duplicates** before live deliveries:

1. **Subscribe First:** On WebSocket accept for `matchId` and `since`, immediately register an `asyncio.Queue` subscribed to Redis Pub/Sub channel `match:{matchId}` in **buffering mode**.
2. **Query Missed Balls:** Query PostgreSQL for `SELECT * FROM balls WHERE match_id = :matchId AND seq > :since ORDER BY seq ASC`.
3. **Flush Replay:** Send each DB row to the client as a `type: "ball"` message, updating `last_sent_seq = ball.seq`.
4. **Drain & Deduplicate Buffer:** Drain all queued live messages that arrived while the DB query was running:
   - If `msg["type"] == "ball"` and `msg["seq"] <= last_sent_seq`, **discard** (already sent during DB replay).
   - If `msg["type"] == "ball"` and `msg["seq"] > last_sent_seq`, send and update `last_sent_seq`.
   - Forward non-ball events (`commentary`, `chat`, `leaderboard`, `innings_summary`).
5. **Live Pass-Through:** Switch the connection to direct live forwarding from the Redis Pub/Sub dispatcher.

**Latency Budget:** Ball JSON is serialized once before publishing to Redis and broadcast concurrently across connected sockets so 50+ clients receive each ball well within `< 1000ms` (target `< 100ms` local).

---

## 6. Cricket Math, Scoreboard Derivation & Demo Simulator (M2)

### Deterministic Scoreboard Rules
All scoreboard values for an innings are derived solely from rows in `balls` for `(match_id, innings)`:
- **Legal delivery:** `is_legal = (extra_type not in ("wide", "noball"))`
- **Total runs:** `SUM(runs_off_bat + extras)`
- **Wickets:** `COUNT(*) WHERE is_wicket = TRUE`
- **Legal balls:** `COUNT(*) WHERE is_legal = TRUE`
- **Overs string:** `f"{legal_balls // 6}.{legal_balls % 6}"` (e.g., 6 legal balls = `"1.0"`, 7 legal balls = `"1.1"`; wides and no-balls never increment overs)
- **Run rate:** `round(total_runs / (legal_balls / 6.0), 2)` if `legal_balls > 0` else `0.0`

### Always-Live `demo` Simulator
- Runs automatically inside FastAPI lifespan when `ENABLE_SIMULATOR=true` (default `true`).
- Emits at least 1 ball every `2.5` seconds (`SIMULATOR_INTERVAL_SEC`, default `2.5`, max `3.0`).
- **Leader Lock (for G1 multi-instance safety):** Acquires Redis lock `SET sim:leader:demo <instance_id> NX EX 10` and renews TTL every `4s`. Only the leader instance emits balls for `demo`, preventing duplicate deliveries across replicas.
- **Infinite Loop:** Plays realistic 2-innings T5 matches (5 overs per innings, 10 wickets max). When innings 1 ends (30 legal balls or 10 wickets), switches to innings 2 (triggering G2 innings summary in Phase 2). When innings 2 ends (target chased, overs complete, or all out), pauses briefly (`5s`), archives/resets innings state while **preserving strictly increasing `seq`** (never resetting `seq` backwards so connected clients never lose ordering), and starts the next loop.

---

## 7. Prediction Locking & Scoring Rules (M4)

### Buckets
- `"0-5"`: total runs in over `<= 5`
- `"6-10"`: total runs in over `6..10`
- `"11+"`: total runs in over `>= 11`

### Locking & Uniqueness
- Predictions are allowed **only before the target over begins**:
  - Reject with `409 Conflict` if `innings < match.current_innings`, or if any ball already exists in `balls` with `(match_id, innings, over_num >= over)`.
  - Reject with `409 Conflict` if `over < 1` or `over > match.overs_limit`.
- Enforced at the database level via `UNIQUE (match_id, user_id, innings, over_num)` — duplicate predictions return `409 Conflict`.

### Scoring Rules (Revised Plan)
Triggered automatically when the **6th legal ball** of `(match_id, innings, over_num)` is recorded (or if the innings ends via 10th wicket mid-over):
1. Compute `over_runs = SUM(runs_off_bat + extras)` for `(match_id, innings, over_num)`.
2. Map `over_runs` to `actual_bucket` (`"0-5"`, `"6-10"`, or `"11+"`).
3. Award points to every unscored prediction for `(match_id, innings, over_num)`:
   - **Exact bucket match:** `10` points
   - **Adjacent bucket match** (`"0-5" <-> "6-10"` or `"6-10" <-> "11+"`): **`4` points** *(defined via constant `ADJACENT_BUCKET_POINTS = 4` per revised plan)*
   - **Non-adjacent (`"0-5" <-> "11+"`):** `0` points
4. Persist `points_awarded` and broadcast updated `type: "leaderboard"` over Redis Pub/Sub.

---

## 8. Fan Chat Rate Limiting & Moderation (M5)

- **Rate Limit:** Redis sliding-window sorted set at key `ratelimit:chat:{match_id}:{user_id}`:
  - Window: `10` seconds, Max: `5` messages.
  - On request: remove entries with `score < now - 10.0`; if `ZCARD >= 5`, return `429 Too Many Requests` with `Retry-After`. Otherwise add `(now, uuid)` and `EXPIRE 15`.
- **AI Moderation (Groq):**
  - Runs synchronously before persisting or broadcasting the chat message.
  - Uses fast Groq model (e.g., `llama-3.1-8b-instant`) with a strict JSON/label classifier (`ALLOW` vs `BLOCK`) checking for abuse, slurs, hate speech, threats, harassment, or profanity.
  - If `BLOCK`, return `HTTP 422 Unprocessable Entity` (`{"detail": "Message blocked by moderation"}`) and do not store or broadcast.
  - Deterministic local abuse-filter fallback runs when `GROQ_API_KEY` is unset or on network failure so unit/contract tests remain reliable offline.

---

## 9. Groq AI Features & Anti-Hallucination Guardrails (M6 & Phase 2 G2)

### M6(a) Non-Blocking Ball Commentary
- Scheduled via `asyncio.create_task` **after** the ball is committed to Postgres and published to Redis/WS.
- Input to Groq is **strictly limited to the single ball's structured fields** (`innings`, `over_num`, `ball_in_over`, `striker`, `bowler`, `runs_off_bat`, `extras`, `extra_type`, `is_wicket`, `wicket_type`). No external trivia or unverified match history is injected.
- Temperature `0.4`, max tokens `60`, timeout `5s`.
- Writes result to `balls.commentary` and publishes `{"type": "commentary", "matchId": ..., "seq": ..., "commentary": ...}` so the UI hydrates the line in place without ever delaying the live ball feed.

### M6(b) Grounded "Ask the Match"
- **Zero-Hallucination Pipeline:**
  1. FastAPI queries Postgres for all balls of `match_id` and deterministically computes a compact **Verified Match Facts JSON**:
     - Match metadata & current status
     - Scoreboard per innings (`runs`, `wickets`, `overs`, `run_rate`)
     - Batting scorecard per innings (`player`, `runs`, `balls`, `fours`, `sixes`, `strike_rate`, `out`, `dismissal`)
     - Bowling scorecard per innings (`bowler`, `overs`, `runs_conceded`, `wickets`, `economy`)
     - Over-by-over run totals
     - Fall of wickets list (`wicket_num`, `score`, `over`, `batter`, `bowler`)
     - Last 12 deliveries
  2. If `balls` is empty, immediately return `"No deliveries have been recorded for this match yet, so I cannot answer match stats questions."`
  3. Send the Verified Match Facts JSON + user question to Groq at **`temperature = 0.0`** with a strict system prompt:
     - Answer **only** using numbers and facts present in the Verified Match Facts JSON.
     - Never invent, extrapolate, or guess any statistic, player, weather, venue detail, or career record.
     - If the question cannot be answered from the provided JSON, refuse clearly: `"I cannot answer that because the match data does not contain this information."`
  4. Offline deterministic fallback (when `GROQ_API_KEY` is absent in unit tests) handles core factual queries (top scorer, most wickets, current score/run rate) directly from the verified JSON and refuses unknown questions.

### Phase 2 G2 — AI Innings Summary
- Triggered asynchronously when an innings finishes.
- Feeds the verified innings batting/bowling/over totals JSON to Groq to produce a concise 1-paragraph summary and **3 grounded highlights** (`JSON` array of 3 strings).
- Persisted to `innings_summaries` and broadcast as `type: "innings_summary"`.

---

## 10. Mobile-First Frontend Specification (M7)

- **Layout:** Mobile-first single-column layout (`360px+`) with sticky live scoreboard header and accessible tab bar (`Feed`, `Predict`, `Chat`, `Ask`), expanding cleanly to a multi-panel broadcast layout on tablet/desktop (`lg:`).
- **Live Scoreboard:** Runs/wickets, overs (`legal_balls` only), run rate, current batters/bowler, connection status pill (`Live` / `Reconnecting...`), wrapped in `aria-live="polite"`.
- **Ball-by-Ball Feed:** Reverse-chronological balls with visual badges (`4`, `6`, `W`, `WD`, `NB`) and live-hydrated AI commentary lines.
- **Predictions & Leaderboard:** Shows next open over for prediction (`0-5`, `6-10`, `11+`), locks buttons once over begins, shows user's active/scored predictions, and renders live-updating leaderboard.
- **Fan Chat:** Realtime message list, input form, clear inline feedback for rate-limit (`429`) and moderation block (`422`).
- **Ask the Match:** Suggested quick chips ("Who is the top scorer?", "Best bowler so far?", "Current run rate?") + free-text input displaying grounded answers.
- **Resilient WebSocket Hook (`useMatchWs`):** Tracks `lastSeq`, reconnects with exponential backoff (`500ms` -> `1s` -> `2s` -> max `5s`) appending `?matchId=<id>&since=${lastSeq}`, deduplicates incoming balls by `seq`.
- **States & Accessibility:** Loading skeletons, empty states, error banners with retry, semantic landmarks (`header`, `main`, `nav`), keyboard-operable tabs/modals, visible focus rings, and screen-reader labels.

---

## 11. Testing & Verification Matrix

1. **Contract Tests (`backend/tests/test_contract.py`):**
   - `GET /api/health` -> `200 {"status": "ok"}`
   - `POST /api/auth/signup` & `/login` -> token + user, server-enforced `fan` role, `409` duplicate email, `401` bad creds
   - `POST /api/matches/:id/simulate` -> `401` unauth, `403` fan, `200` admin
   - `GET /api/matches` and `GET /api/matches/:id/balls?since=<seq>` -> strict `seq > since` ordering
   - `POST /api/matches/:id/predictions` & `GET /api/matches/:id/leaderboard` -> valid prediction, `409` duplicate, `409` locked over
   - `POST /api/matches/:id/chat` -> `200` clean message, `422` abusive message, `429` after 5 msgs in 10s
   - `POST /api/matches/:id/ask` -> `200 {"answer": "..."}`
2. **Unit Tests (`backend/tests/test_unit.py`):**
   - Scoreboard math with wides, no-balls, byes, wickets, and run rate
   - Prediction scoring: `10` (exact), `4` (adjacent), `0` (non-adjacent)
   - Sliding-window rate limiter boundary behavior
   - AI grounding: verifies exact top-scorer stat and refusal for unanswerable questions (e.g., "What is the weather in Mumbai?")
3. **Realtime Load & Reconnect Tests (`backend/tests/test_realtime.py`):**
   - **50 Concurrent Clients:** Connect 50 WebSocket clients to `demo`, emit balls, assert all 50 receive every ball with `type == "ball"` and increasing `seq` within `< 1.0s`.
   - **Reconnect Replay:** Disconnect a client at `seq = N`, emit 5 balls, reconnect with `since = N`, assert client receives `N+1..N+5` in exact order with no gaps or duplicates before live ball `N+6`.
4. **Phase 2 Verification (after Phase 1 passes):**
   - **G2:** Innings end triggers `innings_summaries` row with 3 highlights and broadcasts `type: "innings_summary"`.
   - **G1:** With 2 FastAPI instances (`api-1`, `api-2`) behind Nginx, ball emitted on `api-1` reaches WS client on `api-2` in `< 1.0s`, and Redis leader lock ensures only one `demo` simulator emits balls.

---

## 12. Walkthrough Defense & Scale Analysis (100,000 Concurrent Fans)

### 1. How a Reconnecting Fan Never Misses a Ball
Every ball has a monotonically increasing per-match `seq` assigned under a Postgres transaction advisory lock. The client persists `lastSeq` and reconnects to `/ws?matchId=<id>&since=<lastSeq>`. The server subscribes to the Redis match channel into a per-connection buffer **before** querying Postgres for `seq > since`, replays DB rows in order, then drains the buffer deduplicating any `seq <= last_sent_seq` before entering live streaming.

### 2. How We Stop the AI from Inventing Stats
- **Commentary:** Receives only the single ball's structured fields—never unverified history—and runs asynchronously so it never blocks the live feed.
- **Ask the Match:** All aggregations (top scorer, bowling figures, over totals, fall of wickets) are computed deterministically in SQL/Python and passed as a Verified Match Facts JSON at `temperature = 0.0` with a strict refusal prompt for anything not present in the JSON.

### 3. What Breaks First at 100,000 Concurrent Fans
1. **Single-Process WebSocket & Event Loop Ceiling (breaks first):** A single Python/Uvicorn process hits file descriptor limits, RAM per socket, and CPU serialization overhead fanning out to 100k sockets within `< 1s`.
   - *Fix:* Horizontally scale stateless WS gateway pods behind L4/L7 load balancers, pre-serialize each broadcast frame once into bytes, and shard pub/sub fan-out (e.g., Redis Cluster / NATS / dedicated Go or Rust edge fan-out nodes).
2. **Reconnect Storms (Thundering Herd) on PostgreSQL:** If a mobile cell tower drops 20,000 fans simultaneously, 20k reconnect queries hitting `balls` in Postgres will exhaust DB connections and CPU.
   - *Fix:* Keep the last 100–300 serialized balls in a Redis Sorted Set (`ZRANGEBYSCORE match:{id}:recent (since +inf`) so 99% of short reconnects never touch Postgres, plus client-side jittered exponential backoff and PgBouncer + read replicas.
3. **Groq API Rate Limits & Latency:** Thousands of fans chatting or asking "Who is the top scorer?" simultaneously will hit LLM token/request limits.
   - *Fix:* Cache `/ask` answers keyed by `(match_id, last_seq, normalized_question)`, run a fast local/ML toxicity pre-filter before calling Groq for borderline chat messages, and generate ball commentary once per ball (not per fan).
4. **Chat Broadcast Amplification:** High-frequency chat from 100k users multiplies fan-out by \(O(N \times M)\).
   - *Fix:* Shard chat rooms ("stands") of 1k–5k fans, batch/coalesce chat frames every 200ms, and enforce strict per-user rate limits at the edge.
