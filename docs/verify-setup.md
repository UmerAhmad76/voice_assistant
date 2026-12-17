# Local setup / troubleshooting

## Native Windows installation

Install PostgreSQL 16, Python 3.12, Node 20 and eSpeak NG with Urdu and English voices. If eSpeak NG is not in PATH, set ESPEAK_NG_PATH in both PowerShell terminals. Use the SQL steps in README to create the role/database.
Create the database in pgAdmin's Query Tool (connected to the postgres database) or in psql:
```sql
CREATE ROLE voice_app LOGIN PASSWORD 'replace_with_your_password';
CREATE DATABASE voice_assistant OWNER voice_app;
```

Option A: the root `setup-local.ps1` script generates backend/.env on first run. Set DATABASE_URL to the
database above, re-run setup, then run `start-local.ps1`.

Option B: manual setup. In PowerShell from the project root:

```powershell
cd backend
python -m venv .venv
Set-ExecutionPolicy -Scope Process RemoteSigned
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-ml.txt -r requirements-dev.txt
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
notepad .env
```

Set DATABASE_URL to the role/database you created (URL-encode a password containing special URL characters).
Replace JWT_SECRET with the generated value. Save. Then:

```powershell
python -m alembic upgrade head
python -m app.cli prepare-speech --model-size small
python -m uvicorn app.main:app --port 8000
```

In a second PowerShell terminal, change to backend and activate the same venv:

```powershell
.\.venv\Scripts\Activate.ps1
python -m app.worker
```

In a third terminal, change to frontend and run:

```powershell
npm ci
npm run dev
```

Open http://localhost:5173. Register with a non-sensitive test email and 12+ character password. Choose Appointment support.
No admin is required to use the assistant.

## Troubleshooting

- API: http://localhost:8000/health/live and /health/ready. If readiness is down, inspect the DB connection and migration state.
- Job remains queued: keep the worker terminal open; check worker logs and confirm the API and worker use the same database/audio directory.
- WAV rejected: use PCM WAV, mono/stereo 8–48 kHz, at most 60 seconds and 12 MB. Browser recording uses mono 16 kHz PCM.
- Microphone access: use localhost or HTTPS, grant browser permission. File upload is available without a microphone.
- Real speech is the default. If /health/speech does not report real, run the prepare-speech command and inspect its output. First startup needs internet to download model weights.
- Never commit .env or recordings. If any example credential from an earlier version was actually used, rotate it.
