"""MOS rating workflow and the model-registry admin API."""
import os
from uuid import uuid4

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL not set")
M = "/api/v1/mos"


def make_tts_output(venv, user=None):
    user = user or venv.user()
    cid = venv.conversation(user)
    venv.talk(user, cid, "I want to book an appointment")
    assistant = venv.turns(user, cid)[1]
    return str(venv.sql("SELECT id FROM tts_outputs WHERE turn_id=:t", t=assistant["id"]).scalar())


def rate(venv, rater, tts, dimension, score, comment=None):
    return venv.client.put(f"{M}/tts-outputs/{tts}/ratings/{dimension}", json={"score": score, "comment": comment}, headers=rater.headers)


def tasks(venv, rater, dimension):
    return venv.client.get(f"{M}/tasks", params={"dimension": dimension}, headers=rater.headers)


# ------------------------------------------------------------------ MOS
def test_rater_workflow_overwrite_tasks_and_privacy(venv):
    tts, r1 = make_tts_output(venv), venv.user("rater")
    page = tasks(venv, r1, "naturalness").json()
    mine = next(t for t in page["items"] if t["tts_output_id"] == tts)
    assert set(mine) == {"tts_output_id", "language_code", "text"}                    # never user/conversation ids

    assert rate(venv, r1, tts, "naturalness", 4, "good").status_code == 200
    second = rate(venv, r1, tts, "naturalness", 5)                                     # same dimension again: overwrite
    assert second.status_code == 200 and second.json()["score"] == 5 and second.json()["comment"] is None
    assert venv.sql("SELECT count(*) FROM mos_ratings WHERE tts_output_id=:t", t=tts).scalar() == 1
    assert all(t["tts_output_id"] != tts for t in tasks(venv, r1, "naturalness").json()["items"])      # no longer pending
    assert any(t["tts_output_id"] == tts for t in tasks(venv, r1, "intelligibility").json()["items"])  # other dimension still is


def test_summary_averages_across_raters_and_filters(venv):
    tts, r1, r2, op = make_tts_output(venv), venv.user("rater"), venv.user("rater"), venv.user("operator")
    rate(venv, r1, tts, "naturalness", 5)
    rate(venv, r2, tts, "naturalness", 2)
    rows = venv.client.get(f"{M}/summary", headers=op.headers).json()
    row = next(r for r in rows if r["dimension"] == "naturalness" and r["model_name"] == "fake-tts" and r["language_code"] == "en")
    assert row["ratings"] == 2 and row["mean_score"] == 3.5
    assert venv.client.get(f"{M}/summary", params={"language": "ur"}, headers=op.headers).json() == []
    assert venv.client.get(f"{M}/summary", params={"model_id": row["model_id"]}, headers=op.headers).json()


def test_mos_input_validation_and_role_gates(venv):
    tts, rater, user, op = make_tts_output(venv), venv.user("rater"), venv.user(), venv.user("operator")
    assert rate(venv, rater, tts, "naturalness", 0).status_code == 400
    assert rate(venv, rater, tts, "naturalness", 6).status_code == 400
    assert rate(venv, rater, tts, "loudness", 3).status_code == 400
    assert rate(venv, rater, str(uuid4()), "naturalness", 3).status_code == 404
    assert rate(venv, user, tts, "naturalness", 3).status_code == 403
    assert rate(venv, op, tts, "naturalness", 3).status_code == 403                    # staff read results, they do not vote
    assert venv.client.get(f"{M}/summary", headers=rater.headers).status_code == 403
    assert tasks(venv, user, "naturalness").status_code == 403


def test_rater_and_staff_can_fetch_rating_audio_but_end_users_cannot(venv):
    tts, rater, op, user = make_tts_output(venv), venv.user("rater"), venv.user("operator"), venv.user()
    for actor, status in ((rater, 200), (op, 200), (user, 403)):
        r = venv.client.get(f"{M}/tts-outputs/{tts}/audio", headers=actor.headers)
        assert r.status_code == status and (status != 200 or r.content[:4] == b"RIFF")
    assert venv.client.get(f"{M}/tts-outputs/{uuid4()}/audio", headers=rater.headers).status_code == 404


# ------------------------------------------------------------------ model registry
def test_model_registry_permissions_validation_and_secret_redaction(venv):
    admin, op = venv.user("admin"), venv.user("operator")
    body = {"kind": "stt", "name": "vt-whisper", "version": "1", "provider": "fake",
            "config": {"api_key": "sk-very-secret", "device": "cpu", "nested": {"token": "abc"}}}
    assert venv.client.post("/api/v1/models", json=body, headers=op.headers).status_code == 403
    unknown = venv.client.post("/api/v1/models", json={**body, "provider": "nope"}, headers=admin.headers)
    assert unknown.status_code == 400 and "fake" in unknown.json()["error"]["details"]["allowed"]

    created = venv.client.post("/api/v1/models", json=body, headers=admin.headers)
    assert created.status_code == 201 and "sk-very-secret" not in created.text
    assert created.json()["config"] == {"api_key": "[REDACTED]", "device": "cpu", "nested": {"token": "[REDACTED]"}}
    listed = venv.client.get("/api/v1/models", params={"kind": "stt"}, headers=op.headers)
    assert listed.status_code == 200 and "sk-very-secret" not in listed.text and any(m["name"] == "vt-whisper" for m in listed.json())
    assert venv.sql("SELECT config->>'api_key' FROM ai_models WHERE name='vt-whisper'").scalar() == "sk-very-secret"   # stored intact
    dup = venv.client.post("/api/v1/models", json=body, headers=admin.headers)
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "MODEL_EXISTS"


def test_routes_validate_kind_and_language_and_upsert_idempotently(venv):
    admin, op = venv.user("admin"), venv.user("operator")
    a = venv.client.post("/api/v1/models", json={"kind": "stt", "name": "vt-a", "version": "1", "provider": "fake"}, headers=admin.headers).json()["id"]
    b = venv.client.post("/api/v1/models", json={"kind": "stt", "name": "vt-b", "version": "1", "provider": "fake"}, headers=admin.headers).json()["id"]
    tts = str(venv.sql("SELECT id FROM ai_models WHERE name='fake-tts'").scalar())
    route = {"language_code": "ur", "kind": "stt", "priority": 5}
    put = lambda model, **kw: venv.client.put("/api/v1/model-routes", json={**route, "model_id": model, **kw}, headers=admin.headers)

    assert venv.client.put("/api/v1/model-routes", json={**route, "model_id": a}, headers=op.headers).status_code == 403
    assert put(tts).json()["error"]["code"] == "MODEL_KIND_MISMATCH"
    assert put(a, language_code="xx").json()["error"]["code"] == "UNKNOWN_LANGUAGE"
    assert put(a, priority=10).status_code == 400 and put(str(uuid4())).status_code == 404
    assert put(a).status_code == 200 and put(a).status_code == 200                      # repeating is harmless
    assert put(b).json()["model_id"] == b                                               # same slot, new model: replaced
    routes = venv.client.get("/api/v1/model-routes", headers=op.headers).json()
    assert [r["model_id"] for r in routes if (r["language_code"], r["kind"], r["priority"]) == ("ur", "stt", 5)] == [b]
