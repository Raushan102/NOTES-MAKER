# Notes Maker backend

The backend for a private, subject-independent AI study-notes application. Each authenticated user can create separate subject notes, parse a syllabus into a hierarchy, generate versioned topic notes and quizzes, track reading and learning progress, practise across topics, receive remedial explanations, and chat with Dost.

The animation steps are never written by the AI. They come from tracers: plain
Python that runs the real algorithm and records every step (line number,
variables, what to draw, one fact). The AI writes only the notes, the narration
sentence of each step, the quiz questions and the chat replies.

The private subject-note flow does not use demo seed content. The legacy demo
flow can still use seed fallback when explicitly enabled.

## Database migrations

For Supabase PostgreSQL, apply `migrations/001_user_notes_rls.sql` through
`migrations/013_dost_mcp_edit_proposals.sql` in numerical order before starting
this backend. Migration 012 forces row-level security on every private-note
table; the API reapplies the authenticated database role and JWT claims at the
start of each transaction, including transactions opened after a commit. The
backend checks the migration marker at startup and refuses an outdated schema.
Do not run these migrations against a production project until its backup and
migration window are prepared.

## Requirements

- Python 3.11 or newer
- An API key for Gemini or Claude (optional; the demo runs offline without one)

## Setup

```bash
cd backend
python -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
.venv/bin/uvicorn app.main:app --reload
```

The server listens on http://localhost:8000. The database (`notes_maker.db`) is
created on first start. It starts empty by default: demo topics and seed content
are never inserted automatically. To opt into the legacy demo only, set
`AUTO_LOAD_SEED=true` in `.env` or run the explicit seed command below.

Fill in `.env` to use the AI:

```env
MODEL_PROVIDER=gemini
GOOGLE_API_KEY=your-key
MODEL_NOTES=model-name-from-the-provider-docs
MODEL_QUIZ=model-name-from-the-provider-docs
MODEL_REVIEW=model-name-from-the-provider-docs
MODEL_CHAT=model-name-from-the-provider-docs
```

Model names are never hard-coded, because they change often. Copy the exact
model string from the provider's model list:

- Gemini: https://ai.google.dev/gemini-api/docs/models
- Claude: https://platform.claude.com/docs/en/models/overview

### Switching from Gemini to Claude

Change the provider and the four model names in `.env`. Nothing else changes.

```env
MODEL_PROVIDER=anthropic
ANTHROPIC_API_KEY=your-key
MODEL_NOTES=model-name-from-the-provider-docs
MODEL_QUIZ=model-name-from-the-provider-docs
MODEL_REVIEW=model-name-from-the-provider-docs
MODEL_CHAT=model-name-from-the-provider-docs
```

Restart the server. `GET /api/health` shows the provider and model names in use.
Keys are read from the environment only; they are never logged and never
returned by the API.

### Optional Agent Ecosystem service

All private structured-notes AI operations can be delegated to the separate Agent Ecosystem service.
Keep `AGENT_ECOSYSTEM_ENABLED=false` until both services have been configured.
For local development, set these values in `.env`:

```env
AGENT_ECOSYSTEM_ENABLED=true
AGENT_ECOSYSTEM_URL=http://127.0.0.1:8010
AGENT_ECOSYSTEM_SERVICE_TOKEN=<a distinct random secret of at least 32 characters>
AGENT_ECOSYSTEM_TIMEOUT_SECONDS=300
```

Start the Agent Ecosystem service separately and configure its private environment
with `NOTES_MAKER_API_BASE_URL=http://127.0.0.1:8000`, the same service token,
its model registry path, checkpoint database path, and provider credentials.
Do not reuse the Supabase key or a user access token as the service token.

When enabled, the private structured-notes flow delegates all four AI
operations to Agent Ecosystem: syllabus parsing, topic-note and quiz generation,
remedial-content generation, and private Dost chat. The backend still owns
authentication, note/topic ownership, domain validation, quiz answer-key
separation, version checks, chat history, and every database write. Agent
Ecosystem receives only the authenticated request context needed for the task;
it never connects to the application database.

When the feature flag is disabled, these private AI operations use the backend's
configured provider as the compatibility path. The opt-in legacy demo APIs also
continue to use the backend provider. Keep backend provider credentials
configured for those cases; Agent Ecosystem provider credentials belong only
in its own private service environment. A configured-but-unavailable ecosystem
service fails the request safely; it does not silently switch providers or
bypass the ecosystem.


## Seed and generate scripts

Run these from the `backend` folder.

| Command | What it does |
| --- | --- |
| `python -m app.seed.load_seed` | Loads the four topics and their seed content (status `fallback`). Content that was already approved by the AI is left alone. |
| `python -m app.seed.load_seed --force` | Same, but also replaces approved content with the seed. |
| `python -m app.generate_all` | Runs the content graph for all four topics. A topic is replaced only when every check passes; otherwise its seed content stays. |
| `python -m app.generate_all --only binary-search` | Generates one topic only. Use it as a quick, cheap test of the AI. Repeat `--only` for more topics. |
| `python -m app.generate_all --write-seed` | The same, and also writes the approved notes and questions into `app/seed/seed_content.json`. |
| `python -m app.seed.build_seed` | Rebuilds the narration in `seed_content.json` from a fresh tracer run. |

The seed narration is produced by `narration_from_fact` from each step's fact,
so it can never disagree with the tracer.

## API

Base URL: `http://localhost:8000/api`. The authenticated, owner-scoped `/notes`
APIs are the default application surface. The legacy global syllabus, topic,
quiz, chat and performance endpoints in the table below are disabled by default
because they use a shared demo student. Enable them only for backward-compatible
local testing with `ENABLE_LEGACY_DEMO_API=true`. Keep
`AUTO_LOAD_SEED=false` unless you explicitly want the old sample content.
Interactive docs are at http://localhost:8000/docs.

Errors look like `{"detail": "...", "code": "..."}`.

| Method and path | Purpose | Success |
| --- | --- | --- |
| `GET /health` | Status, provider, model names, limits left | 200 |
| `POST /health/ai-check` | Call every AI role once and report what happened | 200 |
| `POST /syllabus` | Turn a pasted syllabus into topics | 200 |
| `GET /topics` | The active topics with progress and content status; `?include_inactive=true` returns every topic | 200 |
| `GET /topics/{slug}` | One topic | 200 |
| `POST /topics/{slug}/generate` | Start generating content for a topic | 202, or 200 with the existing content |
| `GET /topics/{slug}/lesson` | Notes, animated lesson and quiz | 200 |
| `GET /topics/{slug}/remedial` | Remedial notes for a weak topic | 200 |
| `GET /jobs/{id}` | Job status | 200 |
| `GET /jobs/{id}/events` | Job progress as server-sent events | 200 |
| `POST /tests` | Start a test over one or more topics | 201 |
| `POST /tests/{id}/answers` | Submit answers, get the score | 200 |
| `GET /performance` | Score, weak and mastered topics | 200 |
| `POST /chat` | Stream a reply from Dost (server-sent events) | 200 |
| `GET /chat/history` | The last 20 chat messages | 200 |
| `POST /content/{id}/report` | Report a mistake in a piece of content | 201 |
| `POST /content/{id}/revert` | Restore the previous version of a piece of content | 200 |

### Health

```bash
curl http://localhost:8000/api/health
```

```json
{
  "status": "ok",
  "provider": "gemini",
  "models": {"notes": "", "quiz": "", "review": "", "chat": ""},
  "api_key_configured": false,
  "seed_fallback": true,
  "limits": {"daily_generate": 30, "chat_hourly": 60, "generation_left": 30, "chat_left": 60}
}
```

`POST /health/ai-check` calls each role (notes, quiz, review, chat) once with a
tiny prompt, in that order, and reports what happened:

```bash
curl -X POST http://localhost:8000/api/health/ai-check
```

```json
{
  "provider": "gemini",
  "results": [
    {"role": "notes", "model": "<MODEL_NOTES>", "ok": false, "seconds": 0.01, "reason": "not_configured"},
    {"role": "quiz", "model": "<MODEL_QUIZ>", "ok": false, "seconds": 0.01, "reason": "not_configured"},
    {"role": "review", "model": "<MODEL_REVIEW>", "ok": false, "seconds": 0.01, "reason": "not_configured"},
    {"role": "chat", "model": "<MODEL_CHAT>", "ok": false, "seconds": 0.01, "reason": "not_configured"}
  ],
  "generation_left": 26
}
```

Every role counts as one generation call against `DAILY_GENERATE_LIMIT`, because
it is a real call to the provider. When the limit is reached the check stops
with 429. The response never holds a key.

### Syllabus

```bash
curl -X POST http://localhost:8000/api/syllabus \
  -H 'Content-type: application/json' \
  -d '{"text": "Unit 1: Searching\n- Linear search\n- Binary search\nUnit 2: Sorting\n- Bubble sort", "deadline": "2026-12-31"}'
```

`text` is required (at most 20,000 characters). `deadline` and `hours_per_week`
are optional. Without either, every topic has `planned_date: null`. The response
lists the topics in study order and groups them into units. A topic that matches
one of the four known topics gets its animation; any other topic is kept without
one.

`source` is `ai` or `fallback`. With `fallback` the topics were read from the
text by name, and `reason` is the short code for why the AI could not read it.
Known topics are recognised by name; any other short line is kept as a topic
without an animation.

A new syllabus never deletes anything. Its topics become the active ones, and
every other topic is kept, inactive, with its content and progress.

### Topics and lesson

```bash
curl http://localhost:8000/api/topics
curl http://localhost:8000/api/topics/binary-search
curl http://localhost:8000/api/topics/binary-search/lesson
```

The lesson response holds:

- `notes`: title, sections, key points
- `lesson`: `code` (the source lines), `steps` (each with `line`, `vars`, `view`,
  `fact`, `narration`)
- `questions`: five questions with `options`, `correct_index` and `explanation`
- `status` and `generated_by`: `approved` or `fallback`, and the model or `seed`
- `content_ids`: ids for the report and revert endpoints

Every topic has `active`. `GET /topics` returns the active topics, that is the
newest syllabus. `GET /topics?include_inactive=true` returns every topic ever
seen. `GET /topics/{slug}`, the lesson, generate and test endpoints work for
inactive topics too.

`view` tells the frontend what to draw. For arrays: `values`, `marks` (named
indexes), `dim` (faded indexes), `found`, `swapped`, `compared`, `sorted_from`.
For trees: `nodes` (`id`, `value`, `left`, `right`), `current`, `visited`,
`inserting`, `output`.

### Notes as JSON

```bash
curl http://localhost:8000/api/topics/binary-search/note
curl http://localhost:8000/api/topics/binary-search/question-bank
curl http://localhost:8000/api/topics/binary-search/remedial/note
```

These return a note in the version 2 note JSON format (title, fonts, one shared
stylesheet, topic list and a tree of nodes). Plain code builds it from the
notes, animation and questions already stored, so the AI never writes HTML, CSS
or SVG. The animation is an `animation` node with a `fallback`. See
`docs/NOTE_JSON.md` for the format and the safety rules.

### Generate and jobs

```bash
curl -X POST http://localhost:8000/api/topics/bubble-sort/generate \
  -H 'Content-type: application/json' -d '{"force": true}'
```

```json
{"topic_slug": "bubble-sort", "job_id": 3, "status": "queued", "message": "Generation started. Follow it with GET /api/jobs/{job_id}/events.", "content": null}
```

Without `force`, a topic whose content is already approved is returned as it is
(200, `content` filled) and no AI call is made. A second generation for the same
topic while one is running returns 409.

```bash
curl http://localhost:8000/api/jobs/3
curl -N http://localhost:8000/api/jobs/3/events
```

```
event: progress
data: {"job_id": 3, "status": "running", "stage": "Writing notes", "percent": 30, "message": null}

event: done
data: {"job_id": 3, "status": "done", "stage": "done", "percent": 100, "message": "Some checks failed, so the seed fallback was saved.", "result": {"message": "rate_limited", "detail": "Some checks failed, so the seed fallback was saved."}}
```

Events already produced are replayed, so a client that connects late still sees
the whole run. A failed job ends with `event: failed` and a plain message.

The last event of a job carries `result.message`, a short reason code
(`rate_limited`, `provider_busy`, `bad_key`, `model_not_found`, `timeout`,
`invalid_output`, `not_configured` and a few more), and `result.detail`, the
plain sentence. `result.message` is `null` when the AI wrote the content.
`GET /jobs/{id}` returns the same `result`.

### Tests, performance and remedial notes

```bash
curl -X POST http://localhost:8000/api/tests \
  -H 'Content-type: application/json' -d '{"topic_slugs": ["binary-search"]}'
```

The questions come back without the correct answers. Submit answers by question
id:

```bash
curl -X POST http://localhost:8000/api/tests/1/answers \
  -H 'Content-type: application/json' \
  -d '{"answers": [{"question_id": 6, "chosen_index": 0}, {"question_id": 7, "chosen_index": 1}]}'
```

The response gives the score, the right answer and explanation for every
question, the updated topic scores, `weak_topics`, and for each weak topic the
remedial job (`remedial` and `remedial_job_ids`). Remedial notes are written in
the background; read them when the job is done:

```bash
curl http://localhost:8000/api/performance
curl http://localhost:8000/api/topics/binary-search/remedial
```

### Chat

```bash
curl -N -X POST http://localhost:8000/api/chat \
  -H 'Content-type: application/json' \
  -d '{"message": "Yeh step samajh nahi aaya", "topic_slug": "binary-search", "step": 4}'
```

```
event: chat.token
data: {"token": "Chalo, "}

event: chat.done
data: {"message_id": 12, "reply": "Chalo, ...", "offline": false, "offline_reason": null}
```

`step` is the zero-based index of the step on screen. Dost is told the topic,
that step's fact, narration and variables, the weak topics and the last ten
messages. A message is at most 1,000 characters. If the AI is unavailable and
`USE_SEED_FALLBACK` is on, a plain reply built from the current step is streamed,
`offline` is `true` and `offline_reason` is the short reason code. With the
fallback off, a single `chat.error` event is sent instead, with `message` and
`reason`.

```bash
curl http://localhost:8000/api/chat/history
```

### Report and revert

```bash
curl -X POST http://localhost:8000/api/content/4/report \
  -H 'Content-type: application/json' -d '{"comment": "The summary is confusing."}'
curl -X POST http://localhost:8000/api/content/4/revert
```

A report is stored for review. Revert restores the previous version of that
content as a new version and returns 400 when there is no earlier version.

### Status codes

| Code | When |
| --- | --- |
| 400 | Invalid input: missing or oversized fields, an answer that does not belong to the test, a test that was already submitted |
| 404 | Unknown topic, content, job, lesson or remedial notes |
| 409 | Generation is already running for this topic |
| 429 | Daily generation limit (including `POST /health/ai-check`, one use per role) or hourly chat limit reached |
| 502 | `POST /syllabus`: the AI provider failed and `USE_SEED_FALLBACK` is off |
| 503 | `POST /syllabus`: no key, no model name or no quota, and `USE_SEED_FALLBACK` is off |

With the fallback on, a failed AI call never becomes an HTTP error: a
generation job ends with the seed content or a plain failure message, and chat
sends an offline reply or a `chat.error` event.

## How content is produced

**Tracers** (`app/tracers/`). Each module exposes `CODE` (the source lines the
student sees) and `trace(**inputs)` (the recorded steps). A step is
`{line, vars, view, fact}`: the line that is executing, the variables, what to
draw, and one plain fact about the step. Line numbers come from a real run of
the function, so they always match the code.

| Topic | `tracer_key` | Sample input | Steps |
| --- | --- | --- | --- |
| Linear search | `linear-search` | 8 unsorted numbers, target 9 | 5 |
| Binary search | `binary-search` | 10 sorted numbers, target 23 | 16 |
| Bubble sort | `bubble-sort` | `[5, 1, 4, 2, 8, 3]` | 31 |
| BST insert and in-order traversal | `bst-insert-traversal` | `[50, 30, 70, 20, 40, 60, 80]` | 30 |

**Content graph** (`app/graphs/content_graph.py`)

1. `load_tracer` runs the real algorithm and records the steps.
2. In parallel the AI writes the notes, one narration sentence per step, and
   five questions. It is never asked for steps, line numbers, variables or code.
3. `validate_schema` validates every answer with Pydantic again.
4. `check_answers` asks a second AI call to answer the quiz without the key. A
   question whose two answers disagree is removed.
5. `check_narration` checks the length and that every number in a narration
   appears in that step's variables, view or fact.
6. `review` is an AI review of the notes and narration.
7. `route`: everything passed, so save as `approved`; a part failed and retries
   are left, so redo only that part (up to `MAX_RETRIES`); otherwise save the
   seed content with status `fallback`.

If fewer than four questions survive the answer check, new questions are
requested once; if that also fails, the topic falls back.

**Remedial graph** (`app/graphs/remedial_graph.py`): from up to three wrong
answers and the misunderstanding behind each, the AI writes notes with the
misconception, a counter-example, the correct idea and two check questions. The
notes are validated and reviewed, then saved as kind `remedial`.

**Syllabus graph** (`app/graphs/syllabus_graph.py`): the text is cleaned, the AI
extracts units and topics, and plain code maps them to the known slugs, removes
duplicates, orders them by prerequisites and adds dates when a deadline or
weekly hours were given. If the AI is unavailable, the topics are read from the
text by name and unknown topics are kept. Saving marks the topics of this
syllabus active and all others inactive; nothing is deleted.

**Reliability of every AI call** (`app/llm/retry.py`): a concurrency limit, a
timeout, exponential backoff on rate limits and transient provider errors, and
one retry with the validator's message when the answer does not validate. Each
call logs one JSON line with role, model, tokens, seconds and `ok`, and writes a
`usage_log` row. User text and keys are never logged.

When `MODEL_FALLBACK` names a model and the first one stays rate limited or busy
after the normal retries, that model is tried once more for the same role, and
the switch is logged.

**Why the AI failed** (`app/llm/reasons.py`). Wherever a failed AI call is
replaced by something else (chat, content generation, syllabus parsing), one
warning line is logged with the error class and a safe message of at most 200
characters. The API returns only the short reason code. Raw provider text and
keys are never logged and never returned.

## Learning rules

A topic's score uses its last ten answers. The newest answer has weight 1 and
each older one is multiplied by 0.8:

    score = sum(weight x correct) / sum(weight)

- **Weak**: at least 3 answers and score below `WEAK_THRESHOLD` (0.6).
- **Mastered**: at least 5 answers and score at or above `MASTERED_THRESHOLD` (0.85).

Scores are updated after every submitted test.

## Settings

All settings live in `.env`; see `.env.example` for the full list.

| Variable | Default | Meaning |
| --- | --- | --- |
| `MODEL_PROVIDER` | `gemini` | `gemini` or `anthropic` |
| `GOOGLE_API_KEY`, `ANTHROPIC_API_KEY` | empty | Key for the chosen provider |
| `MODEL_NOTES`, `MODEL_QUIZ`, `MODEL_REVIEW`, `MODEL_CHAT` | empty | Model name per role |
| `MODEL_FALLBACK` | empty | Second model, tried once when the first stays rate limited or busy |
| `MAX_RETRIES` | `2` | Retries per failed step |
| `LLM_CONCURRENCY` | `2` | Parallel AI calls |
| `LLM_TIMEOUT_SECONDS` | `60` | Timeout per call |
| `WEAK_THRESHOLD`, `MASTERED_THRESHOLD` | `0.6`, `0.85` | Learning rules |
| `DAILY_GENERATE_LIMIT` | `30` | Generation calls per day |
| `CHAT_HOURLY_LIMIT` | `60` | Chat messages per hour |
| `USE_SEED_FALLBACK` | `true` | Use the seed content when generation fails |
| `DATABASE_URL` | `sqlite:///./notes_maker.db` | Database |
| `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Allowed browser origins |
| `AUTO_LOAD_SEED` | `false` | Explicitly opt into loading legacy demo seed data at startup |

## Project layout

```
backend/
  app/
    main.py            FastAPI app, CORS, error handling
    config.py          settings from the environment
    db.py              SQLite/PostgreSQL engine and sessions
    models.py          tables
    errors.py          application errors and their status codes
    sse.py             server-sent event helper
    generate_all.py    python -m app.generate_all
    schemas/           Pydantic models for AI output and API requests
    tracers/           base, binary_search, linear_search, bubble_sort, bst, registry
    llm/               factory, prompts, retry, reasons, usage
    graphs/            syllabus_graph, content_graph, remedial_graph
    services/          content, learning, chat, limits, jobs
    routes/            health, syllabus, topics, tests, chat, jobs
    seed/              seed_content.json, load_seed.py, build_seed.py
  tests/
  .env.example
  requirements.txt
  pytest.ini
  README.md
```

## Tests

```bash
cd backend
.venv/bin/pytest
```

The suite runs offline. It switches off the `.env` file, uses a temporary SQLite
file, and replaces the chat model with a fake, so no test calls a real AI.

## Assumptions

- **Legacy demo data is still single-student.** The syllabus, topic, quiz,
  chat, test and performance features still use the shared `demo` identity.
  Supabase Auth and the new `/api/notes` endpoints are separate additions;
  existing demo routes must be migrated before multi-user production use.
  Rate limits are kept in memory and reset when the server restarts.
- **Four animated topics.** Only linear search, binary search, bubble sort and
  BST insert with in-order traversal have tracers. Other topics from a syllabus
  are stored and get notes and a quiz, but no animation. Each tracer runs its
  fixed sample input; tracers reject anything else and never run user or AI code.
  The binary search tracer handles a target that is present and one that is
  missing; the lesson shows the present case.
- **A new syllabus never deletes.** Its topics become the active ones. A topic
  that is not in it is marked inactive and keeps its content, its progress and
  its lesson; `GET /topics` hides it unless `include_inactive=true` is given.
  An existing database file is updated in place at startup, so nobody has to
  delete it.
- **The fallback syllabus parser keeps unknown topics.** Without the AI, a line
  that names a known topic gets that topic; any other short line (at most 8
  words, no colon) is kept as a topic without an animation. Unit headings and
  course-code lines are not topics. If the text holds no topic at all, the four
  known topics are returned.
- **Why the AI failed is a code, not provider text.** The reason codes are
  `rate_limited`, `provider_busy`, `bad_key`, `model_not_found`, `timeout`,
  `invalid_output`, `not_configured`, `quota_exceeded`, `no_seed_content`,
  `provider_error` and `unknown`. A rate limit that never clears is reported as
  `rate_limited`. The log line holds the error class and a safe message of at
  most 200 characters.
- **`POST /health/ai-check` counts against the daily limit.** Each role is a
  real provider call, so the check uses four generation calls. When fewer are
  left it stops with 429.
- **Time plan.** Two hours per topic. With no deadline and no hours there are no
  dates. With a deadline too close for an even plan, one topic is planned per
  day and the response says so.
- **Seed content has status `fallback`.** `POST /topics/{slug}/generate` without
  `force` only returns content when every kind is `approved`; otherwise it
  starts a job. A forced regeneration that fails keeps the approved content.
- **Narration numbers.** A narration that mentions a number the step does not
  show is retried once. If the retry has the same problem, the topic falls back,
  because the seed narration always matches.
- **Answer check.** A topic can end up with four questions when one is removed
  for disagreeing with the blind answer key.
- **Remedial notes have no seed fallback.** They are written only for a weak
  topic. If the AI is unavailable the job fails with a clear message and the
  topic stays weak.
- **Chat offline reply.** With `USE_SEED_FALLBACK` on, Dost answers from the
  current step instead of failing.
- **Chat history.** The last ten messages go to the model; the API returns the
  last twenty.
- **Reports and revert.** A report is stored for review and does not hide the
  content. Revert restores the previous version as a new version.
- **Jobs.** Jobs run as in-process tasks and their events are kept in memory
  (200 per job). After a restart, the events of an old job are gone and the
  events endpoint reports an interrupted job as `failed`.
- **Syllabus parsing uses the `notes` model role**, so `MODEL_NOTES` must be set
  for the AI path.
- **Extra tables.** `syllabi`, `topics.planned_date`, `content_versions.status`
  and `model_used`, `usage_log` and `mistake_reports` were added to store the
  study plan, the version history, the AI usage and the reports.
- **Request size.** Bodies are capped at 256 KB; the syllabus text at 20,000
  characters and a chat message at 1,000 characters.


## Supabase configuration and authentication

The backend can connect to Supabase Auth and Supabase PostgreSQL. Copy
`.env.example` to `.env`, then configure:

```env
SUPABASE_URL=https://YOUR_PROJECT_REF.supabase.co
SUPABASE_ANON_KEY=YOUR_SUPABASE_PUBLISHABLE_OR_ANON_KEY
DATABASE_URL=YOUR_SUPABASE_POSTGRES_SESSION_POOLER_URI
```

Find the project URL and publishable/anon key in **Supabase Dashboard →
Project Settings → API Keys**. Find the PostgreSQL URI in **Connect →
Connection String → Session Pooler**. Replace only the password placeholder
with the database password. The application normalizes PostgreSQL URLs to
the psycopg 3 driver and requires SSL.

A Supabase service-role key is deliberately not used by the auth endpoints.
Never put a service-role/secret key in frontend configuration or commit
credentials to Git. Keep the real values only in the ignored local
`backend/.env` file.

### Authentication API

All endpoints are under `/api/auth`:

| Method | Path | Purpose |
|---|---|---|
| POST | `/register` | Create a Supabase Auth account |
| POST | `/login` | Sign in with email and password |
| POST | `/refresh` | Exchange a refresh token for a new session |
| POST | `/logout` | Revoke the current session (Bearer token required) |
| GET | `/me` | Validate the Bearer token and return the current user |

For protected auth endpoints, send `Authorization: Bearer <access_token>`.
Supabase Auth owns password hashing, access-token issuance and refresh-token
rotation. The API validates access tokens against Supabase Auth's `/user`
endpoint; it does not create a separate application password store.

**Security status:** These routes establish the Supabase Auth integration.
Before using personal student data in production, remaining backend work must
bind every student-owned record and query to the authenticated Supabase user
and add matching database access policies. Do not treat the existing demo
student records as multi-user isolated yet.


### Private JSON notes API

The first user-owned persistence API is available at `/api/notes`:

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/notes` | Save a JSON note for the signed-in user |
| GET | `/api/notes` | List only the signed-in user's notes |
| GET | `/api/notes/{note_id}` | Read one of the signed-in user's notes |
| DELETE | `/api/notes/{note_id}` | Delete one of the signed-in user's notes |

All four endpoints require `Authorization: Bearer <access_token>`. Each record
is assigned the authenticated Supabase user ID by the backend; clients cannot
choose an owner ID. Queries also filter by owner ID.

Before starting this backend version against Supabase PostgreSQL, run these
migration files in order in **Supabase Dashboard → SQL Editor**:

1. `backend/migrations/001_user_notes_rls.sql`
2. `backend/migrations/002_structured_user_notes.sql`
3. `backend/migrations/003_note_relationship_integrity.sql`
4. `backend/migrations/004_note_history_and_constraints.sql`
5. `backend/migrations/005_note_generation_jobs.sql`
6. `backend/migrations/006_note_quiz_attempts.sql`
7. `backend/migrations/007_note_topic_performance_and_remedial.sql`
8. `backend/migrations/008_note_scoped_dost_chat.sql`
9. `backend/migrations/009_private_note_quiz_answer_keys.sql`
10. `backend/migrations/010_note_practice_tests.sql`
11. `backend/migrations/011_note_remedial_quiz_attempts.sql`
12. `backend/migrations/012_force_private_note_rls.sql`
13. `backend/migrations/013_dost_mcp_edit_proposals.sql`

These migrations create and secure the private-note tables, associate each
content revision with the syllabus version under which it was created, harden
hierarchy constraints, owner-scoped generation jobs and progress events, server-graded quiz attempts, revision-specific performance, remedial content, private note chat, multi-topic practice tests and private answer-key storage.
PostgreSQL startup does not create those tables automatically; it checks that
migration level 13 has been recorded and fails closed if the required schema is missing. For
PostgreSQL requests, the backend switches to the `authenticated` role and sets
the verified user's JWT subject for the transaction so `auth.uid()` works in RLS.

The existing demo topic, quiz, chat and syllabus routes have not all been
migrated to per-user ownership yet. The private `/api/notes` API is isolated;
do not treat the rest of the demo data model as fully multi-user secure yet.


### Postman testing

Import `postman/NOTES-MAKER-Supabase-Auth.postman_collection.json` into
Postman. Set the collection variables `email` and `password`, start the API,
then run Register (or Login if email confirmation is enabled), Current user,
Create note, List my notes, Get note by ID and Delete note. The collection
stores the access and refresh tokens from successful authentication responses.


## Windows PowerShell setup (Supabase branch)

Run these commands from the repository root after checking out
`feature/supabase-auth`:

```powershell
cd backend
py -3.11 -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Make sure your private `backend/.env` contains the Supabase values shown in
`.env.example`. Do not paste the file or its secrets into chat or commit it.

Start the API:

```powershell
uvicorn app.main:app --reload
```

For Supabase PostgreSQL, run migrations 001 through 013 in order in the SQL
Editor before starting this backend version. PostgreSQL startup creates only
legacy demo tables; private-note tables are migration-managed and startup
refuses to run if the migration marker is missing. Keep the API running while
using the Postman collection.

To run the offline automated test suite from the `backend` folder:

```powershell
pytest
```

The automated tests use temporary SQLite and mocked Supabase calls; they do
not prove that the real Supabase project, PostgreSQL RLS policies or Postman
requests work. Those still need a live integration test.


## Structured private subject notes

The private note API stores one independent note per authenticated Supabase user. A note can contain multiple syllabus versions, ordered units, nested topics/subtopics, versioned topic content, and per-user reading progress.

### Create a subject note

```http
POST /api/notes
Authorization: Bearer <access_token>
Content-Type: application/json
```

```json
{
  "title": "Computer Graphics",
  "subject": "Computer Graphics",
  "language": "en",
  "description": "Semester study notes",
  "instructions": {
    "explanation_level": "beginner",
    "include_examples": true,
    "include_diagrams": true
  }
}
```

### Add or replace a syllabus version

```http
POST /api/notes/{note_id}/syllabus
Authorization: Bearer <access_token>
Content-Type: application/json
```

```json
{
  "text": "Unit 1: Introduction\n- Raster graphics\n- Resolution\nUnit 2: Transformations\n- Translation",
  "source_type": "pasted_text"
}
```

The backend parses the syllabus into a hierarchy. Topics are created with `pending` generation status and no content. Repeated syllabus submissions create new versions; unchanged topics keep their stable topic IDs and existing content. Previous syllabus source text and tree placements remain available.

### Read the structure and history

- `GET /api/notes/{note_id}/structure` — latest successfully parsed syllabus and its nested hierarchy.
- `GET /api/notes/{note_id}/structure?version=1` — a previous syllabus tree.
- `GET /api/notes/{note_id}/syllabus-versions` — version summaries.
- `GET /api/notes/{note_id}/syllabus-versions/{version}` — original source text and saved instruction snapshot.
- `GET /api/notes/{note_id}/topics/{topic_id}` — one topic and its current content.
- `GET /api/notes/{note_id}/topics/{topic_id}/lesson` — build a guided, subject-neutral lesson from the current approved content revision. Sections become ordered learning steps; questions are returned without answer keys. Exact registered algorithm topics also receive a deterministic trace from the built-in, allowlisted Python tracer; other subjects receive no invented animation. Add `?content_version=1` to open a historical lesson revision.
- `GET /api/notes/{note_id}/topics/{topic_id}/versions` — content revision history.

### Save a topic revision

```http
PUT /api/notes/{note_id}/topics/{topic_id}/content
Authorization: Bearer <access_token>
Content-Type: application/json
```

```json
{
  "expected_version": 0,
  "change_source": "user",
  "change_summary": "Initial notes",
  "content": {
    "introduction": "Raster graphics represent images as a grid of pixels.",
    "sections": [],
    "important_questions": []
  }
}
```

`expected_version` is required. The backend uses an atomic version check and returns HTTP 409 if another update has already changed the topic. This is the safety mechanism intended for future DOST/MCP edits too. DOST-sourced edits must also include a non-empty `change_summary`, which is stored with the authenticated editor and new content revision.

### Generate notes and quiz for a topic

```http
POST /api/notes/{note_id}/topics/{topic_id}/generate
Authorization: Bearer <access_token>
Content-Type: application/json
```

Send an empty JSON object to generate the topic for the first time:

```json
{}
```

The job uses the note's subject, language, current unit/topic path and saved
instruction snapshot. It creates study notes and five multiple-choice questions,
then independently checks the quiz answers and reviews the generated material.
It does not use the legacy demo seed content or assume a computer-science subject.

The response includes a job ID. Follow its status and replayable progress events:

- `GET /api/notes/{note_id}/generation-jobs/{job_id}`
- `GET /api/notes/{note_id}/generation-jobs/{job_id}/events`

If content already exists, generation returns the existing revision instead of
replacing it. Send `{"force": true}` to create a new revision. Repeating the
request while a job is active returns that same job ID, so a lost HTTP response
does not create a second job. A failed regeneration leaves the previous content
revision intact. If the syllabus or topic changes while generation is running,
the result is rejected rather than saved against the wrong syllabus version.

Queued jobs are resumed when the backend starts. An in-flight job that has not
updated its progress for ten minutes is treated as interrupted and marked
failed, so the topic can be retried without losing earlier content.


### Take a quiz and review an attempt

- `GET /api/notes/{note_id}/topics/{topic_id}/quiz` returns question text and options only. It never returns the correct option or explanation before submission.
- `POST /api/notes/{note_id}/topics/{topic_id}/quiz/attempts` submits answers and returns the server-calculated score, correct options, explanations and any matching misconception feedback.
- `GET /api/notes/{note_id}/topics/{topic_id}/quiz/attempts` lists this owner's attempts; add `?content_version=2` to filter one revision.
- `GET /api/notes/{note_id}/topics/{topic_id}/quiz/attempts/{attempt_id}` retrieves that owner's saved attempt.

Submit zero-based question indexes and option indexes. Omitted questions count as unanswered. An optional UUID `idempotency_key` makes retries safe: repeating the same request returns the original attempt, while reusing the key with different answers returns HTTP 409. An optional `content_version` lets a student explicitly attempt a historical quiz revision; without it, the topic must belong to the current syllabus. Attempts are permanently tied to the exact content revision used for grading.

Example:

```json
{
  "answers": {"0": 2, "1": 0, "2": 3},
  "idempotency_key": "e8c4b9c1-1a27-4d51-a0b0-8dd63cda0e7a"
}
```


### Topic performance and remedial learning

- `GET /api/notes/{note_id}/performance` returns learning metrics for every topic and content revision in the note.
- `GET /api/notes/{note_id}/topics/{topic_id}/performance` returns the selected topic's revision history; add `?content_version=2` to filter one revision.
- Performance is kept separate for each content revision, so a newly generated quiz does not mix its results with an older quiz. Scores use the latest ten answers with the same recency weighting as the original learning rules. A topic is marked weak after at least three answers below the configured threshold, and mastered after at least five answers above the configured threshold.
- `POST /api/notes/{note_id}/topics/{topic_id}/remedial/{remedial_version}/submit` — server-grade the remedial quiz for the current topic content revision. Explanations and correct answers are returned only after submission. An optional idempotency key makes retries safe.
- `GET /api/notes/{note_id}/topics/{topic_id}/remedial/{remedial_version}/attempts` — list the authenticated owner's attempts for that exact remedial revision.
- `GET /api/notes/{note_id}/topics/{topic_id}/remedial/{remedial_version}/attempts/{attempt_id}` — retrieve one of the authenticated owner's submitted remedial attempts.
- Add `?content_version=1` to any of these three routes to select a historical topic-content revision. Without it, the route uses the topic's current content revision, so remedial version numbers from different source revisions cannot be confused.
- `POST /api/notes/{note_id}/topics/{topic_id}/remedial/generate?content_version=1` generates focused remedial material only when that exact revision is marked weak. The generation uses the student's actual incorrect answers and saved subject/language instructions, then independently checks the two follow-up questions and reviews the material.
- `GET /api/notes/{note_id}/topics/{topic_id}/remedial?content_version=1` retrieves the latest remedial revision for that topic content version.

Remedial notes are stored separately from the approved topic notes and quiz. Regenerating them creates another remedial revision; it never overwrites the original study material. The follow-up questions are returned without their answer keys.



### Multi-topic practice tests

- `POST /api/notes/{note_id}/practice-tests` creates one test across 1–20 selected topic IDs from the note's current syllabus. It captures the topic content revision and safe question text at test creation.
- `GET /api/notes/{note_id}/practice-tests` lists recent tests for the note. `GET /api/notes/{note_id}/practice-tests/{test_id}` retrieves one test. Before submission, it contains only question stems and option text; answer keys remain in the private schema.
- `POST /api/notes/{note_id}/practice-tests/{test_id}/submit` accepts an `answers` object keyed by zero-based question index. The server grades the entire test, returns explanations after submission, records per-topic attempts, and refreshes each topic's revision-specific learning performance.
- Test submissions are idempotent. Repeating a submission returns the already-saved result rather than grading twice. A test remains tied to the exact topic content versions used when it was created, even if the syllabus changes later.
- Test sessions, answers and results are owner-scoped. The session's pre-submission question snapshot contains no answer key.

### Private Dost chat

- `POST /api/notes/{note_id}/chat` streams a Dost reply using server-supplied note context. Send `{"message":"Explain this simply","topic_id":123}` to discuss a specific topic, or omit `topic_id` for a general conversation about that note.
- `GET /api/notes/{note_id}/chat/history` returns the last 30 messages for the note-level conversation. Add `?topic_id=123` to retrieve that topic's separate conversation.
- Chat context includes the note's subject, language, learner level, saved instructions, and (when a topic is selected) its latest approved notes, latest remedial explanation, and revision-specific learning performance.
- Conversations are isolated by owner, note and selected topic. Topic conversations do not leak into another topic's history. A note chat cannot read another user's note.
- Dost is read-only. It can explain and clarify material but cannot modify notes, change syllabi, update reading progress or submit quizzes. Those actions remain explicit API operations.

Migration 008 creates the private chat-message table with same-note foreign keys and owner-only RLS policies. Migration 009 moves topic and remedial quiz answer keys into the non-exposed PostgreSQL `private` schema and removes them from public note JSON. Migration 010 adds owner-scoped multi-topic practice-test sessions. Migration 011 adds owner-scoped, revision-specific remedial quiz attempts. Migration 012 forces RLS on every private-note table, including chat, practice-test and remedial-attempt tables. Migration 013 adds durable, owner-scoped DOST edit proposals with a ten-minute expiry and forced RLS.


### DOST MCP server

DOST runs as a dedicated official Model Context Protocol Streamable HTTP
server on port `8001` (default endpoint `http://127.0.0.1:8001/mcp`). Start the
normal API in one terminal, then start the MCP server from the `backend` folder
in a second terminal:

```powershell
python -m app.mcp_server
```

MCP clients must send
the same Supabase access token used by the REST API:

```http
Authorization: Bearer <supabase_access_token>
```

The server validates that token against Supabase Auth on every tool call. It
does not accept an owner ID as a tool argument and does not expose direct SQL
or database access.

Available tools:

- `search_notes(query, limit)` — search only the authenticated user's notes.
- `get_topic_content(note_id, topic_id)` — read one topic from that user's current syllabus. Quiz answer keys are never returned.
- `propose_note_update(...)` — save a short-lived proposal and return an exact preview and proposal ID. This tool never edits topic content.

The application confirms a proposal through the authenticated REST endpoint
`POST /api/notes/{note_id}/edit-proposals/{proposal_id}/confirm` with
`{"confirm": true}`. This endpoint is deliberately not exposed as an MCP tool:
only the application's explicit user-confirmation action should call it. The
future frontend must show the full preview and require the user to press Confirm.

Proposals expire after ten minutes, are bound to the authenticated owner,
note, topic and expected content version, and can be confirmed only once.
The final save uses the existing atomic topic-version check and creates a
normal immutable content revision with `change_source=dost` and the supplied
audit summary. A stale proposal is rejected instead of overwriting newer work.
Migration 013 must be applied after migrations 001–012 before connecting to
Supabase PostgreSQL. SQLite development creates the proposal table on startup.

This is an MCP server transport and tool implementation. A desktop/IDE MCP
client or the future in-app DOST agent still needs to connect to this endpoint
and forward the signed-in user's access token. The frontend confirmation UI
is not yet connected; until then, proposals remain pending and no edits are saved.

### Reading progress

- `PUT /api/notes/{note_id}/topics/{topic_id}/reading-progress` — save percentage, status and last section.
- `GET /api/notes/{note_id}/reading-progress` — list this user's progress for the note.
- `GET /api/notes/{note_id}/reading-events` — recent reading activity for charts/history.

The structure response also includes a derived `progress_summary` with topic counts and average reading percentage. It is calculated from the current topic tree and the authenticated note owner's progress; it is not stored as a second source of truth.

Reading progress and reading events are stored separately from generated topic content.

### Database migration

For local SQLite development, startup creates the new hierarchy tables automatically and adds the syllabus-history column to existing local databases. For Supabase PostgreSQL, run migrations 001 through 012 in order in the
Supabase SQL Editor. Migration 003 adds composite foreign keys that ensure
units, topic placements, content revisions and reading progress cannot connect
records belonging to different notes or syllabus versions. Migration 004 links
content revisions to the syllabus version that produced them and adds unique
position constraints for root and nested topics. Migration 005 adds durable
owner-scoped generation jobs and replayable progress events with RLS. Migration 006
adds owner-scoped quiz attempts and server-graded results with RLS. Migration 007
adds per-revision performance aggregates and separately versioned remedial content.
Migration 012 forces RLS on all private-note tables. Migration 013 adds durable, owner-scoped DOST edit proposals with a ten-minute expiry and forced RLS. The backend reapplies the authenticated role and verified JWT claims at the start of every database transaction, including after commits. The backend checks migration level 13 before serving requests. Do not run these migrations against a live
database until the schema has been reviewed and backed up.

The legacy `POST /api/syllabus` and global `/api/topics` endpoints are still the old demo-learning flow; they have not yet been migrated to this private subject-note model. The frontend is not connected to the private-note generation API yet.


### Quiz answer-key storage

Quiz question text and option labels remain in the public note content, but correct options, explanations and distractor-misconception metadata are stored separately in PostgreSQL's `private.note_topic_quiz_answer_keys` table. Migration 009 moves existing topic and remedial quiz keys and sanitizes the JSON already stored in public content tables. The backend recombines the private key only while grading a submission.

**Keep the PostgreSQL `private` schema out of Supabase's exposed API schemas.** The application grants its authenticated database role the minimum table access needed for server-side grading, but the schema is deliberately not exposed through PostgREST. The SQLite development database maps this table into its local schema for tests.
