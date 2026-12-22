import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from app.api.error_handlers import register_error_handlers
from app.domain.errors import DomainError
from app.features.sessions.session_contracts import SessionError


@pytest.mark.parametrize("error_type", [DomainError, SessionError])
@pytest.mark.parametrize(
    "code,status",
    [
        ("SESSION_NOT_FOUND", 404),
        ("FORBIDDEN", 403),
        ("ELIGIBILITY_MISMATCH", 409),
        ("INVALID_TIME_WINDOW", 422),
        ("UNAUTHORIZED", 401),
    ],
)
def test_both_error_types_use_the_same_contract(error_type, code, status):
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/test")
    def fail():
        raise error_type(code, "Thông báo test")

    with TestClient(app) as client:
        response = client.get("/test")
    assert response.status_code == status
    error = response.json()["error"]
    assert error["code"] == code and error["details"] == {}
    assert error["request_id"] == response.headers["X-Request-ID"]
    if status == 401:
        assert response.headers["WWW-Authenticate"] == "Bearer"


def test_unknown_error_does_not_expose_message_or_details():
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/test")
    def fail():
        raise DomainError("UNMAPPED", "SQL và params nội bộ", {"private": "test"})

    with TestClient(app) as client:
        response = client.get("/test")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "SQL" not in response.text and "private" not in response.text


def test_pool_timeout_error_returns_503_database_busy():
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/pool-busy")
    def fail():
        raise SQLAlchemyTimeoutError("QueuePool limit of size 1 overflow 0 reached")

    with TestClient(app) as client:
        response = client.get("/pool-busy")

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    error = response.json()["error"]
    assert error["code"] == "DATABASE_BUSY"
    assert error["request_id"] == response.headers["X-Request-ID"]
    assert "QueuePool" not in response.text


def test_internal_error_is_logged_with_request_id(caplog):
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/test")
    def fail():
        raise RuntimeError("chi tiết nội bộ")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/test")
    assert response.status_code == 500
    assert response.headers["X-Request-ID"] in caplog.text
    assert "RuntimeError" in caplog.text


def test_failed_login_is_logged_without_email(client, caplog):
    response = client.post(
        "/auth/login", json={"email": "nobody@example.com", "password": "wrong-password"}
    )
    assert response.status_code == 401
    assert response.headers["X-Request-ID"] in caplog.text
    assert "nobody@example.com" not in caplog.text
    assert "wrong-password" not in caplog.text
