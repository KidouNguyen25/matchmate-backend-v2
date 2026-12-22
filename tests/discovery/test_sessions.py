from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import event

from app.db.unit_of_work import SqlAlchemyUnitOfWork
from app.domain.enums import Gender, PlayType, SkillLevel, skill_to_rank
from app.domain.errors import DatabaseBusyError
from app.features.discovery.contracts import SessionFilter
from app.features.discovery.repository import SqlAlchemyDiscoveryRepository
from app.features.discovery.router import to_session_filter
from app.features.discovery.schemas import SessionQuery


def _first(enum_cls):
    return next(iter(enum_cls))


def test_session_query_defaults():
    query = SessionQuery()

    assert query.limit == 20
    assert query.offset == 0
    assert query.only_available is True
    assert query.host_me is False


@pytest.mark.parametrize(
    "payload",
    [
        {"venue_id": 0},
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"max_fee_vnd": -1},
        {"available_from": "2026-11-01T10:00:00Z"},
        {"available_to": "2026-11-01T12:00:00Z"},
        {"unknown_filter": True},
    ],
)
def test_session_query_rejects_invalid_values(payload):
    with pytest.raises(ValidationError):
        SessionQuery(**payload)


def test_session_query_rejects_reversed_or_equal_time_window():
    start = datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)

    with pytest.raises(ValidationError):
        SessionQuery(
            available_from=start,
            available_to=start,
        )

    with pytest.raises(ValidationError):
        SessionQuery(
            available_from=start + timedelta(hours=2),
            available_to=start,
        )


def test_session_query_accepts_complete_time_window():
    start = datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)
    query = SessionQuery(
        available_from=start,
        available_to=start + timedelta(hours=2),
    )

    assert query.available_from is not None
    assert query.available_to is not None
    assert query.available_from < query.available_to


def test_to_session_filter_maps_fields_and_host_id():
    skill = _first(SkillLevel)
    gender = _first(Gender)
    play_type = _first(PlayType)
    query = SessionQuery(
        district_code="Q1",
        venue_id=3,
        play_type=play_type,
        skill_level=skill,
        gender=gender,
        max_fee_vnd=50000,
        only_available=False,
        host_me=True,
        limit=10,
        offset=5,
    )

    result = to_session_filter(query, viewer_id=42)

    assert isinstance(result, SessionFilter)
    assert result.district_code == "Q1"
    assert result.venue_id == 3
    assert result.play_type == play_type
    assert result.skill_level == skill_to_rank(skill)
    assert result.gender == gender
    assert result.max_fee_vnd == 50000
    assert result.only_available is False
    assert result.host_me is True
    assert result.host_user_id == 42
    assert (result.limit, result.offset) == (10, 5)
    assert result.now.tzinfo is not None


def test_to_session_filter_does_not_set_host_id_when_host_me_is_false():
    query = SessionQuery(host_me=False)

    result = to_session_filter(query, viewer_id=42)

    assert result.host_user_id is None
    assert result.host_me is False


def test_to_session_filter_allows_missing_viewer_id_when_host_me_is_false():
    query = SessionQuery(host_me=False)

    result = to_session_filter(query, viewer_id=None)

    assert result.host_user_id is None


def _run_find_sessions_capturing_sql(db_engine, db_session_factory, filt: SessionFilter):
    statements: list[str] = []

    def _capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db_engine, "before_cursor_execute", _capture)
    try:
        uow = SqlAlchemyUnitOfWork(db_session_factory, DatabaseBusyError)
        repo = SqlAlchemyDiscoveryRepository(uow)
        with uow.read():
            page = repo.find_sessions(filt)
    finally:
        event.remove(db_engine, "before_cursor_execute", _capture)

    return page, statements


def test_find_sessions_selects_only_four_host_columns_and_skips_users_join_in_count(
    db_engine, db_session_factory, game_data
):
    now = datetime(2030, 11, 1, 10, tzinfo=timezone.utc)
    filt = SessionFilter(now=now, district_code="CAU_GIAY")

    page, statements = _run_find_sessions_capturing_sql(db_engine, db_session_factory, filt)

    assert page.total == 2
    assert len(page.items) == 2
    host = page.items[0].host
    assert host.id == game_data["host"]
    assert host.display_name == "host"
    assert host.skill_level == 9
    assert host.gender == Gender.MALE

    count_queries = [s for s in statements if s.lstrip().lower().startswith("select count(")]
    row_queries = [s for s in statements if "order by" in s.lower()]
    assert len(count_queries) == 1
    assert len(row_queries) == 1

    count_sql = count_queries[0].lower()
    assert "users" not in count_sql
    assert "from (" not in count_sql
    assert "venues" in count_sql

    row_sql = row_queries[0].lower()
    for col in ("users.id", "users.display_name", "users.skill_level", "users.gender"):
        assert col in row_sql
    for col in ("users.email", "users.password_hash", "users.created_at", "users.updated_at"):
        assert col not in row_sql


def test_find_sessions_host_me_count_skips_unnecessary_joins_and_respects_district_filter(
    db_engine, db_session_factory, game_data
):
    now = datetime(2030, 11, 1, 10, tzinfo=timezone.utc)
    base_filt = SessionFilter(
        now=now,
        host_me=True,
        host_user_id=game_data["host"],
        only_listable=False,
        only_available=False,
    )

    page, statements = _run_find_sessions_capturing_sql(db_engine, db_session_factory, base_filt)
    assert page.total == 2
    assert len(page.items) == 2
    count_sql = next(
        s for s in statements if s.lstrip().lower().startswith("select count(")
    ).lower()
    assert "users" not in count_sql
    assert "venues" not in count_sql

    matched_filt = SessionFilter(
        now=now,
        host_me=True,
        host_user_id=game_data["host"],
        only_listable=False,
        only_available=False,
        district_code="CAU_GIAY",
    )
    matched_page, matched_statements = _run_find_sessions_capturing_sql(
        db_engine, db_session_factory, matched_filt
    )
    assert matched_page.total == 2
    assert len(matched_page.items) == 2
    matched_count_sql = next(
        s for s in matched_statements if s.lstrip().lower().startswith("select count(")
    ).lower()
    assert "venues" in matched_count_sql
    assert "users" not in matched_count_sql

    empty_filt = SessionFilter(
        now=now,
        host_me=True,
        host_user_id=game_data["host"],
        only_listable=False,
        only_available=False,
        district_code="DONG_DA",
    )
    empty_page, _ = _run_find_sessions_capturing_sql(db_engine, db_session_factory, empty_filt)
    assert empty_page.total == 0
    assert empty_page.items == []
