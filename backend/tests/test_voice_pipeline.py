"""End-to-end voice pipeline against real Postgres: upload -> job -> worker -> turns/segments/clarifications/TTS,
plus every failure path (retry, backoff, fallback, degradation, crash recovery, fencing, ordering, concurrency)."""
import os
import threading
from uuid import uuid4

import pytest

from app.core.config import get_settings
from app.core.rate_limit import SlidingWindowLimiter
from app.ml.providers.fake import FakeLanguageId, FakeStt, FakeTts, sha256_hex
from app.ml.replies import clarification_text, handoff_text
from app.ml.types import ProviderRejected, ProviderTimeout, ProviderUnavailable
from app.repositories import jobs as jobs_repo
from app.services.job_errors import LeaseLost
from app.services.pipeline import AudioTurnPipeline
from app.storage.local import get_storage
from conftest import stt_out, wav_bytes

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL not set")


# ------------------------------------------------------------------ happy paths
def test_code_switched_urdu_turn_end_to_end(venv):
    u = venv.user()
    cid = venv.conversation(u)
    r = venv.upload(u, cid)                      # FakeStt default: Urdu + a Latin word ("appointment")
    assert r.status_code == 202 and r.json()["status"] == "queued"
    jid = r.json()["id"]
    assert venv.drain() == 1

    job = venv.job(u, jid)
    assert job["status"] == "succeeded" and job["attempts"] == 1 and job["user_turn_id"] and job["assistant_turn_id"]
    user_turn, assistant_turn = venv.turns(u, cid)
    assert (user_turn["speaker"], user_turn["language_code"], user_turn["is_code_switched"]) == ("user", "ur", True)
    segs = venv.sql("SELECT ls.language_code, ls.script FROM language_segments ls JOIN stt_results sr ON sr.id = ls.stt_result_id "
                    "WHERE sr.turn_id = :t ORDER BY ls.seg_index", t=user_turn["id"]).all()
    assert [s[0] for s in segs] == ["ur", "en", "ur"] and segs[1][1] == "latin"       # code-switching captured
    assert assistant_turn["speaker"] == "assistant" and "اپوائنٹمنٹ" in assistant_turn["text"]
    assert FakeLanguageId.calls == 1                                                  # no hint => language-id ran

    wav = venv.client.get(f"/api/v1/conversations/{cid}/turns/{assistant_turn['id']}/audio", headers=u.headers)
    assert wav.status_code == 200 and wav.headers["content-type"] == "audio/wav" and wav.content[:4] == b"RIFF"
    assert venv.client.get(f"/api/v1/conversations/{cid}/turns/{user_turn['id']}/audio", headers=u.headers).status_code == 200
    assert venv.sql("SELECT count(*) FROM tts_outputs WHERE turn_id=:t", t=assistant_turn["id"]).scalar() == 1


def test_language_hint_skips_language_id_and_is_passed_to_stt(venv):
    u = venv.user()
    cid = venv.conversation(u)
    venv.upload(u, cid, hint="en")
    venv.drain()
    assert FakeStt.calls == ["en"] and FakeLanguageId.calls == 0
    user_turn, assistant_turn = venv.turns(u, cid)
    assert user_turn["language_code"] == "en" and assistant_turn["language_code"] == "en"
    assert assistant_turn["text"].startswith("Sure, I can help")


def test_upload_retry_with_same_key_queues_one_job_and_audio_is_deduplicated(venv):
    u = venv.user()
    cid = venv.conversation(u)
    wav, key = wav_bytes(seed=1), uuid4().hex
    a, b = venv.upload(u, cid, wav=wav, key=key), venv.upload(u, cid, wav=wav, key=key)
    assert a.status_code == b.status_code == 202 and a.json() == b.json()
    assert b.headers["idempotent-replayed"] == "true"
    c = venv.upload(u, cid, wav=wav)                                         # new key, same bytes
    assert c.json()["id"] != a.json()["id"]
    assert venv.sql("SELECT count(*) FROM jobs WHERE conversation_id=:c", c=cid).scalar() == 2
    assert venv.sql("SELECT count(*) FROM audio_assets WHERE sha256=:h", h=sha256_hex(wav)).scalar() == 1
    clash = venv.upload(u, cid, wav=wav_bytes(seed=2), key=key)              # same key, different audio
    assert clash.status_code == 409 and clash.json()["error"]["code"] == "IDEMPOTENCY_KEY_CONFLICT"


# ------------------------------------------------------------------ clarification flow
def test_low_stt_confidence_asks_to_repeat_then_resolves_on_next_turn(venv):
    u = venv.user()
    cid = venv.conversation(u)
    assert venv.talk(u, cid, stt_out("مجھے ڈاکٹر سے appointment چاہیے", stt_conf=0.4))["status"] == "succeeded"
    reason, conf, thr, status, stt_id = venv.sql(
        "SELECT reason, confidence, threshold, status, stt_result_id FROM clarifications WHERE conversation_id=:c", c=cid).one()
    assert (reason, float(conf), float(thr), status) == ("low_stt_confidence", 0.4, 0.6, "pending") and stt_id
    turns = venv.turns(u, cid)
    assert turns[1]["text"] == clarification_text("low_stt_confidence", "ur")
    assert FakeTts.calls[-1][0] == turns[1]["text"]                           # the question was spoken, not just shown

    second = venv.talk(u, cid, "I want to book an appointment")               # the user's answer
    status, resolved_by = venv.sql("SELECT status, resolved_by_turn_id FROM clarifications WHERE conversation_id=:c", c=cid).one()
    assert status == "resolved" and str(resolved_by) == second["user_turn_id"]
    assert len(venv.turns(u, cid)) == 4 and venv.turns(u, cid)[3]["text"].startswith("Sure, I can help")


def test_low_language_confidence_clarifies_unless_user_gave_a_language_hint(venv):
    u = venv.user()
    cid = venv.conversation(u)
    venv.talk(u, cid, stt_out("hello there appointment", lang="en", lang_conf=0.3))
    reason, conf, thr = venv.sql("SELECT reason, confidence, threshold FROM clarifications WHERE conversation_id=:c", c=cid).one()
    assert (reason, float(conf), float(thr)) == ("low_language_confidence", 0.3, 0.6)

    cid2 = venv.conversation(u)
    venv.talk(u, cid2, stt_out("hello there appointment", lang="en", lang_conf=0.3), hint="en")
    assert venv.sql("SELECT count(*) FROM clarifications WHERE conversation_id=:c", c=cid2).scalar() == 0   # hint wins


def test_unclear_intent_asks_a_clarifying_question(venv):
    u = venv.user()
    cid = venv.conversation(u)
    venv.talk(u, cid, "hmm okay")
    reason, conf, thr, stt_id = venv.sql(
        "SELECT reason, confidence, threshold, stt_result_id FROM clarifications WHERE conversation_id=:c", c=cid).one()
    assert (reason, float(conf), float(thr)) == ("ambiguous_intent", 0.2, 0.5) and stt_id
    assert venv.turns(u, cid)[1]["text"] == clarification_text("ambiguous_intent", "en")


def test_clarifications_are_capped_then_hand_off_instead_of_looping(venv):
    u = venv.user()
    cid = venv.conversation(u)
    for _ in range(3):
        assert venv.talk(u, cid, "hmm okay")["status"] == "succeeded"
    assert venv.sql("SELECT count(*) FROM clarifications WHERE conversation_id=:c", c=cid).scalar() == 2
    assert venv.turns(u, cid)[5]["text"] == handoff_text("en")


# ------------------------------------------------------------------ provider failure handling
def test_fallback_model_is_used_when_primary_is_down(venv):
    admin, u = venv.user("admin"), venv.user()
    m = venv.client.post("/api/v1/models", json={"kind": "stt", "name": "vt-stt-backup", "version": "1", "provider": "fake"},
                         headers=admin.headers).json()["id"]
    assert venv.client.put("/api/v1/model-routes", json={"language_code": "ur", "kind": "stt", "priority": 1, "model_id": m},
                           headers=admin.headers).status_code == 200
    FakeStt.fail_next = [ProviderUnavailable("primary down")]
    cid = venv.conversation(u)
    assert venv.talk(u, cid, "مجھے appointment چاہیے")["status"] == "succeeded"
    assert len(FakeStt.calls) == 2
    used = venv.sql("SELECT sr.model_id FROM stt_results sr JOIN turns t ON t.id = sr.turn_id WHERE t.conversation_id=:c", c=cid).scalar()
    assert str(used) == m                                                     # the FALLBACK model produced the transcript


def test_transient_failure_is_retried_without_duplicating_turns(venv):
    u = venv.user()
    cid = venv.conversation(u)
    FakeStt.fail_next = [ProviderTimeout("slow")]
    jid = venv.upload(u, cid).json()["id"]
    w = venv.worker()
    assert w.run_once() is True
    job = venv.job(u, jid)
    assert (job["status"], job["attempts"], job["error_code"]) == ("queued", 1, "PROVIDER_TIMEOUT")
    assert venv.turns(u, cid) == []
    assert w.run_once() is True
    job = venv.job(u, jid)
    assert job["status"] == "succeeded" and job["attempts"] == 2 and len(venv.turns(u, cid)) == 2


def test_retry_waits_for_exponential_backoff(venv):
    u = venv.user()
    cid = venv.conversation(u)
    FakeStt.fail_next = [ProviderTimeout("slow")]
    venv.upload(u, cid)
    w = venv.worker(job_backoff_base_s=60)
    assert w.run_once() is True
    assert w.run_once() is False                                              # re-queued 60s into the future: not due


def test_job_fails_after_max_attempts_and_leaves_no_partial_data(venv):
    u = venv.user()
    cid = venv.conversation(u)
    FakeStt.fail_next = [ProviderUnavailable("down")] * 3
    jid = venv.upload(u, cid).json()["id"]
    w = venv.worker()
    assert [w.run_once() for _ in range(4)] == [True, True, True, False]
    job = venv.job(u, jid)
    assert (job["status"], job["attempts"], job["error_code"]) == ("failed", 3, "PROVIDER_UNAVAILABLE")
    assert venv.turns(u, cid) == [] and venv.sql("SELECT count(*) FROM stt_results").scalar() == 0


def test_permanent_provider_rejection_fails_immediately(venv):
    u = venv.user()
    cid = venv.conversation(u)
    FakeStt.fail_next = [ProviderRejected("no speech")]
    job = venv.job(u, venv.upload(u, cid).json()["id"])
    venv.drain()
    job = venv.job(u, job["id"])
    assert (job["status"], job["attempts"], job["error_code"]) == ("failed", 1, "PROVIDER_REJECTED")


def test_conversation_ended_before_processing_fails_the_job_cleanly(venv):
    u = venv.user()
    cid = venv.conversation(u)
    jid = venv.upload(u, cid).json()["id"]
    assert venv.client.post(f"/api/v1/conversations/{cid}/end", json={}, headers=u.headers).status_code == 200
    venv.drain()
    job = venv.job(u, jid)
    assert (job["status"], job["error_code"]) == ("failed", "CONVERSATION_NOT_ACTIVE")
    assert venv.sql("SELECT count(*) FROM turns WHERE conversation_id=:c", c=cid).scalar() == 0


def test_tts_failure_degrades_to_a_text_reply_instead_of_failing(venv):
    u = venv.user()
    cid = venv.conversation(u)
    FakeTts.fail_next = [ProviderUnavailable("tts down")]
    assert venv.talk(u, cid, "I want to book an appointment")["status"] == "succeeded"
    assistant = venv.turns(u, cid)[1]
    assert assistant["text"] and venv.sql("SELECT count(*) FROM tts_outputs").scalar() == 0
    assert venv.client.get(f"/api/v1/conversations/{cid}/turns/{assistant['id']}/audio", headers=u.headers).status_code == 404
    assert len(FakeStt.calls) == 1                                            # STT was NOT re-run


# ------------------------------------------------------------------ crash recovery, fencing, ordering, concurrency
def test_dead_worker_job_is_recovered_when_its_lease_expires(venv):
    u = venv.user()
    cid = venv.conversation(u)
    jid = venv.upload(u, cid).json()["id"]
    venv.sql("UPDATE jobs SET status='running', locked_at=now() - interval '10 minutes', locked_by='dead', attempts=1 WHERE id=:j", j=jid)
    w = venv.worker()
    assert w.recover_stale() == 1
    assert venv.job(u, jid)["error_code"] == "LEASE_EXPIRED" and venv.job(u, jid)["status"] == "queued"
    assert w.run_once() is True and venv.job(u, jid)["status"] == "succeeded"


def test_stale_job_out_of_attempts_is_failed_not_requeued_forever(venv):
    u = venv.user()
    cid = venv.conversation(u)
    jid = venv.upload(u, cid).json()["id"]
    venv.sql("UPDATE jobs SET status='running', locked_at=now() - interval '10 minutes', locked_by='dead', attempts=3 WHERE id=:j", j=jid)
    assert venv.worker().recover_stale() == 1 and venv.job(u, jid)["status"] == "failed"


def test_worker_that_lost_its_lease_cannot_write_anything(venv):
    u = venv.user()
    cid = venv.conversation(u)
    jid = venv.upload(u, cid).json()["id"]
    with venv.Session() as s:
        job = jobs_repo.claim_next(s, "worker-A")
        s.commit()
    venv.sql("UPDATE jobs SET locked_by='worker-B' WHERE id=:j", j=jid)      # lease taken over
    pipeline = AudioTurnPipeline(venv.Session, get_storage(), get_settings())
    with pytest.raises(LeaseLost):
        pipeline.run(job.id, "worker-A")
    assert venv.turns(u, cid) == []


def test_jobs_of_one_conversation_run_one_at_a_time_in_order(venv):
    u = venv.user()
    cid = venv.conversation(u)
    first, second = venv.upload(u, cid).json()["id"], venv.upload(u, cid).json()["id"]
    with venv.Session() as s1, venv.Session() as s2:
        j1 = jobs_repo.claim_next(s1, "w1")
        s1.commit()
        assert str(j1.id) == first
        assert jobs_repo.claim_next(s2, "w2") is None                         # blocked while the first is unfinished
        AudioTurnPipeline(venv.Session, get_storage(), get_settings()).run(j1.id, "w1")
        j2 = jobs_repo.claim_next(s2, "w2")
        assert j2 is not None and str(j2.id) == second


def test_parallel_workers_never_claim_the_same_job(venv):
    u = venv.user()
    ids = {venv.upload(u, venv.conversation(u)).json()["id"] for _ in range(8)}
    claimed, lock = [], threading.Lock()
    barrier = threading.Barrier(4)

    def work(n):
        barrier.wait()
        while True:
            with venv.Session() as s:
                job = jobs_repo.claim_next(s, f"t{n}")
                s.commit()
            if job is None:
                return
            with lock:
                claimed.append(str(job.id))

    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(claimed) == sorted(ids) and len(claimed) == len(set(claimed)) == 8     # exactly once each (SKIP LOCKED)


# ------------------------------------------------------------------ upload validation + access control
def test_invalid_audio_is_rejected_before_anything_is_queued(venv):
    u = venv.user()
    cid = venv.conversation(u)
    mp3 = venv.upload(u, cid, wav=b"ID3" + b"\x00" * 300, content_type="audio/mpeg")     # wrong bytes, honest header
    assert mp3.status_code == 400 and mp3.json()["error"]["code"] == "UNSUPPORTED_AUDIO_FORMAT"
    liar = venv.upload(u, cid, wav=b"ID3" + b"\x00" * 300, content_type="audio/wav")      # wrong bytes, lying header
    assert liar.json()["error"]["code"] == "UNSUPPORTED_AUDIO_FORMAT"
    long = venv.upload(u, cid, wav=wav_bytes(61))
    assert long.status_code == 400 and long.json()["error"]["code"] == "AUDIO_TOO_LONG"
    assert venv.sql("SELECT count(*) FROM jobs WHERE conversation_id=:c", c=cid).scalar() == 0


def test_oversized_body_is_rejected_with_413(venv):
    u = venv.user()
    cid = venv.conversation(u)
    r = venv.upload(u, cid, wav=b"RIFF" + b"\x00" * 14_000_000)
    assert r.status_code == 413 and r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_foreign_or_ended_conversation_is_refused_and_stores_nothing(venv):
    alice, mallory = venv.user(), venv.user()
    cid = venv.conversation(alice)
    before = len(list(get_storage().iter_keys()))
    r = venv.upload(mallory, cid, wav=wav_bytes(seed=99))
    assert r.status_code == 404 and len(list(get_storage().iter_keys())) == before      # no file written for a stranger
    venv.client.post(f"/api/v1/conversations/{cid}/end", json={}, headers=alice.headers)
    assert venv.upload(alice, cid).json()["error"]["code"] == "CONVERSATION_NOT_ACTIVE"


def test_upload_requires_key_language_role_and_login(venv):
    u, rater = venv.user(), venv.user("rater")
    cid = venv.conversation(u)
    url = f"/api/v1/conversations/{cid}/audio-turns"
    files = {"audio": ("a.wav", wav_bytes(), "audio/wav")}
    assert venv.client.post(url, files=files, headers=u.headers).status_code == 400                 # no Idempotency-Key
    assert venv.upload(u, cid, hint="xx").json()["error"]["code"] == "UNKNOWN_LANGUAGE"
    assert venv.upload(rater, cid).status_code == 403
    assert venv.client.post(url, files=files, headers={"Idempotency-Key": uuid4().hex}).status_code == 401


def test_flooding_is_throttled_per_user(venv, monkeypatch):
    u = venv.user()
    cid = venv.conversation(u)
    monkeypatch.setattr(get_settings(), "max_pending_jobs_per_user", 2)
    assert [venv.upload(u, cid).status_code for _ in range(3)] == [202, 202, 429]
    assert venv.upload(u, cid).json()["error"]["code"] == "TOO_MANY_PENDING_JOBS"
    venv.client.app.state.upload_limiter = SlidingWindowLimiter(1, 60)
    venv.upload(u, venv.conversation(u))
    limited = venv.upload(u, venv.conversation(u))
    assert limited.status_code == 429 and "retry-after" in limited.headers


def test_audio_and_job_access_follow_conversation_ownership(venv):
    alice, mallory, operator = venv.user(), venv.user(), venv.user("operator")
    cid = venv.conversation(alice)
    job = venv.talk(alice, cid, "I want to book an appointment")
    user_turn = venv.turns(alice, cid)[0]["id"]
    url = f"/api/v1/conversations/{cid}/turns/{user_turn}/audio"
    assert venv.client.get(url, headers=mallory.headers).status_code == 404
    assert venv.client.get(url, headers=operator.headers).status_code == 200             # audited staff read
    assert venv.client.get(f"/api/v1/jobs/{job['id']}", headers=mallory.headers).status_code == 404
    text_turn = venv.client.post(f"/api/v1/conversations/{cid}/turns", json={"text": "hi", "language_code": "en"},
                                 headers={**alice.headers, "Idempotency-Key": uuid4().hex}).json()["id"]
    assert venv.client.get(f"/api/v1/conversations/{cid}/turns/{text_turn}/audio", headers=alice.headers).status_code == 404


# ------------------------------------------------------------------ queue primitives (deterministic, no timing luck)
def test_claim_skips_rows_locked_by_another_worker_instead_of_waiting(venv):
    """A worker that has claimed (but not yet committed) must not stall the others: they take a DIFFERENT job."""
    from sqlalchemy import text
    u = venv.user()
    first, second = venv.upload(u, venv.conversation(u)).json()["id"], venv.upload(u, venv.conversation(u)).json()["id"]
    with venv.Session() as s1, venv.Session() as s2:
        j1 = jobs_repo.claim_next(s1, "w1")                      # holds the row lock: s1 has NOT committed
        s2.execute(text("SET LOCAL lock_timeout = '2s'"))         # without SKIP LOCKED this would wait, then error
        j2 = jobs_repo.claim_next(s2, "w2")
        assert j1 is not None and j2 is not None and j1.id != j2.id
        assert {str(j1.id), str(j2.id)} == {first, second}


@pytest.mark.parametrize("operation", ["lock_mine", "heartbeat", "succeed", "fail", "requeue"])
def test_every_post_claim_write_is_fenced_by_the_lease(venv, operation):
    """Another worker owns the job (lease taken over): none of these may touch it."""
    u = venv.user()
    cid = venv.conversation(u)
    jid = venv.upload(u, cid).json()["id"]
    with venv.Session() as s:
        jobs_repo.claim_next(s, "worker-A")
        s.commit()
    venv.sql("UPDATE jobs SET locked_by='worker-B' WHERE id=:j", j=jid)
    before = venv.sql("SELECT status, locked_by, locked_at, attempts, error_code, finished_at FROM jobs WHERE id=:j", j=jid).one()
    with venv.Session() as s:
        ops = {
            "lock_mine": lambda: jobs_repo.lock_mine(s, jid, "worker-A") is not None,
            "heartbeat": lambda: jobs_repo.heartbeat(s, jid, "worker-A"),
            "succeed": lambda: jobs_repo.finish_succeeded(s, jid, "worker-A"),
            "fail": lambda: jobs_repo.finish_failed(s, jid, "worker-A", "X"),
            "requeue": lambda: jobs_repo.requeue(s, jid, "worker-A", "X", 0),
        }
        assert ops[operation]() is False                           # refused
        s.commit()
    assert venv.sql("SELECT status, locked_by, locked_at, attempts, error_code, finished_at FROM jobs WHERE id=:j", j=jid).one() == before
