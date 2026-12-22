"""Smoke test cho app thật; mỗi feature kiểm contract route của mình."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app import main as app_main
from app.db.session import create_db_engine, create_session_factory
from app.main import REQUIRED_TABLES, app


def test_health() -> None:
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_live_does_not_touch_database(monkeypatch) -> None:
    def fail_if_called():
        raise AssertionError("Liveness probe không được chạm DB")

    monkeypatch.setattr(app_main, "_session_factory", fail_if_called)

    with TestClient(app) as client:
        for path in ("/health", "/health/live"):
            response = client.get(path)
            assert response.status_code == 200
            assert response.json() == {"status": "ok"}


def test_health_ready_returns_200_when_database_is_initialized(client) -> None:
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_ready_returns_503_on_empty_database_while_live_stays_200(
    tmp_path: Path, monkeypatch
) -> None:
    empty_engine = create_db_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    monkeypatch.setattr(app_main, "_session_factory", create_session_factory(empty_engine))

    try:
        with TestClient(app) as client:
            ready = client.get("/health/ready")
            live = client.get("/health/live")
            legacy = client.get("/health")

        assert ready.status_code == 503
        assert ready.headers["Retry-After"] == "1"
        error = ready.json()["error"]
        assert error["code"] == "SERVICE_UNAVAILABLE"
        assert error["request_id"] == ready.headers["X-Request-ID"]
        assert live.status_code == 200
        assert live.json() == {"status": "ok"}
        assert legacy.status_code == 200
        assert legacy.json() == {"status": "ok"}
    finally:
        empty_engine.dispose()


@pytest.mark.parametrize("missing_table", sorted(REQUIRED_TABLES))
def test_health_ready_returns_503_when_any_required_table_is_missing(
    client, db_engine, missing_table: str
) -> None:
    with db_engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys = OFF")
        connection.exec_driver_sql(f'DROP TABLE "{missing_table}"')

    ready = client.get("/health/ready")
    live = client.get("/health/live")

    assert ready.status_code == 503
    assert ready.headers["Retry-After"] == "1"
    assert ready.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert missing_table not in ready.text
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}


def test_health_ready_returns_503_on_database_error(client, monkeypatch) -> None:
    def broken_session_factory():
        raise OperationalError("SELECT 1", {}, Exception("disk I/O error"))

    monkeypatch.setattr(app_main, "_session_factory", broken_session_factory)

    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    error = response.json()["error"]
    assert error["code"] == "SERVICE_UNAVAILABLE"
    assert error["request_id"] == response.headers["X-Request-ID"]
    assert "disk I/O error" not in response.text
    assert "SELECT 1" not in response.text


def test_health_ready_returns_503_when_pool_exhausted_while_live_stays_200(
    client, db_engine, monkeypatch
) -> None:
    tight_engine = create_db_engine(
        db_engine.url.render_as_string(hide_password=False),
        pool_size=1,
        max_overflow=0,
        pool_timeout=0.05,
    )
    monkeypatch.setattr(app_main, "_session_factory", create_session_factory(tight_engine))

    try:
        with tight_engine.connect():
            ready = client.get("/health/ready")
            live = client.get("/health/live")
            legacy = client.get("/health")

        assert ready.status_code == 503
        assert ready.headers["Retry-After"] == "1"
        assert ready.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
        assert live.status_code == 200
        assert live.json() == {"status": "ok"}
        assert legacy.status_code == 200
        assert legacy.json() == {"status": "ok"}
    finally:
        tight_engine.dispose()


def test_documentation_available() -> None:
    with TestClient(app) as client:
        for path in ("/docs", "/redoc"):
            response = client.get(path)
            assert response.status_code == 200
            assert "text/html" in response.headers["content-type"]


def test_openapi_includes_implemented_routes() -> None:
    with TestClient(app) as client:
        response = client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    # Feature mới được thêm route mà không làm hỏng smoke test nền tảng.
    assert {
        "/health",
        "/health/live",
        "/health/ready",
        "/auth/register",
        "/auth/login",
        "/sessions",
    } <= set(schema["paths"])
    assert "get" in schema["paths"]["/health"]
    assert "get" in schema["paths"]["/health/live"]
    assert "get" in schema["paths"]["/health/ready"]
    assert "post" in schema["paths"]["/auth/register"]


def test_health_ready_returns_503_when_a_table_is_missing(client, db_engine) -> None:
    with db_engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE idempotency_keys")
    assert client.get("/health/ready").status_code == 503
    assert client.get("/health/live").status_code == 200
