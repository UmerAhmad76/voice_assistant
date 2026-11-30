"""Conversations/turns against a real migrated Postgres. Focus: ownership (BOLA), idempotent retries,
concurrency, lifecycle and pagination. Test users live under @convtest.io and are removed afterwards."""
import os
import threading
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db.models import User
from app.db.session import get_db
from app.schemas.conversations import ConversationCreate, TurnCreate
from app.services import conversation_service

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
PW = "correct-horse-battery"
CONV, TURNS = "/api/v1/conversations", "/api/v1/conversations/{}/turns"


@pytest.fixture
def engine():
    e = create_engine(URL)
    yield e
    with e.begin() as c:
        c.execute(text("DELETE FROM conversations WHERE user_id IN (SELECT id FROM users WHERE email LIKE '%@convtest.io')"))
        c.execute(text("DELETE FROM users WHERE email LIKE '%@convtest.io'"))  # tokens + idempotency keys cascade
    e.dispose()


@pytest.fixture
def api(client, engine):
    Session = sessionmaker(bind=engine)

    def real_db():
        with Session() as s:
            yield s

    client.app.dependency_overrides[get_db] = real_db
    client.engine, client.Session = engine, Session
    return client


def sql(api, query, **p):
    with api.engine.begin() as c:
        return c.execute(text(query), p)


def make_user(api, role="end_user"):
    """Register + (optionally) promote + login. Returns (headers, user_id)."""
    email = f"{uuid4().hex[:10]}@convtest.io"
    assert api.post("/api/v1/auth/register", json={"email": email, "password": PW, "display_name": "T"}).status_code == 201
    if role != "end_user":
        sql(api, "UPDATE users SET role=:r WHERE email=:e", r=role, e=email)
    token = api.post("/api/v1/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}, sql(api, "SELECT id FROM users WHERE email=:e", e=email).scalar()


def idem(headers):
    return {**headers, "Idempotency-Key": uuid4().hex}


def new_conv(api, headers, domain="healthcare"):
    r = api.post(CONV, json={"domain": domain}, headers=idem(headers))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def turn(api, headers, cid, text_="mujhe appointment chahiye", **kw):
    body = {"text": text_, "language_code": "ur", **kw}
    return api.post(TURNS.format(cid), json=body, headers=idem(headers))


# ---------- access control ----------
def test_requires_authentication_and_rater_is_denied(api):
    assert api.get(CONV).status_code == 401
    rater, _ = make_user(api, "rater")
    assert api.get(CONV, headers=rater).status_code == 403
    assert api.post(CONV, json={"domain": "healthcare"}, headers=idem(rater)).status_code == 403


def test_other_users_conversation_is_404_for_every_operation_bola(api):
    alice, _ = make_user(api)
    mallory, _ = make_user(api)
    cid = new_conv(api, alice)
    turn(api, alice, cid)

    assert api.get(f"{CONV}/{cid}", headers=mallory).status_code == 404
    assert api.get(TURNS.format(cid), headers=mallory).status_code == 404
    assert turn(api, mallory, cid).status_code == 404
    assert api.post(f"{CONV}/{cid}/end", json={}, headers=mallory).status_code == 404
    # indistinguishable from a conversation that does not exist at all
    ghost = api.get(f"{CONV}/{uuid4()}", headers=mallory)
    assert ghost.status_code == 404 and ghost.json()["error"]["message"] == api.get(f"{CONV}/{cid}", headers=mallory).json()["error"]["message"]
    # and the victim's conversation is untouched
    assert sql(api, "SELECT count(*) FROM turns WHERE conversation_id=:c", c=cid).scalar() == 1


def test_list_only_returns_own_conversations(api):
    alice, _ = make_user(api)
    bob, _ = make_user(api)
    mine, theirs = new_conv(api, alice), new_conv(api, bob)
    ids = [c["id"] for c in api.get(CONV, headers=alice).json()["items"]]
    assert mine in ids and theirs not in ids


def test_staff_can_read_any_conversation_but_never_write_and_reads_are_audited(api, caplog):
    patient, _ = make_user(api)
    operator, _ = make_user(api, "operator")
    cid = new_conv(api, patient)
    turn(api, patient, cid)

    caplog.set_level("INFO")
    assert api.get(f"{CONV}/{cid}", headers=operator).status_code == 200
    assert len(api.get(TURNS.format(cid), headers=operator).json()["items"]) == 1
    assert any(r.getMessage() == "conversation.staff_access" for r in caplog.records)

    assert turn(api, operator, cid).status_code == 404                      # cannot write into a patient's conversation
    assert api.post(f"{CONV}/{cid}/end", json={}, headers=operator).status_code == 404


# ---------- idempotency ----------
def test_idempotency_key_is_required(api):
    h, _ = make_user(api)
    r = api.post(CONV, json={"domain": "healthcare"}, headers=h)
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_retry_with_same_key_returns_same_result_and_creates_one_row(api):
    h, uid = make_user(api)
    headers = idem(h)
    first = api.post(CONV, json={"domain": "healthcare"}, headers=headers)
    retry = api.post(CONV, json={"domain": "healthcare"}, headers=headers)
    assert first.status_code == retry.status_code == 201 and first.json() == retry.json()
    assert retry.headers["idempotent-replayed"] == "true" and "idempotent-replayed" not in first.headers
    assert sql(api, "SELECT count(*) FROM conversations WHERE user_id=:u", u=uid).scalar() == 1


def test_same_key_with_different_request_is_conflict(api):
    h, _ = make_user(api)
    headers = idem(h)
    assert api.post(CONV, json={"domain": "healthcare"}, headers=headers).status_code == 201
    r = api.post(CONV, json={"domain": "customer_support"}, headers=headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "IDEMPOTENCY_KEY_CONFLICT"


def test_same_key_from_different_users_does_not_collide(api):
    a, _ = make_user(api)
    b, _ = make_user(api)
    key = {"Idempotency-Key": uuid4().hex}
    ra = api.post(CONV, json={"domain": "healthcare"}, headers={**a, **key})
    rb = api.post(CONV, json={"domain": "healthcare"}, headers={**b, **key})
    assert ra.status_code == rb.status_code == 201 and ra.json()["id"] != rb.json()["id"]


def test_turn_retry_does_not_duplicate(api):
    h, _ = make_user(api)
    cid = new_conv(api, h)
    headers = idem(h)
    body = {"text": "hello", "language_code": "en"}
    r1 = api.post(TURNS.format(cid), json=body, headers=headers)
    r2 = api.post(TURNS.format(cid), json=body, headers=headers)
    assert r1.json() == r2.json() and r1.json()["seq"] == 1
    assert sql(api, "SELECT count(*) FROM turns WHERE conversation_id=:c", c=cid).scalar() == 1


def test_expired_key_can_be_reused(api):
    h, uid = make_user(api)
    headers = idem(h)
    first = api.post(CONV, json={"domain": "healthcare"}, headers=headers)
    sql(api, "UPDATE idempotency_keys SET expires_at = now() - interval '1 second', created_at = now() - interval '2 days' WHERE user_id=:u", u=uid)
    second = api.post(CONV, json={"domain": "healthcare"}, headers=headers)
    assert second.status_code == 201 and second.json()["id"] != first.json()["id"]


# ---------- concurrency (service level, one DB session per thread, like real workers) ----------
def _run_threads(n, target):
    barrier, errors = threading.Barrier(n), []

    def wrapped(i):
        try:
            barrier.wait()
            target(i)
        except Exception as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=wrapped, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return errors


def test_parallel_turns_get_unique_gapless_sequence_numbers(api):
    h, uid = make_user(api)
    cid = new_conv(api, h)

    def post(i):
        with api.Session() as s:
            user = s.get(User, uid)
            conversation_service.add_user_turn(s, user=user, conversation_id=cid, idem_key=uuid4().hex,
                                               data=TurnCreate(text=f"m{i}", language_code="en"))

    assert _run_threads(8, post) == []
    seqs = sorted(r[0] for r in sql(api, "SELECT seq FROM turns WHERE conversation_id=:c", c=cid).all())
    assert seqs == list(range(1, 9))


def test_parallel_requests_with_same_key_run_exactly_once(api):
    h, uid = make_user(api)
    cid = new_conv(api, h)
    key, results = uuid4().hex, []

    def post(_):
        with api.Session() as s:
            user = s.get(User, uid)
            results.append(conversation_service.add_user_turn(
                s, user=user, conversation_id=cid, idem_key=key, data=TurnCreate(text="once", language_code="en")))

    assert _run_threads(6, post) == []
    assert sql(api, "SELECT count(*) FROM turns WHERE conversation_id=:c", c=cid).scalar() == 1
    assert len({r.body["id"] for r in results}) == 1 and sum(not r.replayed for r in results) == 1


# ---------- turns: validation + rules ----------
def test_turn_validation(api):
    h, _ = make_user(api)
    cid = new_conv(api, h)
    assert turn(api, h, cid, "   ").status_code == 400
    assert turn(api, h, cid, "x" * 4001).status_code == 400
    bad_lang = turn(api, h, cid, language_code="xx")
    assert bad_lang.status_code == 400 and bad_lang.json()["error"]["code"] == "UNKNOWN_LANGUAGE"
    # clients cannot forge the speaker, sequence number or owner
    for forged in ({"speaker": "assistant"}, {"seq": 99}, {"user_id": str(uuid4())}):
        assert turn(api, h, cid, **forged).status_code == 400
    assert sql(api, "SELECT count(*) FROM turns WHERE conversation_id=:c", c=cid).scalar() == 0


def test_turns_are_numbered_in_order_with_user_speaker_and_code_switch_flag(api):
    h, _ = make_user(api)
    cid = new_conv(api, h)
    a = turn(api, h, cid, "mujhe doctor se appointment book karna hai", is_code_switched=True).json()
    b = turn(api, h, cid, "tomorrow morning", language_code="en").json()
    assert (a["seq"], b["seq"]) == (1, 2) and a["speaker"] == "user" and a["is_code_switched"] is True


def test_turn_limit_is_enforced(api, monkeypatch):
    monkeypatch.setattr(conversation_service, "MAX_TURNS_PER_CONVERSATION", 2)
    h, _ = make_user(api)
    cid = new_conv(api, h)
    assert turn(api, h, cid).status_code == 201 and turn(api, h, cid).status_code == 201
    r = turn(api, h, cid)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONVERSATION_TURN_LIMIT"


# ---------- lifecycle ----------
def test_end_conversation_lifecycle(api):
    h, _ = make_user(api)
    cid = new_conv(api, h)
    ended = api.post(f"{CONV}/{cid}/end", json={"outcome": "completed"}, headers=h)
    assert ended.status_code == 200 and ended.json()["status"] == "completed" and ended.json()["ended_at"]
    # repeating the same call is harmless (idempotent by nature) ...
    assert api.post(f"{CONV}/{cid}/end", json={"outcome": "completed"}, headers=h).json() == ended.json()
    # ... but changing the outcome, or adding turns afterwards, is refused
    r = api.post(f"{CONV}/{cid}/end", json={"outcome": "abandoned"}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONVERSATION_ALREADY_ENDED"
    t = turn(api, h, cid)
    assert t.status_code == 409 and t.json()["error"]["code"] == "CONVERSATION_NOT_ACTIVE"


def test_ending_abandons_pending_clarifications(api):
    h, _ = make_user(api)
    cid = new_conv(api, h)
    trig = turn(api, h, cid).json()["id"]
    q = uuid4()
    sql(api, "INSERT INTO turns (id,conversation_id,seq,speaker,text,language_code) VALUES (:q,:c,2,'assistant','kya aap ne ...?','ur')", q=q, c=cid)
    sql(api, "INSERT INTO clarifications (id,conversation_id,trigger_turn_id,question_turn_id,reason,confidence,threshold) "
             "VALUES (:i,:c,:t,:q,'ambiguous_intent',0.3,0.6)", i=uuid4(), c=cid, t=trig, q=q)
    api.post(f"{CONV}/{cid}/end", json={}, headers=h)
    status, closed = sql(api, "SELECT status, closed_at FROM clarifications WHERE conversation_id=:c", c=cid).one()
    assert status == "abandoned" and closed is not None


# ---------- pagination ----------
def test_keyset_pagination_visits_every_row_once(api):
    h, _ = make_user(api)
    made = {new_conv(api, h) for _ in range(5)}
    seen, cursor, pages = [], None, 0
    while True:
        r = api.get(CONV, params={"limit": 2, **({"cursor": cursor} if cursor else {})}, headers=h).json()
        seen += [c["id"] for c in r["items"]]
        pages, cursor = pages + 1, r["next_cursor"]
        if cursor is None:
            break
    assert pages == 3 and len(seen) == len(set(seen)) == 5 and set(seen) == made


def test_pagination_rejects_bad_cursor_and_limits_and_filters_by_status(api):
    h, _ = make_user(api)
    cid, _other = new_conv(api, h), new_conv(api, h)
    api.post(f"{CONV}/{cid}/end", json={}, headers=h)
    bad = api.get(CONV, params={"cursor": "not-a-cursor"}, headers=h)
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "INVALID_CURSOR"
    assert api.get(CONV, params={"limit": 0}, headers=h).status_code == 400
    assert api.get(CONV, params={"limit": 101}, headers=h).status_code == 400
    done = api.get(CONV, params={"status": "completed"}, headers=h).json()["items"]
    assert [c["id"] for c in done] == [cid]


def test_turn_pagination_by_sequence(api):
    h, _ = make_user(api)
    cid = new_conv(api, h)
    for i in range(5):
        turn(api, h, cid, f"m{i}")
    p1 = api.get(TURNS.format(cid), params={"limit": 2}, headers=h).json()
    p2 = api.get(TURNS.format(cid), params={"limit": 2, "after_seq": p1["next_after_seq"]}, headers=h).json()
    p3 = api.get(TURNS.format(cid), params={"limit": 2, "after_seq": p2["next_after_seq"]}, headers=h).json()
    assert [t["seq"] for t in p1["items"] + p2["items"] + p3["items"]] == [1, 2, 3, 4, 5] and p3["next_after_seq"] is None


# ---------- languages ----------
def test_languages_endpoint_requires_auth_and_lists_supported(api):
    assert api.get("/api/v1/languages").status_code == 401
    h, _ = make_user(api)
    langs = {x["code"]: x["direction"] for x in api.get("/api/v1/languages", headers=h).json()}
    assert langs == {"en": "ltr", "ur": "rtl"}
