import os

# Must be set before app.main is imported (settings are read at import time).
os.environ["DATABASE_URL"] = "postgresql+psycopg://voice_app:x@127.0.0.1:1/none"  # unreachable on purpose
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("AUDIO_STORAGE_DIR", __import__("tempfile").mkdtemp(prefix="va-audio-"))
os.environ.setdefault("JWT_SECRET", "test-secret-test-secret-test-secret-123456")

import pytest
from sqlalchemy import text
from fastapi.testclient import TestClient

from app.core.errors import NotFoundError
from app.main import create_app


@pytest.fixture
def client() -> TestClient:
    app = create_app()

    # Probe routes exist only in tests: they exercise the error contract without production endpoints.
    @app.get("/_t/notfound")
    def _notfound():
        raise NotFoundError("Thing not found", details={"id": "abc"})

    @app.get("/_t/boom")
    def _boom():
        raise RuntimeError("secret internal detail")

    @app.get("/_t/int/{n}")
    def _int(n: int):
        return {"n": n}

    return TestClient(app, raise_server_exceptions=False)


# ------------------------------------------------------------------------------------------------
# Voice-pipeline test environment (needs TEST_DATABASE_URL, a migrated Postgres). Everything the tests create
# uses the @vt.io email domain / 'vt-' model names and is removed on teardown.
# ------------------------------------------------------------------------------------------------
import io
import random
import wave
from uuid import uuid4

from app.ml.code_switch import segment_by_script
from app.ml.providers.fake import FakeLanguageId, FakeStt, FakeTts, sha256_hex
from app.ml.types import SttOutput

PW = "correct-horse-battery"


def wav_bytes(seconds: float = 1.0, seed: int | None = None, rate: int = 16000) -> bytes:
    """A valid PCM WAV whose content (and therefore sha256) is unique per seed."""
    rnd = random.Random(seed if seed is not None else uuid4().int)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(rnd.randbytes(2 * int(rate * seconds)))
    return buf.getvalue()


def stt_out(text: str, *, stt_conf: float = 0.92, lang_conf: float = 0.95, lang: str = "ur") -> SttOutput:
    return SttOutput(transcript=text, segments=segment_by_script(text, total_ms=2000, confidence=stt_conf),
                     detected_language=lang, language_confidence=lang_conf, stt_confidence=stt_conf)


class Actor:
    def __init__(self, headers, user_id, email):
        self.headers, self.id, self.email = headers, user_id, email


class VoiceEnv:
    def __init__(self, client, engine, Session):
        self.client, self.engine, self.Session = client, engine, Session

    # --- plumbing ---
    def sql(self, query, **p):
        with self.engine.begin() as c:
            return c.execute(text(query), p)

    def user(self, role="end_user") -> Actor:
        email = f"{uuid4().hex[:10]}@vt.io"
        assert self.client.post("/api/v1/auth/register", json={"email": email, "password": PW, "display_name": "T"}).status_code == 201
        if role != "end_user":
            self.sql("UPDATE users SET role=:r WHERE email=:e", r=role, e=email)
        token = self.client.post("/api/v1/auth/login", json={"email": email, "password": PW}).json()["access_token"]
        uid = self.sql("SELECT id FROM users WHERE email=:e", e=email).scalar()
        return Actor({"Authorization": f"Bearer {token}"}, uid, email)

    def conversation(self, actor, domain="healthcare") -> str:
        r = self.client.post("/api/v1/conversations", json={"domain": domain},
                             headers={**actor.headers, "Idempotency-Key": uuid4().hex})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def upload(self, actor, cid, wav=None, key=None, hint=None, content_type="audio/wav"):
        data = {"language_hint": hint} if hint else None
        return self.client.post(f"/api/v1/conversations/{cid}/audio-turns", data=data,
                                files={"audio": ("clip.wav", wav if wav is not None else wav_bytes(), content_type)},
                                headers={**actor.headers, "Idempotency-Key": key or uuid4().hex})

    def worker(self, **overrides):
        from app.core.config import get_settings
        from app.storage.local import get_storage
        from app.worker.runner import Worker
        settings = get_settings().model_copy(update={"job_backoff_base_s": 0, **overrides})
        return Worker(self.Session, get_storage(), settings, worker_id=f"w-{uuid4().hex[:4]}")

    def drain(self, worker=None, limit=50) -> int:
        worker, n = worker or self.worker(), 0
        while n < limit and worker.run_once():
            n += 1
        return n

    def turns(self, actor, cid):
        return self.client.get(f"/api/v1/conversations/{cid}/turns", headers=actor.headers).json()["items"]

    def job(self, actor, job_id):
        return self.client.get(f"/api/v1/jobs/{job_id}", headers=actor.headers).json()

    def talk(self, actor, cid, text_or_out, **upload_kw):
        """Upload one canned utterance, run the worker, return the finished job JSON."""
        wav = wav_bytes()
        out = text_or_out if isinstance(text_or_out, SttOutput) else stt_out(text_or_out)
        FakeStt.canned[sha256_hex(wav)] = out
        r = self.upload(actor, cid, wav=wav, **upload_kw)
        assert r.status_code == 202, r.text
        self.drain()
        return self.job(actor, r.json()["id"])


@pytest.fixture
def venv(client):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from app.db.session import get_db
    from app.services import models_service

    engine = create_engine(url)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def real_db():
        with Session() as s:
            yield s

    client.app.dependency_overrides[get_db] = real_db
    for fake in (FakeStt, FakeTts, FakeLanguageId):
        fake.reset()
    with Session() as s:
        models_service.seed_demo_models(s)
    yield VoiceEnv(client, engine, Session)

    for fake in (FakeStt, FakeTts, FakeLanguageId):
        fake.reset()
    users = "(SELECT id FROM users WHERE email LIKE '%@vt.io')"
    with engine.begin() as c:
        for q in (
            f"DELETE FROM mos_ratings WHERE rater_id IN {users}",
            f"DELETE FROM eval_runs WHERE created_by IN {users}",
            f"DELETE FROM eval_datasets WHERE created_by IN {users}",
            f"DELETE FROM conversations WHERE user_id IN {users}",
            "DELETE FROM users WHERE email LIKE '%@vt.io'",
            "DELETE FROM language_model_routes WHERE model_id IN (SELECT id FROM ai_models WHERE name LIKE 'vt-%')",
            "DELETE FROM ai_models WHERE name LIKE 'vt-%'",
            """DELETE FROM audio_assets a WHERE NOT EXISTS (SELECT 1 FROM turns t WHERE t.audio_asset_id = a.id)
               AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.audio_asset_id = a.id)
               AND NOT EXISTS (SELECT 1 FROM eval_samples s WHERE s.audio_asset_id = a.id)
               AND NOT EXISTS (SELECT 1 FROM tts_outputs o WHERE o.audio_asset_id = a.id)""",
        ):
            c.execute(text(q))
    engine.dispose()
