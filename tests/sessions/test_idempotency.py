"""Kiểm thử Idempotency-Key cho POST /sessions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db.models import IdempotencyKeyModel, SessionModel
from app.features.sessions import session_router
from app.main import app


def session_payload(venue_id: int, **overrides):
    return {
        "venue_id": venue_id,
        "title": "Kèo tối cầu lông",
        "notes": "Mang cầu riêng",
        "starts_at": "2030-11-05T12:00:00Z",
        "ends_at": "2030-11-05T14:00:00Z",
        "play_type": "DOUBLES",
        "fee_male_vnd": 60000,
        "fee_female_vnd": 40000,
        "min_level": "TB_MINUS",
        "max_level": "TB_PLUS",
        "gender_policy": "ANY",
    } | overrides


def count_sessions(db_session_factory) -> int:
    with db_session_factory() as db:
        return db.scalar(select(func.count()).select_from(SessionModel))


def test_same_key_and_body_replays_original_response_without_duplicates(
    client, auth_headers, game_data, db_session_factory
):
    before = count_sessions(db_session_factory)
    headers = auth_headers(game_data["host"]) | {"Idempotency-Key": "create-session-001"}
    payload = session_payload(game_data["venue"])

    first = client.post("/sessions", json=payload, headers=headers)
    assert first.status_code == 201, first.text

    second = client.post("/sessions", json=payload, headers=headers)
    assert second.status_code == 201, second.text
    assert second.json() == first.json()
    assert count_sessions(db_session_factory) == before + 1

    # Gửi lại cùng nội dung nhưng đổi múi giờ (+07:00) và khoảng trắng quanh key/title.
    equivalent_payload = session_payload(
        game_data["venue"],
        title="  Kèo tối cầu lông  ",
        starts_at="2030-11-05T19:00:00+07:00",
        ends_at="2030-11-05T21:00:00+07:00",
    )
    third = client.post(
        "/sessions",
        json=equivalent_payload,
        headers=auth_headers(game_data["host"]) | {"Idempotency-Key": "  create-session-001  "},
    )
    assert third.status_code == 201, third.text
    assert third.json() == first.json()
    assert count_sessions(db_session_factory) == before + 1


def test_same_key_with_different_body_returns_422_idempotency_key_reused(
    client, auth_headers, game_data, db_session_factory
):
    before = count_sessions(db_session_factory)
    headers = auth_headers(game_data["host"]) | {"Idempotency-Key": "reuse-conflict-001"}
    original = session_payload(game_data["venue"])

    first = client.post("/sessions", json=original, headers=headers)
    assert first.status_code == 201, first.text

    different = session_payload(game_data["venue"], title="Kèo khác nội dung")
    reused = client.post("/sessions", json=different, headers=headers)
    assert reused.status_code == 422
    error = reused.json()["error"]
    assert error["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert error["request_id"] == reused.headers["X-Request-ID"]
    assert count_sessions(db_session_factory) == before + 1

    # Bản gốc vẫn được giữ nguyên và phát lại bình thường khi gửi đúng body ban đầu.
    replay = client.post("/sessions", json=original, headers=headers)
    assert replay.status_code == 201
    assert replay.json() == first.json()


def test_same_key_is_isolated_per_user(client, auth_headers, game_data, db_session_factory):
    before = count_sessions(db_session_factory)
    payload = session_payload(game_data["venue"])

    first = client.post(
        "/sessions",
        json=payload,
        headers=auth_headers(game_data["host"]) | {"Idempotency-Key": "shared-key-name"},
    )
    second = client.post(
        "/sessions",
        json=payload,
        headers=auth_headers(game_data["other"]) | {"Idempotency-Key": "shared-key-name"},
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert first.json()["id"] != second.json()["id"]
    assert count_sessions(db_session_factory) == before + 2


def test_expired_key_after_24_hours_allows_new_session(
    client, auth_headers, game_data, db_session_factory, monkeypatch
):
    current_time = datetime(2030, 11, 1, 10, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        session_router,
        "SystemClock",
        lambda: SimpleNamespace(now=lambda: current_time),
    )
    headers = auth_headers(game_data["host"]) | {"Idempotency-Key": "expiring-key"}

    first_payload = session_payload(
        game_data["venue"],
        starts_at="2030-11-05T12:00:00Z",
        ends_at="2030-11-05T14:00:00Z",
    )
    first = client.post("/sessions", json=first_payload, headers=headers)
    assert first.status_code == 201, first.text

    # Sau đúng 24 giờ, key cũ hết hạn và được phép dùng lại với body mới.
    current_time = current_time + timedelta(hours=24)
    second_payload = session_payload(
        game_data["venue"],
        title="Kèo sau 24 giờ",
        starts_at="2030-11-06T12:00:00Z",
        ends_at="2030-11-06T14:00:00Z",
    )
    second = client.post("/sessions", json=second_payload, headers=headers)
    assert second.status_code == 201, second.text
    assert second.json()["id"] != first.json()["id"]
    assert second.json()["title"] == "Kèo sau 24 giờ"

    with db_session_factory() as db:
        keys = db.scalars(
            select(IdempotencyKeyModel).where(IdempotencyKeyModel.key == "expiring-key")
        ).all()
        assert len(keys) == 1
        assert keys[0].created_at == current_time
        assert keys[0].expires_at == current_time + timedelta(hours=24)


def test_failed_request_does_not_persist_idempotency_key(
    client, auth_headers, game_data, db_session_factory
):
    headers = auth_headers(game_data["host"]) | {"Idempotency-Key": "retry-after-404"}

    failed = client.post(
        "/sessions",
        json=session_payload(999999),
        headers=headers,
    )
    assert failed.status_code == 404

    with db_session_factory() as db:
        stored = db.scalar(
            select(IdempotencyKeyModel).where(IdempotencyKeyModel.key == "retry-after-404")
        )
        assert stored is None

    succeeded = client.post(
        "/sessions",
        json=session_payload(game_data["venue"]),
        headers=headers,
    )
    assert succeeded.status_code == 201, succeeded.text


@pytest.mark.parametrize("bad_key", ["", "   ", "k" * 256])
def test_invalid_idempotency_key_returns_422_validation_error(
    client, auth_headers, game_data, bad_key
):
    response = client.post(
        "/sessions",
        json=session_payload(game_data["venue"]),
        headers=auth_headers(game_data["host"]) | {"Idempotency-Key": bad_key},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_concurrent_requests_with_same_key_create_single_session(
    client, auth_headers, game_data, db_session_factory
):
    before = count_sessions(db_session_factory)
    headers = auth_headers(game_data["host"]) | {"Idempotency-Key": "concurrent-key-001"}
    payload = session_payload(game_data["venue"])
    gate = Barrier(2)

    def send_request():
        with TestClient(app, raise_server_exceptions=False) as local_client:
            gate.wait(timeout=3)
            return local_client.post("/sessions", json=payload, headers=headers)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(send_request) for _ in range(2)]
        responses = [future.result(timeout=10) for future in futures]

    assert [response.status_code for response in responses] == [201, 201]
    assert responses[0].json() == responses[1].json()
    assert count_sessions(db_session_factory) == before + 1


def test_expired_keys_of_other_users_are_purged(
    client, auth_headers, game_data, db_session_factory
):
    created = datetime(2020, 1, 1, tzinfo=timezone.utc)
    with db_session_factory() as db:
        db.add(
            IdempotencyKeyModel(
                key="old-key",
                user_id=game_data["other"],
                method="POST",
                path="/sessions",
                request_hash="0" * 64,
                response_status=201,
                response_body="{}",
                created_at=created,
            )
        )
        db.commit()

    response = client.post(
        "/sessions",
        json=session_payload(game_data["venue"]),
        headers=auth_headers(game_data["host"]) | {"Idempotency-Key": "new-key"},
    )
    assert response.status_code == 201, response.text
    with db_session_factory() as db:
        assert db.scalars(select(IdempotencyKeyModel.key)).all() == ["new-key"]


@pytest.mark.parametrize("field", ["title", "notes"])
def test_nul_character_returns_422(client, auth_headers, game_data, field):
    response = client.post(
        "/sessions",
        json=session_payload(game_data["venue"], **{field: "\x00"}),
        headers=auth_headers(game_data["host"]),
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
