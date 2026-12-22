"""Browser integration must be opt-in and must not weaken JWT protection."""

import pytest
from fastapi.testclient import TestClient

from app.api.cors import load_cors_origins
from app.main import create_app

ORIGIN = "http://localhost:5173"
OTHER_ORIGIN = "https://untrusted.example"


def test_cors_origin_list_is_explicit_and_deduplicated(monkeypatch):
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", f" {ORIGIN}, https://frontend.example, {ORIGIN}")
    assert load_cors_origins() == (ORIGIN, "https://frontend.example")


@pytest.mark.parametrize(
    "value",
    [
        "*",
        "null",
        "https://*.example.com",
        "file://frontend",
        "https://frontend.example/",
        "https://frontend.example?query",
        "https://frontend.example#fragment",
        "https://user@frontend.example",
        "https://frontend.example:invalid",
        "https://frontend.example:65536",
    ],
)
def test_invalid_cors_origins_fail_closed(monkeypatch, value):
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", value)
    with pytest.raises(ValueError, match="explicit HTTP"):
        create_app()


def preflight(client, origin, method="POST"):
    return client.options(
        "/sessions",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "authorization,content-type,idempotency-key",
        },
    )


def test_cors_is_disabled_by_default(monkeypatch):
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "")
    with TestClient(create_app()) as client:
        assert "access-control-allow-origin" not in preflight(client, ORIGIN).headers
        assert (
            "access-control-allow-origin"
            not in client.get("/health", headers={"Origin": ORIGIN}).headers
        )


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_allowed_preflight_does_not_require_jwt(monkeypatch, method):
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", ORIGIN)
    with TestClient(create_app()) as client:
        response = preflight(client, ORIGIN, method)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert "authorization" in response.headers["access-control-allow-headers"].lower()
    assert "content-type" in response.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-credentials" not in response.headers


def test_untrusted_origin_and_unsupported_method_are_denied(monkeypatch):
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", ORIGIN)
    with TestClient(create_app()) as client:
        denied = preflight(client, OTHER_ORIGIN)
        wrong_method = preflight(client, ORIGIN, "PUT")
        ordinary = client.get("/health", headers={"Origin": OTHER_ORIGIN})
    assert denied.status_code == wrong_method.status_code == 400
    assert "access-control-allow-origin" not in denied.headers
    assert "access-control-allow-origin" not in ordinary.headers


def test_allowed_origin_receives_authentication_error_headers(monkeypatch):
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", ORIGIN)
    with TestClient(create_app()) as client:
        denied = client.post("/sessions", headers={"Origin": ORIGIN})
    assert denied.status_code == 401
    assert denied.headers["access-control-allow-origin"] == ORIGIN
    assert denied.headers["www-authenticate"] == "Bearer"
    assert denied.json()["error"]["request_id"] == denied.headers["x-request-id"]
    exposed = denied.headers["access-control-expose-headers"].lower()
    assert "x-request-id" in exposed
    assert "retry-after" in exposed
    assert "www-authenticate" in exposed
