import sqlite3
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import Engine, inspect, select
from sqlalchemy.exc import IntegrityError

from app.db.base import Base
from app.db.models import (
    IDEMPOTENCY_KEY_TTL,
    IdempotencyKeyModel,
    MatchingRequestModel,
    ParticipationModel,
    SessionModel,
    UserModel,
    VenueModel,
)
from app.db.session import create_db_engine, create_session_factory


@pytest.fixture
def db_engine(tmp_path: Path) -> Iterator[Engine]:
    """Tạo DB riêng cho mỗi test, không dùng DB local."""
    engine = create_db_engine(f"sqlite:///{tmp_path / 'models.db'}")
    try:
        Base.metadata.create_all(engine)
        yield engine
    finally:
        engine.dispose()


def test_creates_all_tables(db_engine: Engine) -> None:
    """Các model phải tạo được đủ sáu bảng trên SQLite."""
    tables = inspect(db_engine).get_table_names()

    assert set(tables) == {
        "users",
        "venues",
        "sessions",
        "participations",
        "matching_requests",
        "idempotency_keys",
    }


def test_venue_round_trip(db_engine: Engine) -> None:
    """Ghi sân rồi đọc bằng DB Session mới để kiểm dữ liệu đã commit."""
    factory = create_session_factory(db_engine)

    with factory() as session:
        venue = VenueModel(
            name="Sân demo 01",
            address="Địa điểm giả lập",
            district_code="CAU_GIAY",
        )
        session.add(venue)
        session.commit()
        venue_id = venue.id

    with factory() as session:
        saved = session.scalar(select(VenueModel).where(VenueModel.id == venue_id))

        assert saved is not None
        assert saved.name == "Sân demo 01"
        assert saved.district_code == "CAU_GIAY"
        assert saved.is_active is True

    # Schema mới chỉ tìm theo quận, không giữ các cột tọa độ.
    columns = {column["name"] for column in inspect(db_engine).get_columns("venues")}
    assert columns == {
        "id",
        "name",
        "address",
        "district_code",
        "is_active",
    }


@pytest.mark.parametrize(
    ("skill_level", "gender"),
    [
        (0, "MALE"),
        (20, "FEMALE"),
        (9, "INVALID"),
    ],
)
def test_rejects_invalid_profile(
    db_engine: Engine,
    skill_level: int,
    gender: str,
) -> None:
    """DB phải chặn rank hoặc giới tính ngoài tập giá trị cho phép."""
    factory = create_session_factory(db_engine)
    now = datetime.now(timezone.utc)

    with factory() as session:
        user = UserModel(
            email="test@example.com",
            password_hash="test-hash",
            display_name="Người chơi demo",
            skill_level=skill_level,
            gender=gender,
            created_at=now,
            updated_at=now,
        )
        session.add(user)

        with pytest.raises(IntegrityError) as caught:
            session.flush()

        # Kiểm đúng lỗi CHECK, tránh test pass vì một lỗi dữ liệu khác.
        assert caught.value.orig.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_CHECK
        session.rollback()


def test_rejects_participation_with_missing_references(
    db_engine: Engine,
) -> None:
    """Không tạo được lượt tham gia khi user và kèo chưa tồn tại."""
    factory = create_session_factory(db_engine)

    with factory() as session:
        participation = ParticipationModel(
            user_id=999,
            session_id=999,
            status="PENDING",
            gender_at_join="MALE",
            quoted_fee_vnd=60000,
            created_at=datetime.now(timezone.utc),
        )
        session.add(participation)

        with pytest.raises(IntegrityError) as caught:
            session.flush()

        assert caught.value.orig.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY
        session.rollback()


@pytest.fixture
def session_data(db_engine: Engine) -> tuple[int, int]:
    """Tạo kèo có host ACCEPTED và một player chưa tham gia."""
    factory = create_session_factory(db_engine)
    now = datetime.now(timezone.utc)

    with factory() as session:
        host = UserModel(
            email="host@example.com",
            password_hash="test-hash",
            display_name="Host demo",
            skill_level=9,
            gender="MALE",
            created_at=now,
            updated_at=now,
        )
        player = UserModel(
            email="player@example.com",
            password_hash="test-hash",
            display_name="Player demo",
            skill_level=9,
            gender="FEMALE",
            created_at=now,
            updated_at=now,
        )
        venue = VenueModel(
            name="Sân demo",
            address="Địa điểm giả lập",
            district_code="CAU_GIAY",
        )
        session.add_all([host, player, venue])
        # Lấy ID để tạo các bản ghi có khóa ngoại.
        session.flush()

        game = SessionModel(
            host_user_id=host.id,
            venue_id=venue.id,
            title="Kèo demo",
            starts_at=now + timedelta(days=1),
            ends_at=now + timedelta(days=1, hours=2),
            play_type="DOUBLES",
            fee_male_vnd=70000,
            fee_female_vnd=60000,
            min_level=8,
            max_level=10,
            created_at=now,
        )
        session.add(game)
        session.flush()

        session.add(
            ParticipationModel(
                user_id=host.id,
                session_id=game.id,
                status="ACCEPTED",
                gender_at_join="MALE",
                quoted_fee_vnd=70000,
                created_at=now,
                decided_at=now,
            )
        )
        session.commit()
        return player.id, game.id


@pytest.mark.parametrize("existing_status", ["PENDING", "ACCEPTED"])
def test_rejects_duplicate_active_participation(
    db_engine: Engine,
    session_data: tuple[int, int],
    existing_status: str,
) -> None:
    """PENDING và ACCEPTED đều chặn một lượt hoạt động mới."""
    player_id, game_id = session_data
    factory = create_session_factory(db_engine)
    now = datetime.now(timezone.utc)

    with factory() as session:
        session.add(
            ParticipationModel(
                user_id=player_id,
                session_id=game_id,
                status=existing_status,
                gender_at_join="FEMALE",
                quoted_fee_vnd=60000,
                created_at=now,
                decided_at=now if existing_status == "ACCEPTED" else None,
            )
        )
        session.commit()

        session.add(
            ParticipationModel(
                user_id=player_id,
                session_id=game_id,
                status="PENDING",
                gender_at_join="FEMALE",
                quoted_fee_vnd=60000,
                created_at=now,
            )
        )

        with pytest.raises(IntegrityError) as caught:
            session.flush()

        assert caught.value.orig.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE
        session.rollback()


@pytest.mark.parametrize("existing_status", ["ACTIVE", "CLOSED"])
def test_matching_request_active_uniqueness(
    db_engine: Engine,
    session_data: tuple[int, int],
    existing_status: str,
) -> None:
    """Chỉ nhu cầu ACTIVE chặn user tạo thêm nhu cầu ACTIVE khác."""
    player_id, game_id = session_data
    factory = create_session_factory(db_engine)
    now = datetime.now(timezone.utc)

    with factory() as session:
        game = session.get(SessionModel, game_id)
        assert game is not None

        # Hai nhu cầu dùng chung dữ liệu; khác trạng thái và thời điểm đóng.
        request_data = {
            "user_id": player_id,
            "venue_id": game.venue_id,
            "starts_at": game.starts_at,
            "ends_at": game.ends_at,
            "play_type": "DOUBLES",
            "proposed_fee_male_vnd": 70000,
            "proposed_fee_female_vnd": 60000,
            "budget_max_vnd": 80000,
            "gender_policy": "ANY",
            "created_at": now,
        }

        session.add(
            MatchingRequestModel(
                **request_data,
                status=existing_status,
                closed_reason="REPLACED" if existing_status == "CLOSED" else None,
                closed_at=now if existing_status == "CLOSED" else None,
            )
        )
        session.commit()

        session.add(MatchingRequestModel(**request_data, status="ACTIVE"))

        if existing_status == "ACTIVE":
            with pytest.raises(IntegrityError) as caught:
                session.flush()

            assert caught.value.orig.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE
            session.rollback()
        else:
            session.commit()

        # Đọc bằng Session mới để kiểm kết quả thực sự đã lưu.
    with factory() as session:
        requests = session.scalars(
            select(MatchingRequestModel).where(MatchingRequestModel.user_id == player_id)
        ).all()

        assert len(requests) == (1 if existing_status == "ACTIVE" else 2)
        assert sum(item.status == "ACTIVE" for item in requests) == 1


@pytest.mark.parametrize("old_status", ["REJECTED", "CANCELLED"])
def test_allows_rejoin_after_closed_participation(
    db_engine: Engine,
    session_data: tuple[int, int],
    old_status: str,
) -> None:
    """Lượt đã kết thúc không chặn đăng ký lại vào cùng kèo."""
    player_id, game_id = session_data
    factory = create_session_factory(db_engine)
    now = datetime.now(timezone.utc)

    with factory() as session:
        old = ParticipationModel(
            user_id=player_id,
            session_id=game_id,
            status=old_status,
            gender_at_join="FEMALE",
            quoted_fee_vnd=60000,
            created_at=now,
            decided_at=now if old_status == "REJECTED" else None,
            cancelled_at=now if old_status == "CANCELLED" else None,
        )
        session.add(old)
        session.commit()

        session.add(
            ParticipationModel(
                user_id=player_id,
                session_id=game_id,
                status="PENDING",
                gender_at_join="FEMALE",
                quoted_fee_vnd=60000,
                created_at=now,
            )
        )
        session.commit()

    with factory() as session:
        records = session.scalars(
            select(ParticipationModel).where(
                ParticipationModel.user_id == player_id,
                ParticipationModel.session_id == game_id,
            )
        ).all()

        assert len(records) == 2
        assert {record.status for record in records} == {old_status, "PENDING"}


def test_idempotency_key_round_trip_defaults_to_24h_expiry(
    db_engine: Engine,
    session_data: tuple[int, int],
) -> None:
    """Lưu key, hash body, response và tự đặt expires_at sau 24 giờ."""
    player_id, _ = session_data
    factory = create_session_factory(db_engine)
    now = datetime(2030, 11, 1, 10, 0, tzinfo=timezone.utc)
    body_hash = "a" * 64

    with factory() as session:
        record = IdempotencyKeyModel(
            key="idem-key-001",
            user_id=player_id,
            method="POST",
            path="/participations",
            request_hash=body_hash,
            response_status=201,
            response_body='{"id": 10, "status": "PENDING"}',
            created_at=now,
        )
        session.add(record)
        session.commit()
        record_id = record.id

    with factory() as session:
        saved = session.get(IdempotencyKeyModel, record_id)

        assert saved is not None
        assert saved.key == "idem-key-001"
        assert saved.user_id == player_id
        assert saved.method == "POST"
        assert saved.path == "/participations"
        assert saved.request_hash == body_hash
        assert saved.response_status == 201
        assert saved.response_body == '{"id": 10, "status": "PENDING"}'
        assert saved.created_at == now
        assert saved.expires_at == now + IDEMPOTENCY_KEY_TTL
        assert saved.expires_at - saved.created_at == timedelta(hours=24)

    inspector = inspect(db_engine)
    columns = {column["name"] for column in inspector.get_columns("idempotency_keys")}
    assert columns == {
        "id",
        "key",
        "user_id",
        "method",
        "path",
        "request_hash",
        "response_status",
        "response_body",
        "created_at",
        "expires_at",
    }
    index_names = {index["name"] for index in inspector.get_indexes("idempotency_keys")}
    assert {
        "uq_idempotency_keys_user_request",
        "uq_idempotency_keys_anon_request",
        "ix_idempotency_keys_expires_at",
    } <= index_names


def test_idempotency_key_uniqueness_per_scope(
    db_engine: Engine,
    session_data: tuple[int, int],
) -> None:
    """Chặn trùng key trong cùng (user_id, method, path), cho phép khác user hoặc khác path."""
    player_id, _ = session_data
    factory = create_session_factory(db_engine)
    now = datetime(2030, 11, 1, 10, 0, tzinfo=timezone.utc)
    base_data = {
        "key": "same-key",
        "method": "POST",
        "path": "/sessions",
        "request_hash": "b" * 64,
        "response_status": 201,
        "response_body": "{}",
        "created_at": now,
    }

    with factory() as session:
        session.add(IdempotencyKeyModel(**base_data, user_id=player_id))
        session.commit()

        # Trùng đúng (user_id, method, path, key) bị chặn.
        session.add(IdempotencyKeyModel(**base_data, user_id=player_id))
        with pytest.raises(IntegrityError) as caught:
            session.flush()
        assert caught.value.orig.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE
        session.rollback()

        # Khác path hoặc ẩn danh (user_id=None) đều hợp lệ.
        session.add(
            IdempotencyKeyModel(**(base_data | {"path": "/participations"}), user_id=player_id)
        )
        session.add(IdempotencyKeyModel(**base_data, user_id=None))
        session.commit()

        # Trùng key ẩn danh cùng (method, path) cũng bị chặn.
        session.add(IdempotencyKeyModel(**base_data, user_id=None))
        with pytest.raises(IntegrityError) as anon_caught:
            session.flush()
        assert anon_caught.value.orig.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE
        session.rollback()


@pytest.mark.parametrize(
    "overrides",
    [
        {"key": "   "},
        {"method": ""},
        {"path": " "},
        {"request_hash": "too-short"},
        {"response_status": 99},
        {"response_status": 600},
        {"expires_at": datetime(2030, 11, 1, 10, 0, tzinfo=timezone.utc)},
        {"expires_at": datetime(2030, 11, 1, 9, 59, tzinfo=timezone.utc)},
    ],
)
def test_idempotency_key_rejects_invalid_constraints(
    db_engine: Engine,
    overrides: dict[str, object],
) -> None:
    """DB chặn dữ liệu rỗng, hash sai độ dài, status ngoài 100..599, hoặc hết hạn không hợp lệ."""
    factory = create_session_factory(db_engine)
    now = datetime(2030, 11, 1, 10, 0, tzinfo=timezone.utc)
    payload = {
        "key": "valid-key",
        "user_id": None,
        "method": "POST",
        "path": "/sessions",
        "request_hash": "c" * 64,
        "response_status": 201,
        "response_body": "{}",
        "created_at": now,
    } | overrides

    with factory() as session:
        session.add(IdempotencyKeyModel(**payload))
        with pytest.raises(IntegrityError) as caught:
            session.flush()
        assert caught.value.orig.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_CHECK
        session.rollback()


def test_idempotency_key_rejects_missing_user_reference(db_engine: Engine) -> None:
    """user_id không tồn tại phải bị khóa ngoại chặn."""
    factory = create_session_factory(db_engine)
    now = datetime(2030, 11, 1, 10, 0, tzinfo=timezone.utc)

    with factory() as session:
        session.add(
            IdempotencyKeyModel(
                key="fk-check",
                user_id=999,
                method="POST",
                path="/sessions",
                request_hash="d" * 64,
                response_status=201,
                response_body="{}",
                created_at=now,
            )
        )
        with pytest.raises(IntegrityError) as caught:
            session.flush()
        assert caught.value.orig.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY
        session.rollback()


def test_sessions_indexes_are_used_by_query_plan(db_engine: Engine) -> None:
    """Bảng sessions có đủ index và EXPLAIN QUERY PLAN không SCAN hay TEMP B-TREE."""
    indexes = {
        index["name"]: index["column_names"] for index in inspect(db_engine).get_indexes("sessions")
    }
    assert indexes == {
        "ix_sessions_status_starts_at": ["status", "starts_at"],
        "ix_sessions_host_starts_at": ["host_user_id", "starts_at"],
        "ix_sessions_venue_status_starts_at": ["venue_id", "status", "starts_at"],
    }

    cases = [
        (
            "ix_sessions_status_starts_at",
            """
            EXPLAIN QUERY PLAN
            SELECT s.id FROM sessions s
            JOIN venues v ON v.id = s.venue_id
            JOIN users u ON u.id = s.host_user_id
            WHERE s.status = 'OPEN'
              AND s.starts_at > '2030-11-01T10:00:00.000000Z'
              AND v.is_active = 1
            ORDER BY s.starts_at, s.id
            LIMIT 20 OFFSET 0
            """,
        ),
        (
            "ix_sessions_host_starts_at",
            """
            EXPLAIN QUERY PLAN
            SELECT s.id FROM sessions s
            JOIN venues v ON v.id = s.venue_id
            JOIN users u ON u.id = s.host_user_id
            WHERE s.host_user_id = 1
            ORDER BY s.starts_at, s.id
            LIMIT 20 OFFSET 0
            """,
        ),
        (
            "ix_sessions_venue_status_starts_at",
            """
            EXPLAIN QUERY PLAN
            SELECT s.id FROM sessions s
            JOIN venues v ON v.id = s.venue_id
            JOIN users u ON u.id = s.host_user_id
            WHERE s.status = 'OPEN'
              AND s.starts_at > '2030-11-01T10:00:00.000000Z'
              AND v.is_active = 1
              AND s.venue_id = 1
            ORDER BY s.starts_at, s.id
            LIMIT 20 OFFSET 0
            """,
        ),
    ]

    with db_engine.connect() as connection:
        for expected_index, sql in cases:
            plan = [row[3] for row in connection.exec_driver_sql(sql).all()]
            plan_text = "\n".join(plan)
            assert expected_index in plan_text, plan_text
            assert "SCAN s" not in plan_text, plan_text
            assert "USE TEMP B-TREE FOR ORDER BY" not in plan_text, plan_text
