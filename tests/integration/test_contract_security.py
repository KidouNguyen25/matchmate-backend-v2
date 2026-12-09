"""Workstream A: contract and authentication regression at the HTTP boundary."""

import json
import time
from pathlib import Path

import jwt
import pytest

from tests.conftest import TEST_SECRET


@pytest.mark.parametrize(
    "method,path",
    [
        ("POST", "/sessions"),
        ("GET", "/sessions/1"),
        ("DELETE", "/sessions/1"),
        ("POST", "/participations"),
        ("POST", "/participations/1/decision"),
        ("DELETE", "/participations/1"),
        ("POST", "/matching/requests"),
        ("GET", "/sessions?host_me=true"),
    ],
)
def test_all_protected_operations_reject_missing_token(client, method, path):
    response = client.request(method, path)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    error = response.json()["error"]
    assert error["code"] == "UNAUTHORIZED"
    assert error["request_id"] == response.headers["X-Request-ID"]


@pytest.mark.parametrize("claim,value", [("iat", []), ("exp", {}), ("iat", True)])
def test_signed_token_with_invalid_numeric_claim_is_unauthorized(client, claim, value):
    now = int(time.time())
    claims = {"sub": "1", "iat": now - 10, "exp": now + 3600}
    claims[claim] = value
    token = jwt.encode(claims, TEST_SECRET, algorithm="HS256")
    response = client.get("/sessions/1", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"
    assert token not in response.text


def test_non_owner_cannot_withdraw_participation(client, auth_headers, game_data):
    player = auth_headers(game_data["player"])
    other = auth_headers(game_data["other"])
    created = client.post(
        "/participations", json={"session_id": game_data["first"]}, headers=player
    )
    assert created.status_code == 201
    path = f"/participations/{created.json()['id']}"
    denied = client.delete(path, headers=other)
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "FORBIDDEN"
    withdrawn = client.delete(path, headers=player)
    assert withdrawn.status_code == 200
    assert withdrawn.json()["status"] == "CANCELLED"


def test_validation_does_not_echo_password(client):
    secret = "s3cr3t!"
    result = client.post(
        "/auth/register",
        json={"email": "test@example.com", "password": secret},
    )
    assert result.status_code == 422
    assert result.json()["error"]["code"] == "VALIDATION_ERROR"
    assert secret not in result.text


def test_runtime_openapi_matches_versioned_contract(client):
    runtime = client.get("/openapi.json")
    assert runtime.status_code == 200
    assert client.get("/docs").status_code == 200
    assert client.get("/health").json() == {"status": "ok"}
    static = json.loads(Path("docs/openapi.json").read_text(encoding="utf-8"))
    actual = runtime.json()
    assert actual["paths"] == static["paths"]
    assert actual["components"] == static["components"]
    assert actual["info"] == static["info"]
