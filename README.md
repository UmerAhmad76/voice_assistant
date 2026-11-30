# Multilingual Voice Assistant (Urdu / English) — Backend

Voice assistant backend for **code-switched speech** (Urdu and English mixed in one sentence): language-specific
STT/TTS model routing with fallbacks, clarification questions when confidence is low, Urdu-aware WER/CER and MOS
evaluation, and a healthcare / customer-support demo domain.

**Status: backend complete; frontend scaffold available.** Database, API, auth, audio upload, ML adapters, turn pipeline,
clarification flow, evaluation, MOS, background worker and cleanup jobs are built and tested (137 tests against real
PostgreSQL). The React frontend supports account access, customer-support conversations, PCM WAV recording and
transcripts. Read **"What is real and what is not"** below before relying on the demo models.

## Stack
Python 3.12 · FastAPI · SQLAlchemy 2.0 · Alembic · PostgreSQL · argon2 · PyJWT · Prometheus metrics.
No Redis / Celery: the job queue is a PostgreSQL table claimed with `FOR UPDATE SKIP LOCKED`.

## Setup (local PostgreSQL)

```sql
CREATE ROLE voice_app LOGIN PASSWORD 'your_password';
CREATE DATABASE voice_assistant OWNER voice_app;
```
```bash
cd backend
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                    # edit DATABASE_URL and JWT_SECRET
alembic upgrade head                                    # 10 migrations
python -m app.cli create-admin --email you@example.com --name "Your Name"
python -m app.cli seed-demo-models                      # offline demo: registers the built-in "fake" STT/TTS/language-id models

uvicorn app.main:app --reload                           # terminal 1: API       http://localhost:8000/docs
python -m app.worker                                    # terminal 2: worker    (does STT/TTS/evaluation)
```
The API only enqueues work; **nothing is transcribed unless the worker is running.**

## Frontend
Start the API and worker as above, then run:
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`. Vite proxies `/api` and `/health` to `http://localhost:8000`. New accounts require a
password of at least 12 characters. The browser records mono 16 kHz PCM WAV and submits voice turns to the API.

## Demo (no real STT/TTS needed)
```bash
# after register/login you have $TOKEN. Create a conversation, upload a 16 kHz PCM WAV, poll the job:
curl -X POST localhost:8000/api/v1/conversations -H "Authorization: Bearer $TOKEN" \
     -H "Idempotency-Key: $(uuidgen)" -H "Content-Type: application/json" -d '{"domain":"healthcare"}'
curl -X POST localhost:8000/api/v1/conversations/$CID/audio-turns -H "Authorization: Bearer $TOKEN" \
     -H "Idempotency-Key: $(uuidgen)" -F audio=@clip.wav                    # -> 202 {"id": "<job>", "status": "queued"}
curl localhost:8000/api/v1/jobs/$JOB -H "Authorization: Bearer $TOKEN"      # -> succeeded
curl localhost:8000/api/v1/conversations/$CID/turns -H "Authorization: Bearer $TOKEN"
```
With the fake providers every clip "says" a code-switched Urdu sentence (`مجھے ڈاکٹر سے appointment چاہیے`) and the
assistant answers in Urdu with synthesized (tone) audio. This proves the **pipeline**, not recognition quality.

## How a voice turn flows
```
POST audio-turns ──> validate WAV, store (content-addressed), enqueue job ──> 202 + job id        (API process)
                                       │
   worker claims job (SKIP LOCKED, one job per conversation at a time, FIFO)                       (worker process)
     1 LOAD     short DB transaction: job, conversation state, history, model routes
     2 THINK    no DB connection held:  language-id -> STT (primary, then fallbacks) -> code-switch segments
                -> confident?  no: ask to repeat / clarify   yes: rule-based reply -> TTS (failure => text-only reply)
     3 PERSIST  ONE transaction: user turn, STT result, language segments, clarification, assistant turn, TTS output,
                job=succeeded   (all or nothing; a crashed attempt leaves nothing behind)
   transient failure -> retry with exponential backoff (max 3) · permanent failure -> failed with a stable error code
   worker died      -> lease expires (5 min) -> job re-queued · stale worker cannot overwrite (writes are lease-fenced)
```
Clarifications are asked for: low STT confidence, low language-id confidence (when the user gave no hint), or an
unclear intent. After 2 in a row the assistant hands over instead of looping.

## Environment variables (`backend/.env.example`)
| Variable | Required | Purpose |
|---|---|---|
| `DATABASE_URL` | yes | `postgresql+psycopg://user:pw@host:5432/db` |
| `JWT_SECRET` | yes (>= 32 chars) | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `APP_ENV` | no | `local` / `test` / `production` (production: no `/docs`, HSTS, secure cookies) |
| `CORS_ORIGINS` | no | JSON list of frontend origins, e.g. `["http://localhost:5173"]` |
| `AUDIO_STORAGE_DIR` | no | where audio files live (default `./data/audio`) |
| `STT_CONFIDENCE_THRESHOLD`, `LANGUAGE_CONFIDENCE_THRESHOLD`, `INTENT_CONFIDENCE_THRESHOLD` | no | clarification thresholds (0.6 / 0.6 / 0.5) |
| `PROVIDER_TIMEOUT_S`, `JOB_MAX_ATTEMPTS`, `JOB_LEASE_SECONDS`, `WORKER_POLL_INTERVAL_S` | no | worker tuning |
| `WORKER_METRICS_PORT` | no | expose the worker's own Prometheus `/metrics` |
| `ACCESS_TOKEN_TTL_MINUTES`, `REFRESH_TOKEN_TTL_DAYS`, `SESSION_ABSOLUTE_DAYS` | no | token lifetimes |

## Tests
```bash
pytest                                                   # unit + app tests, no database needed
TEST_DATABASE_URL=postgresql+psycopg://voice_app:pw@localhost:5432/voice_assistant pytest   # full suite (needs `alembic upgrade head`)
```
Database tests clean up after themselves. Beyond happy paths they cover: ownership (BOLA), idempotent retries,
concurrent claims, retry/backoff, fallback chains, lease recovery and fencing, batched purges, and WER numbers
checked by hand. Core rules were also verified by breaking them on purpose (mutation testing) to confirm the tests fail.

## API (all under `/api/v1`, JSON; errors: `{"error": {"code","message","details","trace_id"}}`)
| Area | Endpoints | Who |
|---|---|---|
| Auth | `POST /auth/register` `/login` `/refresh` `/logout` `/logout-all` · `GET /users/me` · `PATCH /users/{id}/role` | public / user / admin |
| Languages | `GET /languages` | logged in |
| Conversations | `POST /conversations` · `GET /conversations` (cursor) · `GET /conversations/{id}` · `POST .../end` | end_user, operator, admin (owner writes; staff reads are audited) |
| Text turns | `POST /conversations/{id}/turns` · `GET .../turns` | owner |
| **Voice turns** | `POST /conversations/{id}/audio-turns` (multipart `audio`, optional `language_hint`) → **202 job** · `GET /conversations/{id}/turns/{turn}/audio` | owner (staff read) |
| Jobs | `GET /jobs/{id}` | owner |
| Model registry | `GET /models` `GET /model-routes` · `POST /models` `PUT /model-routes` | operator+ read · **admin** write |
| **Evaluation** | `POST/GET /eval/datasets` · `POST /eval/datasets/{id}/samples` (multipart) · `GET .../samples` · `POST /eval/runs` → 202 · `GET /eval/datasets/{id}/runs` · `GET /eval/runs/{id}` (corpus WER) · `GET /eval/runs/{id}/results` | operator, admin |
| **MOS** | `GET /mos/tasks` · `PUT /mos/tts-outputs/{id}/ratings/{dimension}` · `GET /mos/tts-outputs/{id}/audio` · `GET /mos/summary` | rater (rate) · operator/admin (summary) |
| Ops | `GET /health/live` `/health/ready` `/metrics` | internal |

`POST` endpoints that create things require an `Idempotency-Key` header (retrying the same request is safe).

## Evaluation: why the numbers can be trusted
* **Corpus WER = sum(substitutions + deletions + insertions) / sum(reference words)**, not an average of per-sample rates
  (an average lets one short clip distort the result). Per-sample edit counts are stored.
* Every run records its **normalization recipe** (`urdu-v1`: Unicode NFKC, harakat/tatweel removed, Arabic yeh/kaf mapped
  to the Urdu letters, Urdu punctuation `۔ ، ؟` and digits normalized). Scores are comparable only within a recipe.
* Runs are resumable and never double-count a sample (unique per run+sample).

## Layout
```
backend/
  alembic/versions/     0001-0010 migrations (CHECK/FK rules live in the database, not just in code)
  app/core/             config, logging, errors, middleware, metrics, security, rate limit, pagination, body limit
  app/db/               Base, enums, models/, session
  app/api/              routers + dependencies (HTTP only)
  app/services/         business rules: auth, conversations, audio_service, pipeline, eval_*, mos, models
  app/repositories/     ALL SQL
  app/ml/               provider interfaces, registry, fake providers, code-switch utils, rule-based replier
  app/audio/ app/storage/ app/eval/    WAV validation · audio storage interface · WER/CER
  app/worker/           job runner, maintenance jobs, entrypoint (python -m app.worker)
  tests/
```
Request flow: router -> service -> repository. No SQL in routers; no third-party calls inside a DB transaction.

## What is real and what is not  (please read)
* **Tested and working:** the full pipeline (auth, uploads, job queue, STT -> reply -> TTS, clarification, evaluation, MOS)
  with the built-in **fake** providers, which exercise the same code paths: timeouts, fallbacks, retries, degradation.
  137 backend tests pass against real PostgreSQL.
* **Real STT:** `app/ml/providers/faster_whisper.py` (local faster-whisper) has been run and tested manually on a
  real machine. Install `requirements-ml.txt`, register it (`provider: "faster_whisper"`, config `{"model_size":"small"}`).
  It is not covered by the automated tests (it needs a model download and CPU/GPU).
* **No real TTS or language-id adapter exists.** Assistant audio is a synthesized tone. Add one class + one line in
  `app/ml/registry.py`; nothing else changes.
* **Code-switch detection is a script heuristic** (Arabic script = Urdu, Latin = English). **Roman Urdu** (Urdu written in
  Latin letters) is therefore seen as English until a real language-id model is plugged in. Segment timings are estimated
  proportionally to text length unless a provider supplies alignments.
* **Replies are rule-based keyword intents** for the demo. There is no LLM. The healthcare demo never gives medical
  advice (emergency wording gets a fixed "call emergency services" reply). Plug an LLM in behind `ReplyGenerator`.
* **Storage is local disk** behind an interface; production needs an object-storage implementation (S3/GCS).
* **Audio must be PCM WAV** (the frontend records/converts to WAV). Put a proxy limit in front too (e.g. nginx `client_max_body_size`).
* **Rate limiting is in-memory per process**; use Redis when running several instances. `X-Forwarded-For` is not trusted.
* **MOS privacy:** raters hear assistant speech from real conversations (audio + text only, never user ids). For real
  healthcare data, anonymise/obtain consent or rate synthetic prompts.
* **TTS failure degrades to a text-only reply** rather than retrying (re-running STT on retry would cost far more).