"""Housekeeping jobs: batched purges and orphan-file cleanup."""
import os
import time

import pytest

from app.storage.base import audio_key
from app.storage.local import LocalAudioStorage
from app.worker import maintenance

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL not set")
H = "a" * 64


def test_only_expired_idempotency_keys_are_purged_in_batches(venv):
    u = venv.user()
    venv.sql("INSERT INTO idempotency_keys (user_id,key,request_hash,created_at,expires_at) "
             "SELECT :u, 'expired-'||lpad(g::text,8,'0'), :h, now()-interval '2 days', now()-interval '1 day' FROM generate_series(1,2500) g", u=u.id, h=H)
    venv.sql("INSERT INTO idempotency_keys (user_id,key,request_hash,expires_at) VALUES (:u,'fresh-key-01',:h, now()+interval '1 day')", u=u.id, h=H)
    removed = maintenance.purge_expired_idempotency_keys(venv.Session)
    assert removed >= 2500                                                              # > one batch of 1000: it looped
    assert venv.sql("SELECT array_agg(key) FROM idempotency_keys WHERE user_id=:u", u=u.id).scalar() == ["fresh-key-01"]


def test_dead_refresh_tokens_are_purged_but_recent_and_live_ones_stay(venv):
    u = venv.user()
    venv.client.post("/api/v1/auth/login", json={"email": u.email, "password": "correct-horse-battery"})   # a second live token
    venv.sql("""INSERT INTO refresh_tokens (id, user_id, family_id, token_hash, issued_at, expires_at)
                VALUES (gen_random_uuid(), :u, gen_random_uuid(), :h1, now()-interval '30 days', now()-interval '20 days'),
                       (gen_random_uuid(), :u, gen_random_uuid(), :h2, now()-interval '2 days',  now()-interval '1 day')""",
             u=u.id, h1="1" * 64, h2="2" * 64)
    venv.sql("UPDATE refresh_tokens SET revoked_at = now()-interval '10 days' WHERE user_id=:u AND token_hash=:h", u=u.id, h="2" * 64)
    live_before = venv.sql("SELECT count(*) FROM refresh_tokens WHERE user_id=:u AND expires_at > now()", u=u.id).scalar()
    assert maintenance.purge_dead_refresh_tokens(venv.Session, retention_days=7) >= 2     # long-expired + long-revoked
    assert venv.sql("SELECT count(*) FROM refresh_tokens WHERE user_id=:u AND expires_at > now()", u=u.id).scalar() == live_before >= 1


def test_old_finished_jobs_are_purged_recent_ones_kept(venv):
    u = venv.user()
    cid = venv.conversation(u)
    old, recent = venv.talk(u, cid, "I want to book an appointment"), venv.talk(u, cid, "I want to book an appointment")
    venv.sql("UPDATE jobs SET finished_at = now() - interval '40 days' WHERE id=:j", j=old["id"])
    assert maintenance.purge_finished_jobs(venv.Session, retention_days=30) >= 1
    assert venv.sql("SELECT count(*) FROM jobs WHERE id=:j", j=old["id"]).scalar() == 0
    assert venv.sql("SELECT count(*) FROM jobs WHERE id=:j", j=recent["id"]).scalar() == 1


def test_orphan_audio_cleanup_removes_only_old_unreferenced_files(venv, tmp_path):
    store = LocalAudioStorage(tmp_path)
    keys = {name: audio_key(c * 64) for name, c in (("referenced", "b"), ("orphan_old", "c"), ("orphan_young", "d"))}
    for key in keys.values():
        store.put(key, b"x" * 10)
    old = time.time() - 7200
    for name in ("referenced", "orphan_old"):
        os.utime(tmp_path / keys[name], (old, old))
    venv.sql("INSERT INTO audio_assets (id,storage_uri,mime_type,sample_rate_hz,duration_ms,size_bytes,sha256) "
             "VALUES (gen_random_uuid(), :u, 'audio/wav', 16000, 10, 10, :h)", u=f"local://{keys['referenced']}", h="b" * 64)
    assert maintenance.purge_orphan_audio(venv.Session, store, grace_seconds=3600) == 1
    assert store.exists(keys["referenced"]) and store.exists(keys["orphan_young"]) and not store.exists(keys["orphan_old"])


def test_one_failing_task_does_not_stop_the_others(venv, monkeypatch, tmp_path):
    from app.core.config import get_settings

    def boom(*_a, **_k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(maintenance, "purge_finished_jobs", boom)
    result = maintenance.run_maintenance(venv.Session, LocalAudioStorage(tmp_path), get_settings())
    assert result["jobs_purged"] == -1 and result["idempotency_keys_purged"] >= 0 and result["orphan_audio_removed"] == 0
