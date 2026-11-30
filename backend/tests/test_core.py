"""Contract tests for the core: error envelope, trace ids, probes. No DB needed except where noted."""
import os

import pytest

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"


def test_liveness_needs_no_database(client):
    r = client.get("/health/live")
    assert r.status_code == 200 and r.json()["status"] == "alive"


def test_app_error_uses_stable_envelope(client):
    r = client.get("/_t/notfound")
    err = r.json()["error"]
    assert r.status_code == 404
    assert err["code"] == "NOT_FOUND" and err["details"] == {"id": "abc"} and err["trace_id"]


def test_validation_error_is_400_and_never_echoes_input(client):
    r = client.get("/_t/int/not-a-number")
    body = r.json()
    assert r.status_code == 400 and body["error"]["code"] == "VALIDATION_ERROR"
    assert "not-a-number" not in r.text


def test_unhandled_exception_is_generic_500_without_internals(client):
    r = client.get("/_t/boom")
    assert r.status_code == 500 and r.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "secret internal detail" not in r.text


def test_unknown_route_gets_envelope(client):
    r = client.get("/nope")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_traceparent_is_propagated_to_header_and_body(client):
    r = client.get("/_t/notfound", headers={"traceparent": f"00-{TRACE}-00f067aa0ba902b7-01"})
    assert r.headers["x-trace-id"] == TRACE and r.json()["error"]["trace_id"] == TRACE


def test_trace_id_generated_when_missing(client):
    assert len(client.get("/health/live").headers["x-trace-id"]) == 32


def test_cors_preflight_allows_idempotency_key(monkeypatch):
    from fastapi.testclient import TestClient

    from app.core.config import get_settings
    from app.main import create_app

    monkeypatch.setenv("CORS_ORIGINS", '["http://localhost:5173"]')
    get_settings.cache_clear()
    try:
        with TestClient(create_app()) as cors_client:
            response = cors_client.options(
                "/api/v1/conversations",
                headers={
                    "Origin": "http://localhost:5173",
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "authorization,content-type,idempotency-key",
                },
            )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    allowed_headers = response.headers["access-control-allow-headers"].lower()
    assert "idempotency-key" in allowed_headers


def test_readiness_is_503_when_database_unreachable(client):
    r = client.get("/health/ready")
    assert r.status_code == 503 and r.json()["checks"]["database"] == "fail"


def test_metrics_use_route_template_not_raw_path(client):
    client.get("/_t/int/1"); client.get("/_t/int/2")
    text = client.get("/metrics").text
    assert 'route="/_t/int/{n}"' in text and 'route="/_t/int/1"' not in text


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL not set")
def test_readiness_ok_with_migrated_database(client):
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy import create_engine
    from app.db.session import get_db

    Session = sessionmaker(bind=create_engine(os.environ["TEST_DATABASE_URL"]))

    def real_db():
        with Session() as s:
            yield s

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()  # never hardcode a revision
    client.app.dependency_overrides[get_db] = real_db
    r = client.get("/health/ready")
    assert r.status_code == 200 and r.json()["checks"] == {"database": "ok", "migrations": head}


def test_openapi_schema_generates_and_lists_every_router(client):
    """Regression: a bad Form default once made /openapi.json (and so /docs) crash while all other tests passed."""
    spec = client.get("/openapi.json")
    assert spec.status_code == 200
    paths = spec.json()["paths"]
    for expected in ("/api/v1/auth/login", "/api/v1/conversations/{conversation_id}/audio-turns", "/api/v1/jobs/{job_id}",
                     "/api/v1/eval/runs", "/api/v1/mos/summary", "/api/v1/model-routes"):
        assert expected in paths, expected
