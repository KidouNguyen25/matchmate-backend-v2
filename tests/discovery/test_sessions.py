from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import case, event, func, select
from sqlalchemy.orm import aliased

from app.db.models import ParticipationModel, SessionModel, UserModel, VenueModel
from app.db.unit_of_work import SqlAlchemyUnitOfWork
from app.domain.enums import Gender, PlayType, SkillLevel, skill_to_rank
from app.domain.errors import DatabaseBusyError
from app.features.discovery.contracts import Page, SessionFilter, SessionRecord
from app.features.discovery.repository import (
    CAPACITY,
    SqlAlchemyDiscoveryRepository,
    to_player_summary,
    to_session_record,
)
from app.features.discovery.router import to_session_filter, to_session_response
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


@pytest.fixture
def session_search_dataset(db_session_factory):
    now = datetime(2030, 11, 1, 10, 0, tzinfo=timezone.utc)
    with db_session_factory() as session:
        host_male = UserModel(
            email="host_male@example.com",
            password_hash="test-only",
            display_name="Host Male",
            skill_level=9,
            gender="MALE",
            created_at=now,
            updated_at=now,
        )
        host_female = UserModel(
            email="host_female@example.com",
            password_hash="test-only",
            display_name="Host Female",
            skill_level=12,
            gender="FEMALE",
            created_at=now,
            updated_at=now,
        )
        extra_player = UserModel(
            email="extra_player@example.com",
            password_hash="test-only",
            display_name="Extra Player",
            skill_level=8,
            gender="FEMALE",
            created_at=now,
            updated_at=now,
        )
        venue_cg_active = VenueModel(
            name="CG Active",
            address="1 Cau Giay",
            district_code="CAU_GIAY",
            is_active=True,
        )
        venue_dd_active = VenueModel(
            name="DD Active",
            address="2 Dong Da",
            district_code="DONG_DA",
            is_active=True,
        )
        venue_cg_inactive = VenueModel(
            name="CG Inactive",
            address="3 Cau Giay",
            district_code="CAU_GIAY",
            is_active=False,
        )
        session.add_all(
            [
                host_male,
                host_female,
                extra_player,
                venue_cg_active,
                venue_dd_active,
                venue_cg_inactive,
            ]
        )
        session.flush()

        s1 = SessionModel(
            host_user_id=host_male.id,
            venue_id=venue_cg_active.id,
            title="S1 CG Doubles Open",
            notes="",
            starts_at=now + timedelta(hours=2),
            ends_at=now + timedelta(hours=4),
            play_type="DOUBLES",
            fee_male_vnd=60000,
            fee_female_vnd=40000,
            min_level=8,
            max_level=10,
            gender_policy="ANY",
            status="OPEN",
            created_at=now,
        )
        s2 = SessionModel(
            host_user_id=host_male.id,
            venue_id=venue_cg_active.id,
            title="S2 CG Singles Full Male",
            notes="",
            starts_at=now + timedelta(hours=2),
            ends_at=now + timedelta(hours=4),
            play_type="SINGLES",
            fee_male_vnd=50000,
            fee_female_vnd=50000,
            min_level=7,
            max_level=9,
            gender_policy="MALE_ONLY",
            status="OPEN",
            created_at=now,
        )
        s3 = SessionModel(
            host_user_id=host_female.id,
            venue_id=venue_dd_active.id,
            title="S3 DD Singles Female",
            notes="",
            starts_at=now + timedelta(hours=5),
            ends_at=now + timedelta(hours=7),
            play_type="SINGLES",
            fee_male_vnd=80000,
            fee_female_vnd=35000,
            min_level=10,
            max_level=14,
            gender_policy="FEMALE_ONLY",
            status="OPEN",
            created_at=now,
        )
        s4 = SessionModel(
            host_user_id=host_male.id,
            venue_id=venue_dd_active.id,
            title="S4 DD Doubles Cheap Male",
            notes="",
            starts_at=now + timedelta(hours=8),
            ends_at=now + timedelta(hours=10),
            play_type="DOUBLES",
            fee_male_vnd=30000,
            fee_female_vnd=90000,
            min_level=5,
            max_level=12,
            gender_policy="ANY",
            status="OPEN",
            created_at=now,
        )
        s5 = SessionModel(
            host_user_id=host_male.id,
            venue_id=venue_cg_inactive.id,
            title="S5 CG Inactive Venue",
            notes="",
            starts_at=now + timedelta(hours=3),
            ends_at=now + timedelta(hours=5),
            play_type="DOUBLES",
            fee_male_vnd=40000,
            fee_female_vnd=40000,
            min_level=6,
            max_level=12,
            gender_policy="ANY",
            status="OPEN",
            created_at=now,
        )
        s6 = SessionModel(
            host_user_id=host_male.id,
            venue_id=venue_cg_active.id,
            title="S6 CG Cancelled",
            notes="",
            starts_at=now + timedelta(hours=6),
            ends_at=now + timedelta(hours=8),
            play_type="DOUBLES",
            fee_male_vnd=40000,
            fee_female_vnd=40000,
            min_level=6,
            max_level=12,
            gender_policy="ANY",
            status="CANCELLED",
            created_at=now - timedelta(hours=2),
            cancelled_at=now - timedelta(hours=1),
        )
        s7 = SessionModel(
            host_user_id=host_male.id,
            venue_id=venue_cg_active.id,
            title="S7 CG Already Started",
            notes="",
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=1),
            play_type="SINGLES",
            fee_male_vnd=40000,
            fee_female_vnd=40000,
            min_level=6,
            max_level=12,
            gender_policy="ANY",
            status="OPEN",
            created_at=now - timedelta(hours=2),
        )
        s8 = SessionModel(
            host_user_id=host_female.id,
            venue_id=venue_cg_active.id,
            title="S8 CG Doubles History",
            notes="",
            starts_at=now + timedelta(hours=1),
            ends_at=now + timedelta(hours=3),
            play_type="DOUBLES",
            fee_male_vnd=45000,
            fee_female_vnd=45000,
            min_level=8,
            max_level=11,
            gender_policy="ANY",
            status="OPEN",
            created_at=now,
        )
        session.add_all([s1, s2, s3, s4, s5, s6, s7, s8])
        session.flush()

        def _part(user_id, session_id, status, gender, fee, *, decided=None, cancelled=None):
            return ParticipationModel(
                user_id=user_id,
                session_id=session_id,
                status=status,
                gender_at_join=gender,
                quoted_fee_vnd=fee,
                created_at=now,
                decided_at=decided,
                cancelled_at=cancelled,
            )

        session.add_all(
            [
                _part(host_male.id, s1.id, "ACCEPTED", "MALE", 60000, decided=now),
                _part(extra_player.id, s1.id, "PENDING", "FEMALE", 40000),
                _part(host_male.id, s2.id, "ACCEPTED", "MALE", 50000, decided=now),
                _part(extra_player.id, s2.id, "ACCEPTED", "FEMALE", 50000, decided=now),
                _part(host_female.id, s3.id, "ACCEPTED", "FEMALE", 35000, decided=now),
                _part(host_male.id, s4.id, "ACCEPTED", "MALE", 30000, decided=now),
                _part(host_male.id, s5.id, "ACCEPTED", "MALE", 40000, decided=now),
                _part(host_male.id, s6.id, "CANCELLED", "MALE", 40000, cancelled=now),
                _part(host_male.id, s7.id, "ACCEPTED", "MALE", 40000, decided=now),
                _part(host_female.id, s8.id, "ACCEPTED", "FEMALE", 45000, decided=now),
                _part(extra_player.id, s8.id, "REJECTED", "FEMALE", 45000, decided=now),
                _part(extra_player.id, s8.id, "CANCELLED", "FEMALE", 45000, cancelled=now),
            ]
        )
        session.commit()

        return {
            "now": now,
            "host_male": host_male.id,
            "host_female": host_female.id,
            "venue_cg_active": venue_cg_active.id,
            "venue_dd_active": venue_dd_active.id,
            "venue_cg_inactive": venue_cg_inactive.id,
        }


def _legacy_find_sessions(session, filt: SessionFilter) -> Page[SessionRecord]:
    """Truy vấn tham chiếu trước KTPM-114 để đối chiếu kết quả."""
    if filt.host_me and filt.host_user_id is None:
        return Page(items=[], total=0, limit=filt.limit, offset=filt.offset)

    host = aliased(UserModel)
    accepted_count = (
        select(func.count())
        .where(
            ParticipationModel.session_id == SessionModel.id,
            ParticipationModel.status == "ACCEPTED",
        )
        .correlate(SessionModel)
        .scalar_subquery()
    )
    capacity = case(
        (SessionModel.play_type == PlayType.SINGLES.value, CAPACITY[PlayType.SINGLES]),
        else_=CAPACITY[PlayType.DOUBLES],
    )
    base = (
        select(
            SessionModel,
            VenueModel,
            host,
            accepted_count.label("accepted_count"),
        )
        .join(VenueModel, VenueModel.id == SessionModel.venue_id)
        .join(host, host.id == SessionModel.host_user_id)
    )

    conds = []
    if filt.only_listable:
        conds.extend(
            [
                SessionModel.status == "OPEN",
                SessionModel.starts_at > filt.now,
                VenueModel.is_active.is_(True),
            ]
        )
    if filt.host_user_id is not None:
        conds.append(SessionModel.host_user_id == filt.host_user_id)
    if filt.district_code:
        conds.append(VenueModel.district_code == filt.district_code)
    if filt.venue_id is not None:
        conds.append(SessionModel.venue_id == filt.venue_id)
    if filt.play_type is not None:
        conds.append(SessionModel.play_type == filt.play_type.value)
    if filt.available_from is not None:
        conds.append(SessionModel.starts_at >= filt.available_from)
    if filt.available_to is not None:
        conds.append(SessionModel.ends_at <= filt.available_to)
    if filt.skill_level is not None:
        conds.extend(
            [
                SessionModel.min_level <= filt.skill_level,
                SessionModel.max_level >= filt.skill_level,
            ]
        )
    if filt.gender is not None:
        if filt.gender == Gender.MALE:
            conds.append(SessionModel.gender_policy.in_(["ANY", "MALE_ONLY"]))
        elif filt.gender == Gender.FEMALE:
            conds.append(SessionModel.gender_policy.in_(["ANY", "FEMALE_ONLY"]))
        elif filt.gender == Gender.UNSPECIFIED:
            conds.append(SessionModel.gender_policy == "ANY")
    if filt.max_fee_vnd is not None:
        if filt.gender == Gender.MALE:
            conds.append(SessionModel.fee_male_vnd <= filt.max_fee_vnd)
        elif filt.gender == Gender.FEMALE:
            conds.append(SessionModel.fee_female_vnd <= filt.max_fee_vnd)
        else:
            conds.extend(
                [
                    SessionModel.fee_male_vnd <= filt.max_fee_vnd,
                    SessionModel.fee_female_vnd <= filt.max_fee_vnd,
                ]
            )
    if filt.only_available:
        conds.append(accepted_count < capacity)

    filtered = base.where(*conds).subquery()
    total = session.scalar(select(func.count()).select_from(filtered)) or 0
    rows = session.execute(
        base.where(*conds)
        .order_by(SessionModel.starts_at, SessionModel.id)
        .limit(filt.limit)
        .offset(filt.offset)
    ).all()

    items = [
        to_session_record(
            session_m=session_m,
            venue_m=venue_m,
            host=to_player_summary(host_m),
            accepted_count=count,
            now=filt.now,
        )
        for session_m, venue_m, host_m, count in rows
    ]
    return Page(items=items, total=total, limit=filt.limit, offset=filt.offset)


@pytest.mark.parametrize(
    ("build_filter", "expect_non_empty"),
    [
        (lambda ds: SessionFilter(now=ds["now"]), True),
        (lambda ds: SessionFilter(now=ds["now"], only_available=False), True),
        (lambda ds: SessionFilter(now=ds["now"], district_code="CAU_GIAY"), True),
        (lambda ds: SessionFilter(now=ds["now"], district_code="DONG_DA"), True),
        (lambda ds: SessionFilter(now=ds["now"], venue_id=ds["venue_cg_active"]), True),
        (lambda ds: SessionFilter(now=ds["now"], venue_id=ds["venue_cg_inactive"]), False),
        (
            lambda ds: SessionFilter(
                now=ds["now"], play_type=PlayType.SINGLES, only_available=False
            ),
            True,
        ),
        (lambda ds: SessionFilter(now=ds["now"], play_type=PlayType.DOUBLES), True),
        (
            lambda ds: SessionFilter(
                now=ds["now"],
                available_from=ds["now"] + timedelta(hours=2),
                available_to=ds["now"] + timedelta(hours=7),
            ),
            True,
        ),
        (lambda ds: SessionFilter(now=ds["now"], skill_level=9), True),
        (lambda ds: SessionFilter(now=ds["now"], gender=Gender.MALE), True),
        (lambda ds: SessionFilter(now=ds["now"], gender=Gender.FEMALE), True),
        (lambda ds: SessionFilter(now=ds["now"], gender=Gender.UNSPECIFIED), True),
        (lambda ds: SessionFilter(now=ds["now"], max_fee_vnd=50000), True),
        (lambda ds: SessionFilter(now=ds["now"], gender=Gender.MALE, max_fee_vnd=40000), True),
        (lambda ds: SessionFilter(now=ds["now"], gender=Gender.FEMALE, max_fee_vnd=40000), True),
        (
            lambda ds: SessionFilter(
                now=ds["now"],
                host_me=True,
                host_user_id=ds["host_male"],
                only_listable=False,
                only_available=False,
            ),
            True,
        ),
        (
            lambda ds: SessionFilter(
                now=ds["now"],
                host_me=True,
                host_user_id=ds["host_male"],
                only_listable=False,
                only_available=False,
                district_code="CAU_GIAY",
                play_type=PlayType.DOUBLES,
            ),
            True,
        ),
        (lambda ds: SessionFilter(now=ds["now"], host_me=True, host_user_id=None), False),
        (
            lambda ds: SessionFilter(
                now=ds["now"],
                district_code="CAU_GIAY",
                play_type=PlayType.DOUBLES,
                skill_level=9,
                gender=Gender.FEMALE,
                max_fee_vnd=50000,
                available_from=ds["now"] + timedelta(hours=1),
                available_to=ds["now"] + timedelta(hours=5),
            ),
            True,
        ),
        (lambda ds: SessionFilter(now=ds["now"], only_available=False, limit=2, offset=0), True),
        (lambda ds: SessionFilter(now=ds["now"], only_available=False, limit=2, offset=2), True),
        (lambda ds: SessionFilter(now=ds["now"], only_available=False, limit=2, offset=50), True),
        (lambda ds: SessionFilter(now=ds["now"], district_code="HOAN_KIEM"), False),
    ],
    ids=[
        "default_public",
        "public_include_full",
        "district_cau_giay",
        "district_dong_da",
        "venue_active",
        "venue_inactive_public",
        "play_type_singles_include_full",
        "play_type_doubles",
        "time_window",
        "skill_level_tb",
        "gender_male",
        "gender_female",
        "gender_unspecified",
        "max_fee_without_gender",
        "max_fee_with_male",
        "max_fee_with_female",
        "host_me_all",
        "host_me_with_district_and_play_type",
        "host_me_missing_user_id",
        "combined_multi_filter",
        "pagination_page_1",
        "pagination_page_2",
        "pagination_past_end",
        "no_matching_district",
    ],
)
def test_new_find_sessions_matches_legacy_query_across_filter_combinations(
    db_session_factory, session_search_dataset, build_filter, expect_non_empty
):
    filt = build_filter(session_search_dataset)
    uow = SqlAlchemyUnitOfWork(db_session_factory, DatabaseBusyError)
    repo = SqlAlchemyDiscoveryRepository(uow)

    with uow.read():
        new_page = repo.find_sessions(filt)
        legacy_page = _legacy_find_sessions(uow.session, filt)

    assert (new_page.total > 0) is expect_non_empty
    assert new_page == legacy_page
    assert [to_session_response(item).model_dump(mode="json") for item in new_page.items] == [
        to_session_response(item).model_dump(mode="json") for item in legacy_page.items
    ]
