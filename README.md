# Multilingual Voice Assistant (Urdu / English) — Sada

A local Urdu/English voice assistant with real multilingual **Whisper speech recognition**, eSpeak NG spoken replies,
a rule-based support assistant, authentication, persistent conversations, background jobs and evaluation tools.
No API key is needed for local speech. Code-switch segmentation is a script-based estimate, not token-level language ID.
The application provides appointment/customer-support guidance, not actual clinic booking, refund, or order-system integrations.

## Quick start on Windows (native installation)

Install Python 3.12, Node.js 20+, PostgreSQL 16 and eSpeak NG (English and Urdu voices).
Start PostgreSQL and create the application role/database using the SQL below.
If eSpeak NG is not on PATH, set `$env:ESPEAK_NG_PATH` to its full executable path in PowerShell.

From the extracted project root:

```powershell
Set-ExecutionPolicy -Scope Process RemoteSigned
.\setup-local.ps1
```

On the first invocation the script generates backend/.env with a random JWT secret. Edit DATABASE_URL
to match your PostgreSQL role/password/database; then run the setup script again.
It installs dependencies, migrates the database, downloads Whisper Small and verifies real speech before routing.
The first download is approximately 462 MiB and requires internet.

```powershell
.\start-local.ps1
```

Open **http://localhost:5173**, register with a password of at least 12 characters, choose a support domain,
record or upload PCM WAV, and click Listen to spoken reply. API docs: http://localhost:8000/docs.
The /health/speech endpoint should report real. To stop, close the three service terminals.
For lower-resource machines use `.\setup-local.ps1 -Model base`; accuracy may be lower.
See [verification](docs/verification.md) and [manual Windows setup](docs/verify-setup.md).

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
pip install -r requirements-ml.txt -r requirements-dev.txt
cp .env.example .env                                    # edit DATABASE_URL and JWT_SECRET
alembic upgrade head                                    # 10 migrations
python -m app.cli create-admin --email you@example.com --name "Your Name"  # optional: administrative routes
python -m app.cli prepare-speech --model-size small     # verify real speech and configure routes

uvicorn app.main:app --reload                           # terminal 1: API       http://localhost:8000/docs
python -m app.worker                                    # terminal 2: worker    (does STT/TTS/evaluation)
```
Install eSpeak NG separately for the native setup. Ensure both Urdu and English voices are available. The API only enqueues work; **nothing is transcribed unless the worker is running.**

## Frontend
Start the API and worker as above, then run:
```bash
cd frontend
npm ci
npm run dev
```
Open `http://localhost:5173`. Vite proxies `/api` and `/health` to `http://localhost:8000`. New accounts require a
password of at least 12 characters. The browser records mono 16 kHz PCM WAV and submits voice turns to the API. You can also upload an existing PCM WAV, resume an owned active conversation, and check a pending job without resubmitting audio.

## API voice-turn example
```bash
# after register/login you have $TOKEN. Create a conversation, upload a 16 kHz PCM WAV, poll the job:
curl -X POST localhost:8000/api/v1/conversations -H "Authorization: Bearer $TOKEN" \
     -H "Idempotency-Key: $(uuidgen)" -H "Content-Type: application/json" -d '{"domain":"healthcare"}'
curl -X POST localhost:8000/api/v1/conversations/$CID/audio-turns -H "Authorization: Bearer $TOKEN" \
     -H "Idempotency-Key: $(uuidgen)" -F audio=@clip.wav                    # -> 202 {"id": "<job>", "status": "queued"}
curl localhost:8000/api/v1/jobs/$JOB -H "Authorization: Bearer $TOKEN"      # -> succeeded
curl localhost:8000/api/v1/conversations/$CID/turns -H "Authorization: Bearer $TOKEN"
```
The normal setup uses real speech recognition and synthesis. For isolated automated tests only, use
`python -m app.cli seed-demo-models` on a separate disposable database; that switches to canned responses and tones.
Do not run this command on your real-speech database.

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
unclear intent. After 2 in a row the assistant recommends contacting a human instead of looping. No real call transfer is implemented.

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

## Real speech configuration and verification

Install eSpeak NG and verify that its Urdu and English voices are present using
`espeak-ng --voices`. On Windows set ESPEAK_NG_PATH to the executable's full path if it is not on PATH.
Install the ML dependencies, then run:

```powershell
cd backend
python -m pip install -r requirements-ml.txt
python -m app.cli prepare-speech --model-size small --device cpu --compute-type int8
```

The preflight checks actual model inference and synthesized audio for both languages, then seeds the real routes.
Use `check-speech` instead of `prepare-speech` to verify providers without modifying the DB. A local downloaded
CTranslate2 model directory can also be supplied via --model-size. The real seed removes fake routes and fake language ID.
Whisper estimates one language per clip. eSpeak is actual but robotic speech; pronunciation and code-switch accuracy vary.
Input must be PCM WAV. Silence is rejected; low-confidence recognition prompts clarification.
Set PROVIDER_TIMEOUT_S and JOB_LEASE_SECONDS appropriately for slower CPUs.

## Tests
```bash
pytest                                                   # unit + app tests, no database needed
TEST_DATABASE_URL=postgresql+psycopg://voice_app:pw@localhost:5432/voice_test pytest   # disposable, migrated test DB only
```
Database tests clean up test records and must use a dedicated disposable database, never a production or personal database. CI uses PostgreSQL 16 and runs browser smoke tests as well. Beyond happy paths they cover: ownership (BOLA), idempotent retries,
concurrent claims, retry/backoff, fallback chains, lease recovery and fencing, batched purges, and WER numbers
checked by hand. The deterministic browser test is `tests/browser_smoke.py`. The real speech acceptance test is `tests/real_speech_smoke.py` (install Playwright and Chromium; run the real profile API, worker and frontend).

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
| Ops | `GET /health/live` `/health/ready` `/health/speech` `/metrics` | internal |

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

## What is real and what is not

- **Verified development pipeline:** PostgreSQL migrations, owner/role checks, registration and login, refresh rotation,
  upload/storage, job queue, fallback/retry behavior, STT → reply → TTS, clarification, evaluation and MOS with fake
  providers. See [verification](docs/verification.md) for exact test counts and scope.
- **Offline speech:** built-in fake STT returns a preset appointment utterance; fake TTS returns a tone. The customer
  support domain is useful with genuine STT or test-injected transcripts; the canned appointment text may not match it.
- **Optional actual speech:** faster-whisper transcription and clip-level language ID, eSpeak NG TTS, with model registry
  routing. Model weights and eSpeak NG voices must be installed locally; quality and latency need measurement on your machine.
- **Code switching:** script-based heuristic, not a trained token-level classifier. Roman Urdu can be misclassified.
  Segment timestamps are estimated where the provider lacks alignment. WER/CER metrics do not prove model quality
  without a representative speech dataset.
- **Replies:** rule-based support intents, not an LLM. No booking, cancellation, order tracking, refund or transfer service is
  connected; the assistant cannot provide medical advice. Do not enter real health information.
- **Production gaps:** local disk and process-local rate limiting need object storage and distributed controls at scale;
  data retention, consent, encryption, monitoring, load tests and secured TLS deployment remain the operator's responsibility.
- **MOS privacy:** raters may hear assistant audio generated from conversations. Use synthetic data or informed consent.
- TTS failure produces text-only replies; the frontend only offers playback when audio exists.
