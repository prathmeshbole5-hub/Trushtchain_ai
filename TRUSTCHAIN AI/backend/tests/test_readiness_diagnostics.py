import json
import logging
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.core.observability import redact_sensitive_text
from app.database.session import get_db
from app.main import app


class _FakePgOrigError(Exception):
    def __init__(self, msg: str, pgcode: str = "28P01") -> None:
        super().__init__(msg)
        self.pgcode = pgcode


def test_redact_sensitive_text_masks_database_uri_passwords():
    dsn = "postgresql+psycopg2://postgres.ref:Sup3rSecr3t!@aws-0-ap-southeast-2.pooler.supabase.com:5432/postgres?sslmode=require"
    redacted = redact_sensitive_text(f"Connection error on {dsn}")
    assert "Sup3rSecr3t!" not in redacted
    assert "postgres.ref:[REDACTED]@aws-0-ap-southeast-2.pooler.supabase.com" in redacted

    at_pw_dsn = "postgres://admin:p@ssword#1@db.example.com:5432/appdb"
    redacted_at = redact_sensitive_text(at_pw_dsn)
    assert "p@ssword#1" not in redacted_at
    assert "admin:[REDACTED]@db.example.com" in redacted_at

    bearer = redact_sensitive_text("Authorization: Bearer abc.def.ghi and password=mysecretpass")
    assert "abc.def.ghi" not in bearer
    assert "mysecretpass" not in bearer


def test_ready_database_success_on_isolated_db():
    with TestClient(app) as client:
        resp = client.get("/ready")
        assert resp.status_code == 200
        body = resp.json()
        assert body["ready"] is True
        assert body["database"] == "ok"


def test_ready_retries_once_on_transient_operational_error(caplog):
    stub_db = MagicMock()
    stub_db.bind.dialect.name = "postgresql"
    calls = {"n": 0}

    def _exec_side_effect(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OperationalError("SELECT 1", {}, Exception("server closed the connection unexpectedly"))
        return 1

    stub_db.execute.side_effect = _exec_side_effect

    def _override_db():
        yield stub_db

    app.dependency_overrides[get_db] = _override_db
    try:
        with caplog.at_level(logging.WARNING, logger="trustchain.observability"):
            with TestClient(app) as client:
                resp = client.get("/ready")
        assert resp.status_code == 200
        assert resp.json()["ready"] is True
        assert calls["n"] == 2
        stub_db.rollback.assert_called_once()
        stub_db.invalidate.assert_called_once()
        assert not any("readiness_database_error" in rec.message for rec in caplog.records)
    finally:
        app.dependency_overrides.clear()


def test_ready_logs_sanitized_diagnostics_and_hides_secrets_on_failure(caplog):
    secret_pw = "UltraSecretDbPw_99!"
    orig_exc = _FakePgOrigError(
        f"connection failed for postgresql+psycopg2://user:{secret_pw}@aws-0-ap-southeast-2.pooler.supabase.com:5432/postgres?sslmode=require "
        + ("x" * 300),
        pgcode="08006",
    )
    stub_db = MagicMock()
    stub_db.execute.side_effect = OperationalError("SELECT 1", {}, orig_exc)

    def _override_db():
        yield stub_db

    app.dependency_overrides[get_db] = _override_db
    try:
        with caplog.at_level(logging.WARNING, logger="trustchain.observability"):
            with TestClient(app) as client:
                resp = client.get("/ready")

        assert resp.status_code == 503
        assert resp.json() == {"detail": "Database unavailable"}
        assert secret_pw not in resp.text
        assert "08006" not in resp.text

        # Retry executed once (total 2 attempts)
        assert stub_db.execute.call_count == 2
        stub_db.rollback.assert_called_once()
        stub_db.invalidate.assert_called_once()

        diag_records = [r.message for r in caplog.records if "readiness_database_error" in r.message]
        assert len(diag_records) == 1
        logged = json.loads(diag_records[0])
        assert logged["event"] == "readiness_database_error"
        assert logged["error_type"] == "OperationalError"
        assert logged["orig_type"] == "_FakePgOrigError"
        assert logged["pgcode"] == "08006"
        assert secret_pw not in logged["reason"]
        assert "user:[REDACTED]@aws-0-ap-southeast-2.pooler.supabase.com" in logged["reason"]
        assert len(logged["reason"]) <= 240
    finally:
        app.dependency_overrides.clear()


def test_ready_does_not_retry_non_connection_exception(caplog):
    stub_db = MagicMock()
    stub_db.execute.side_effect = RuntimeError("unexpected query failure")

    def _override_db():
        yield stub_db

    app.dependency_overrides[get_db] = _override_db
    try:
        with caplog.at_level(logging.WARNING, logger="trustchain.observability"):
            with TestClient(app) as client:
                resp = client.get("/ready")

        assert resp.status_code == 503
        assert resp.json() == {"detail": "Database unavailable"}
        assert stub_db.execute.call_count == 1
        stub_db.rollback.assert_not_called()
        stub_db.invalidate.assert_not_called()

        diag_records = [r.message for r in caplog.records if "readiness_database_error" in r.message]
        assert len(diag_records) == 1
        logged = json.loads(diag_records[0])
        assert logged["event"] == "readiness_database_error"
        assert logged["error_type"] == "RuntimeError"
        assert logged["orig_type"] == "RuntimeError"
        assert logged["pgcode"] is None
    finally:
        app.dependency_overrides.clear()
