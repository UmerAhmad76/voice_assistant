"""STT evaluation: datasets, labelled samples, runs executed by the worker, and the corpus WER report."""
import os
from uuid import uuid4

import pytest

from app.ml.providers.fake import FakeStt, sha256_hex
from app.ml.types import ProviderRejected, ProviderTimeout
from conftest import stt_out, wav_bytes

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL not set")
D = "/api/v1/eval"


def make_dataset(venv, op, name=None, domain="healthcare"):
    r = venv.client.post(f"{D}/datasets", json={"name": name or f"vt-{uuid4().hex[:8]}", "domain": domain}, headers=op.headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def add_sample(venv, op, ds, text, wav=None, script="arabic", profile="ur", key=None):
    return venv.client.post(
        f"{D}/datasets/{ds}/samples", data={"reference_text": text, "reference_script": script, "language_profile": profile},
        files={"audio": ("s.wav", wav if wav is not None else wav_bytes(), "audio/wav")},
        headers={**op.headers, "Idempotency-Key": key or uuid4().hex})


def start_run(venv, op, ds, model_id, normalization="urdu-v1", key=None):
    return venv.client.post(f"{D}/runs", json={"dataset_id": ds, "model_id": model_id, "normalization": normalization},
                            headers={**op.headers, "Idempotency-Key": key or uuid4().hex})


def fake_stt_id(venv):
    return str(venv.sql("SELECT id FROM ai_models WHERE name='fake-stt' AND version='1'").scalar())


def summary(venv, op, run_id):
    return venv.client.get(f"{D}/runs/{run_id}", headers=op.headers).json()


# ------------------------------------------------------------------ datasets & samples
def test_only_operators_and_admins_can_use_evaluation(venv):
    op, user, rater = venv.user("operator"), venv.user(), venv.user("rater")
    for actor in (user, rater):
        assert venv.client.get(f"{D}/datasets", headers=actor.headers).status_code == 403
        assert venv.client.post(f"{D}/datasets", json={"name": "x", "domain": "healthcare"}, headers=actor.headers).status_code == 403
    assert venv.client.get(f"{D}/datasets").status_code == 401
    assert venv.client.get(f"{D}/datasets", headers=op.headers).status_code == 200


def test_dataset_names_are_unique_and_lists_are_paginated(venv):
    op = venv.user("operator")
    name = f"vt-{uuid4().hex[:8]}"
    make_dataset(venv, op, name)
    dup = venv.client.post(f"{D}/datasets", json={"name": name, "domain": "healthcare"}, headers=op.headers)
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "DATASET_NAME_TAKEN"
    made = {make_dataset(venv, op) for _ in range(3)}
    seen, cursor = [], None
    while True:
        page = venv.client.get(f"{D}/datasets", params={"limit": 2, **({"cursor": cursor} if cursor else {})}, headers=op.headers).json()
        seen += [d["id"] for d in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert made <= set(seen) and len(seen) == len(set(seen))


def test_sample_validation_and_idempotent_upload(venv):
    op = venv.user("operator")
    ds = make_dataset(venv, op)
    assert add_sample(venv, op, ds, "   ").status_code == 400
    assert add_sample(venv, op, ds, "۔۔۔ ...").json()["error"]["code"] == "INVALID_REFERENCE"      # no scorable words
    bad = venv.client.post(f"{D}/datasets/{ds}/samples", data={"reference_text": "ok", "reference_script": "latin", "language_profile": "en"},
                           files={"audio": ("s.wav", b"ID3" + b"\0" * 200, "audio/wav")}, headers={**op.headers, "Idempotency-Key": uuid4().hex})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "UNSUPPORTED_AUDIO_FORMAT"
    assert add_sample(venv, op, str(uuid4()), "hello", profile="en", script="latin").status_code == 404

    wav, key = wav_bytes(seed=7), uuid4().hex
    a, b = add_sample(venv, op, ds, "میں ٹھیک ہوں", wav, key=key), add_sample(venv, op, ds, "میں ٹھیک ہوں", wav, key=key)
    assert a.status_code == b.status_code == 201 and a.json() == b.json() and b.headers["idempotent-replayed"] == "true"
    dup = add_sample(venv, op, ds, "میں ٹھیک ہوں", wav)                                              # same audio, new key
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "AUDIO_ALREADY_IN_DATASET"


def test_sample_listing_pages_by_id(venv):
    op = venv.user("operator")
    ds = make_dataset(venv, op)
    ids = [add_sample(venv, op, ds, f"sample number {i}", script="latin", profile="en").json()["id"] for i in range(3)]
    p1 = venv.client.get(f"{D}/datasets/{ds}/samples", params={"limit": 2}, headers=op.headers).json()
    p2 = venv.client.get(f"{D}/datasets/{ds}/samples", params={"limit": 2, "after": p1["next_after"]}, headers=op.headers).json()
    assert sorted(i["id"] for i in p1["items"] + p2["items"]) == sorted(ids) and p2["next_after"] is None


# ------------------------------------------------------------------ the report
def test_run_produces_correct_corpus_wer_and_per_language_breakdown(venv):
    op = venv.user("operator")
    ds = make_dataset(venv, op)
    wav_a, wav_b = wav_bytes(seed=11), wav_bytes(seed=12)
    # A: Urdu, perfect once punctuation (۔) is normalised away.  B: English, one deletion + one insertion.
    add_sample(venv, op, ds, "میں ٹھیک ہوں", wav_a, "arabic", "ur")
    add_sample(venv, op, ds, "I need an appointment today", wav_b, "latin", "en")
    FakeStt.canned[sha256_hex(wav_a)] = stt_out("میں ٹھیک ہوں۔")
    FakeStt.canned[sha256_hex(wav_b)] = stt_out("I need appointment today please", lang="en")

    queued = start_run(venv, op, ds, fake_stt_id(venv))
    assert queued.status_code == 202 and queued.json()["kind"] == "eval_run"
    run_id = queued.json()["eval_run_id"]
    assert summary(venv, op, run_id)["run"]["status"] == "running" and summary(venv, op, run_id)["progress_done"] == 0
    venv.drain()

    s = summary(venv, op, run_id)
    assert s["run"]["status"] == "completed" and s["run"]["finished_at"] and (s["progress_done"], s["progress_total"]) == (2, 2)
    assert s["corpus_wer"] == pytest.approx(2 / 8)                                  # 2 errors / 8 reference words
    assert s["by_language_profile"]["ur"] == {"samples": 1, "ref_words": 3, "word_errors": 0, "wer": 0.0}
    assert s["by_language_profile"]["en"]["wer"] == pytest.approx(0.4) and s["by_language_profile"]["en"]["word_errors"] == 2

    p1 = venv.client.get(f"{D}/runs/{run_id}/results", params={"limit": 1}, headers=op.headers).json()
    p2 = venv.client.get(f"{D}/runs/{run_id}/results", params={"limit": 1, "after": p1["next_after"]}, headers=op.headers).json()
    rows = p1["items"] + p2["items"]
    assert len(rows) == 2 and p2["next_after"] is None
    assert sum(r["wer"] for r in rows) / 2 == pytest.approx(0.2) != s["corpus_wer"]    # averaging per-sample WER would be WRONG
    bad = next(r for r in rows if r["wer"] > 0)
    assert (bad["substitutions"], bad["deletions"], bad["insertions"], bad["ref_words"]) == (0, 1, 1, 5)


def test_silent_output_counts_as_total_deletion_not_a_crash(venv):
    op = venv.user("operator")
    ds = make_dataset(venv, op)
    add_sample(venv, op, ds, "one two three four", script="latin", profile="en")
    FakeStt.fail_next = [ProviderRejected("no speech")]
    run_id = start_run(venv, op, ds, fake_stt_id(venv)).json()["eval_run_id"]
    venv.drain()
    row = venv.client.get(f"{D}/runs/{run_id}/results", headers=op.headers).json()["items"][0]
    assert (row["deletions"], row["wer"], row["hypothesis_text"]) == (4, 1.0, "")


def test_interrupted_run_resumes_without_rescoring_finished_samples(venv, monkeypatch):
    op = venv.user("operator")
    ds = make_dataset(venv, op)
    for i in range(3):
        add_sample(venv, op, ds, f"reference words {i}", script="latin", profile="en")
    original, calls = FakeStt.transcribe, []

    def flaky(self, audio, *, language_hint):
        calls.append(1)
        if len(calls) == 2:
            raise ProviderTimeout("blip")           # fails on the SECOND sample, once
        return original(self, audio, language_hint=language_hint)

    monkeypatch.setattr(FakeStt, "transcribe", flaky)
    queued = start_run(venv, op, ds, fake_stt_id(venv)).json()
    w = venv.worker()
    assert w.run_once() is True
    assert venv.job(op, queued["id"])["status"] == "queued"
    assert summary(venv, op, queued["eval_run_id"])["progress_done"] == 1                # progress survived the failure
    assert w.run_once() is True
    s = summary(venv, op, queued["eval_run_id"])
    assert s["run"]["status"] == "completed" and s["progress_done"] == 3
    assert len(calls) == 4                                                                # 1 ok + 1 failed + 2 remaining, NOT 1+1+3


def test_run_request_validation_and_idempotency(venv):
    op = venv.user("operator")
    empty = make_dataset(venv, op)
    assert start_run(venv, op, empty, fake_stt_id(venv)).json()["error"]["code"] == "EMPTY_DATASET"
    ds = make_dataset(venv, op)
    add_sample(venv, op, ds, "hello world", script="latin", profile="en")
    tts_id = str(venv.sql("SELECT id FROM ai_models WHERE name='fake-tts'").scalar())
    assert start_run(venv, op, ds, tts_id).json()["error"]["code"] == "MODEL_NOT_USABLE"
    assert start_run(venv, op, ds, str(uuid4())).status_code == 404
    assert start_run(venv, op, ds, fake_stt_id(venv), normalization="nonsense").status_code == 400
    key = uuid4().hex
    a, b = start_run(venv, op, ds, fake_stt_id(venv), key=key), start_run(venv, op, ds, fake_stt_id(venv), key=key)
    assert a.json() == b.json() and b.headers["idempotent-replayed"] == "true"
    assert venv.sql("SELECT count(*) FROM eval_runs WHERE dataset_id=:d", d=ds).scalar() == 1


def test_a_run_whose_job_fails_is_marked_failed_never_stuck_running(venv):
    op, admin = venv.user("operator"), venv.user("admin")
    model = venv.client.post("/api/v1/models", json={"kind": "stt", "name": "vt-stt-eval", "version": "1", "provider": "fake"},
                             headers=admin.headers).json()["id"]
    ds = make_dataset(venv, op)
    add_sample(venv, op, ds, "hello world", script="latin", profile="en")
    queued = start_run(venv, op, ds, model).json()
    venv.sql("UPDATE ai_models SET status='deprecated' WHERE id=:m", m=model)             # operator retires it meanwhile
    venv.drain()
    job, s = venv.job(op, queued["id"]), summary(venv, op, queued["eval_run_id"])
    assert (job["status"], job["error_code"]) == ("failed", "MODEL_NOT_ACTIVE")
    assert s["run"]["status"] == "failed" and s["run"]["finished_at"]


def test_run_of_a_dead_worker_is_failed_when_attempts_are_exhausted(venv):
    op = venv.user("operator")
    ds = make_dataset(venv, op)
    add_sample(venv, op, ds, "hello world", script="latin", profile="en")
    queued = start_run(venv, op, ds, fake_stt_id(venv)).json()
    venv.sql("UPDATE jobs SET status='running', locked_at=now() - interval '1 hour', locked_by='dead', attempts=3 WHERE id=:j", j=queued["id"])
    assert venv.worker().recover_stale() == 1
    assert summary(venv, op, queued["eval_run_id"])["run"]["status"] == "failed"
