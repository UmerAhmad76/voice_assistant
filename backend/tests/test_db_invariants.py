"""Proves the DATABASE (not the app) rejects bad data. Needs a migrated Postgres:
    TEST_DATABASE_URL=postgresql+psycopg://user:pw@localhost:5432/voice_assistant pytest
Each test runs in a transaction that is rolled back, so no data is left behind."""
import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def conn():
    engine = create_engine(URL)
    with engine.connect() as c:
        outer = c.begin()
        yield c
        outer.rollback()
    engine.dispose()


def _ins(conn, sql, **p):
    conn.execute(text(sql), p)


def make_user(conn):
    uid = uuid4()
    _ins(conn, "INSERT INTO users (id,email,password_hash,display_name) VALUES (:i,:e,'x','T')", i=uid, e=f"{uid}@t.io")
    return uid


def make_model(conn, kind):
    mid = uuid4()
    _ins(conn, "INSERT INTO ai_models (id,kind,name,version,provider) VALUES (:i,:k,:n,'1','local')", i=mid, k=kind, n=str(mid))
    return mid


def make_conv(conn, user):
    cid = uuid4()
    _ins(conn, "INSERT INTO conversations (id,user_id,domain) VALUES (:i,:u,'healthcare')", i=cid, u=user)
    return cid


def make_turn(conn, conv, seq, speaker="user"):
    tid = uuid4()
    _ins(conn, "INSERT INTO turns (id,conversation_id,seq,speaker,text,language_code) VALUES (:i,:c,:s,:sp,'hi','ur')",
         i=tid, c=conv, s=seq, sp=speaker)
    return tid


def rejects(conn, sql, **p):
    # raises() must be OUTSIDE the savepoint so the error propagates through it and rolls it back;
    # otherwise the aborted transaction would poison every later statement in the test.
    with pytest.raises(IntegrityError):
        with conn.begin_nested():
            conn.execute(text(sql), p)


def test_active_conversation_cannot_have_ended_at(conn):
    rejects(conn, "INSERT INTO conversations (id,user_id,domain,status,ended_at) "
                  "VALUES (:i,:u,'healthcare','active',now())", i=uuid4(), u=make_user(conn))


def test_duplicate_turn_sequence_rejected(conn):
    conv = make_conv(conn, make_user(conn))
    make_turn(conn, conv, 1)
    rejects(conn, "INSERT INTO turns (id,conversation_id,seq,speaker,text,language_code) "
                  "VALUES (:i,:c,1,'user','dup','en')", i=uuid4(), c=conv)


def test_stt_route_cannot_point_to_tts_model(conn):
    tts = make_model(conn, "tts")
    rejects(conn, "INSERT INTO language_model_routes (id,language_code,kind,model_id) VALUES (:i,'ur','stt',:m)",
            i=uuid4(), m=tts)


def test_only_one_selected_transcript_per_turn(conn):
    turn = make_turn(conn, make_conv(conn, make_user(conn)), 1)
    sql = ("INSERT INTO stt_results (id,turn_id,model_id,transcript,detected_language_code,"
           "language_confidence,stt_confidence,latency_ms,is_selected) VALUES (:i,:t,:m,'x','ur',0.9,0.9,10,true)")
    _ins(conn, sql, i=uuid4(), t=turn, m=make_model(conn, "stt"))
    rejects(conn, sql, i=uuid4(), t=turn, m=make_model(conn, "stt"))


def test_confidence_must_be_between_0_and_1(conn):
    turn = make_turn(conn, make_conv(conn, make_user(conn)), 1)
    rejects(conn, "INSERT INTO stt_results (id,turn_id,model_id,transcript,detected_language_code,"
                  "language_confidence,stt_confidence,latency_ms) VALUES (:i,:t,:m,'x','ur',1.5,0.9,10)",
            i=uuid4(), t=turn, m=make_model(conn, "stt"))


def test_clarification_cannot_reference_turn_of_another_conversation(conn):
    user = make_user(conn)
    conv_a, conv_b = make_conv(conn, user), make_conv(conn, user)
    foreign_trigger = make_turn(conn, conv_b, 1)
    question = make_turn(conn, conv_a, 1, "assistant")
    rejects(conn, "INSERT INTO clarifications (id,conversation_id,trigger_turn_id,question_turn_id,reason,confidence,threshold) "
                  "VALUES (:i,:c,:t,:q,'ambiguous_intent',0.3,0.6)", i=uuid4(), c=conv_a, t=foreign_trigger, q=question)


def test_clarification_must_trigger_below_threshold(conn):
    conv = make_conv(conn, make_user(conn))
    trig, q = make_turn(conn, conv, 1), make_turn(conn, conv, 2, "assistant")
    rejects(conn, "INSERT INTO clarifications (id,conversation_id,trigger_turn_id,question_turn_id,reason,confidence,threshold) "
                  "VALUES (:i,:c,:t,:q,'ambiguous_intent',0.9,0.6)", i=uuid4(), c=conv, t=trig, q=q)


def test_eval_result_sample_must_belong_to_run_dataset(conn):
    user, model = make_user(conn), make_model(conn, "stt")
    ds1, ds2, run, asset = uuid4(), uuid4(), uuid4(), uuid4()
    for ds in (ds1, ds2):
        _ins(conn, "INSERT INTO eval_datasets (id,name,domain,created_by) VALUES (:i,:n,'healthcare',:u)", i=ds, n=str(ds), u=user)
    _ins(conn, "INSERT INTO audio_assets (id,storage_uri,mime_type,sample_rate_hz,duration_ms,size_bytes,sha256) "
               "VALUES (:i,CAST(:i AS text),'audio/wav',16000,1000,10,:h)", i=asset, h="a" * 64)
    sample_in_ds2 = uuid4()
    _ins(conn, "INSERT INTO eval_samples (id,dataset_id,audio_asset_id,reference_text,reference_script,language_profile) "
               "VALUES (:i,:d,:a,'ref','arabic','ur')", i=sample_in_ds2, d=ds2, a=asset)
    _ins(conn, "INSERT INTO eval_runs (id,dataset_id,model_id,normalization,created_by) VALUES (:i,:d,:m,'urdu-v1',:u)",
         i=run, d=ds1, m=model, u=user)
    # run belongs to ds1, sample to ds2 => no dataset_id satisfies both composite FKs
    rejects(conn, "INSERT INTO eval_results (id,run_id,sample_id,dataset_id,hypothesis_text,ref_words,substitutions,"
                  "deletions,insertions,wer,cer,latency_ms) VALUES (:i,:r,:s,:d,'h',3,0,0,0,0,0,10)",
            i=uuid4(), r=run, s=sample_in_ds2, d=ds1)


def test_mos_score_range_and_one_vote_per_rater(conn):
    user = make_user(conn)
    conv = make_conv(conn, user)
    turn = make_turn(conn, conv, 1, "assistant")
    asset, out = uuid4(), uuid4()
    _ins(conn, "INSERT INTO audio_assets (id,storage_uri,mime_type,sample_rate_hz,duration_ms,size_bytes,sha256) "
               "VALUES (:i,CAST(:i AS text),'audio/wav',22050,500,10,:h)", i=asset, h="b" * 64)
    _ins(conn, "INSERT INTO tts_outputs (id,turn_id,model_id,audio_asset_id,language_code,latency_ms) "
               "VALUES (:i,:t,:m,:a,'ur',50)", i=out, t=turn, m=make_model(conn, "tts"), a=asset)
    rejects(conn, "INSERT INTO mos_ratings (id,tts_output_id,rater_id,dimension,score) VALUES (:i,:o,:u,'naturalness',6)",
            i=uuid4(), o=out, u=user)
    ok = "INSERT INTO mos_ratings (id,tts_output_id,rater_id,dimension,score) VALUES (:i,:o,:u,'naturalness',4)"
    _ins(conn, ok, i=uuid4(), o=out, u=user)
    rejects(conn, ok, i=uuid4(), o=out, u=user)
