import random
import time
from datetime import datetime, timedelta, timezone
from itertools import combinations

import pytest
from pydantic import ValidationError

from app.domain.enums import Gender, GenderPolicy, MatchingStatus, PlayType
from app.features.discovery.contracts import (
    MatchingCandidate,
    MatchingRequestRecord,
    PlayerSummary,
)
from app.features.discovery.router import to_matching_input
from app.features.discovery.schemas import CreateMatchingRequest
from app.features.discovery.service import find_group


def _first(enum_cls):
    return next(iter(enum_cls))


def _valid_payload():
    starts_at = datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)
    return {
        "venue_id": 1,
        "starts_at": starts_at,
        "ends_at": starts_at + timedelta(minutes=120),
        "play_type": _first(PlayType),
        "proposed_fee_male_vnd": 50000,
        "proposed_fee_female_vnd": 40000,
        "budget_max_vnd": 60000,
        "gender_policy": GenderPolicy.ANY,
    }


def test_create_matching_request_accepts_valid_payload():
    request = CreateMatchingRequest(**_valid_payload())

    assert request.venue_id == 1
    assert request.ends_at - request.starts_at == timedelta(minutes=120)


@pytest.mark.parametrize("duration_minutes", [59, 241])
def test_create_matching_request_rejects_duration_outside_range(duration_minutes):
    payload = _valid_payload()
    payload["ends_at"] = payload["starts_at"] + timedelta(minutes=duration_minutes)

    with pytest.raises(ValidationError):
        CreateMatchingRequest(**payload)


def test_create_matching_request_rejects_end_before_start():
    payload = _valid_payload()
    payload["ends_at"] = payload["starts_at"]

    with pytest.raises(ValidationError):
        CreateMatchingRequest(**payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("venue_id", 0),
        ("proposed_fee_male_vnd", -1),
        ("proposed_fee_female_vnd", -1),
        ("budget_max_vnd", -1),
    ],
)
def test_create_matching_request_rejects_invalid_positive_or_fee_values(field, value):
    payload = _valid_payload()
    payload[field] = value

    with pytest.raises(ValidationError):
        CreateMatchingRequest(**payload)


def test_to_matching_input_copies_request_fields():
    request = CreateMatchingRequest(**_valid_payload())

    result = to_matching_input(request)

    assert result.venue_id == request.venue_id
    assert result.starts_at == request.starts_at
    assert result.ends_at == request.ends_at
    assert result.play_type == request.play_type
    assert result.proposed_fee_male_vnd == request.proposed_fee_male_vnd
    assert result.proposed_fee_female_vnd == request.proposed_fee_female_vnd
    assert result.budget_max_vnd == request.budget_max_vnd
    assert result.gender_policy == request.gender_policy


_BASE_START = datetime(2030, 11, 2, 12, 0, tzinfo=timezone.utc)
_BASE_END = _BASE_START + timedelta(hours=2)
_BASE_CREATED = datetime(2030, 11, 1, 10, 0, tzinfo=timezone.utc)


def _make_pair(
    *,
    user_id: int,
    request_id: int,
    skill_level: int,
    gender: Gender,
    gender_policy: GenderPolicy = GenderPolicy.ANY,
    budget_max_vnd: int = 100000,
    play_type: PlayType = PlayType.DOUBLES,
    proposed_fee_male_vnd: int = 60000,
    proposed_fee_female_vnd: int = 40000,
    created_at: datetime = _BASE_CREATED,
) -> tuple[PlayerSummary, MatchingRequestRecord]:
    player = PlayerSummary(
        id=user_id,
        display_name=f"P{user_id}",
        skill_level=skill_level,
        gender=gender,
    )
    request = MatchingRequestRecord(
        id=request_id,
        user_id=user_id,
        venue_id=1,
        starts_at=_BASE_START,
        ends_at=_BASE_END,
        play_type=play_type,
        proposed_fee_male_vnd=proposed_fee_male_vnd,
        proposed_fee_female_vnd=proposed_fee_female_vnd,
        budget_max_vnd=budget_max_vnd,
        gender_policy=gender_policy,
        status=MatchingStatus.ACTIVE,
        closed_reason=None,
        created_at=created_at,
        closed_at=None,
    )
    return player, request


def _make_candidate(**kwargs) -> MatchingCandidate:
    player, request = _make_pair(**kwargs)
    return MatchingCandidate(request=request, player=player)


def _oracle_find_group_member_ids(
    caller: PlayerSummary,
    caller_request: MatchingRequestRecord,
    candidates: list[MatchingCandidate],
) -> list[int] | None:
    """Oracle độc lập bám theo docs/dac-ta.md, không gọi helper trong service."""
    need = 1 if caller_request.play_type == PlayType.SINGLES else 3
    ordered = sorted(candidates, key=lambda c: (c.request.created_at, c.request.id))

    for combo in combinations(ordered, need):
        group = [(caller, caller_request), *((c.player, c.request) for c in combo)]

        if any(p.gender not in (Gender.MALE, Gender.FEMALE) for p, _ in group):
            continue

        ranks = [p.skill_level for p, _ in group]
        if max(ranks) - min(ranks) > 2:
            continue

        policies_ok = True
        for _, req in group:
            for player, _ in group:
                if req.gender_policy == GenderPolicy.MALE_ONLY and player.gender != Gender.MALE:
                    policies_ok = False
                    break
                if req.gender_policy == GenderPolicy.FEMALE_ONLY and player.gender != Gender.FEMALE:
                    policies_ok = False
                    break
            if not policies_ok:
                break
        if not policies_ok:
            continue

        budgets_ok = True
        for player, req in group:
            fee = (
                caller_request.proposed_fee_male_vnd
                if player.gender == Gender.MALE
                else caller_request.proposed_fee_female_vnd
            )
            if fee > req.budget_max_vnd:
                budgets_ok = False
                break
        if not budgets_ok:
            continue

        return [p.id for p, _ in group]

    return None


def test_find_group_rejects_rank_spread_exceeding_two_among_candidates():
    caller, caller_req = _make_pair(
        user_id=1, request_id=100, skill_level=10, gender=Gender.MALE, play_type=PlayType.DOUBLES
    )
    c_low = _make_candidate(
        user_id=2,
        request_id=1,
        skill_level=8,
        gender=Gender.MALE,
        created_at=_BASE_CREATED + timedelta(seconds=1),
    )
    c_high = _make_candidate(
        user_id=3,
        request_id=2,
        skill_level=12,
        gender=Gender.MALE,
        created_at=_BASE_CREATED + timedelta(seconds=2),
    )
    c_mid = _make_candidate(
        user_id=4,
        request_id=3,
        skill_level=10,
        gender=Gender.MALE,
        created_at=_BASE_CREATED + timedelta(seconds=3),
    )

    assert find_group(caller, caller_req, [c_low, c_high, c_mid]) is None
    assert _oracle_find_group_member_ids(caller, caller_req, [c_low, c_high, c_mid]) is None

    c_nine = _make_candidate(
        user_id=5,
        request_id=4,
        skill_level=9,
        gender=Gender.MALE,
        created_at=_BASE_CREATED + timedelta(seconds=4),
    )
    candidates = [c_nine, c_mid, c_low, c_high]
    suggestion = find_group(caller, caller_req, candidates)
    expected = _oracle_find_group_member_ids(caller, caller_req, candidates)

    assert expected == [1, 2, 4, 5]
    assert suggestion is not None
    assert [m.id for m in suggestion.members] == expected


def test_find_group_picks_lexicographically_first_group_across_rank_windows_and_ties():
    caller, caller_req = _make_pair(
        user_id=1, request_id=200, skill_level=10, gender=Gender.FEMALE, play_type=PlayType.DOUBLES
    )
    t0 = _BASE_CREATED
    t1 = _BASE_CREATED + timedelta(seconds=10)
    # Ba ứng viên [10, 11, 12] có (created_at, id) sớm hơn nhóm [8, 9, 10] dù có tie timestamp.
    candidates = [
        _make_candidate(
            user_id=6, request_id=60, skill_level=8, gender=Gender.FEMALE, created_at=t1
        ),
        _make_candidate(
            user_id=4, request_id=30, skill_level=12, gender=Gender.FEMALE, created_at=t0
        ),
        _make_candidate(
            user_id=5, request_id=50, skill_level=9, gender=Gender.FEMALE, created_at=t1
        ),
        _make_candidate(
            user_id=3, request_id=20, skill_level=11, gender=Gender.FEMALE, created_at=t0
        ),
        _make_candidate(
            user_id=7, request_id=70, skill_level=10, gender=Gender.FEMALE, created_at=t1
        ),
        _make_candidate(
            user_id=2, request_id=10, skill_level=10, gender=Gender.FEMALE, created_at=t0
        ),
    ]

    expected = _oracle_find_group_member_ids(caller, caller_req, candidates)
    suggestion = find_group(caller, caller_req, candidates)

    assert expected == [1, 2, 3, 4]
    assert suggestion is not None
    assert [m.id for m in suggestion.members] == expected


def test_find_group_enforces_mutual_gender_policy_budget_boundary_and_unspecified_gender():
    caller, caller_req = _make_pair(
        user_id=1,
        request_id=300,
        skill_level=10,
        gender=Gender.MALE,
        gender_policy=GenderPolicy.ANY,
        budget_max_vnd=60000,
        play_type=PlayType.DOUBLES,
        proposed_fee_male_vnd=60000,
        proposed_fee_female_vnd=40000,
    )
    # Bị loại: UNSPECIFIED, budget thiếu đúng 1đ, hoặc MALE_ONLY xung đột với ứng viên FEMALE.
    candidates = [
        _make_candidate(
            user_id=2,
            request_id=1,
            skill_level=10,
            gender=Gender.UNSPECIFIED,
            budget_max_vnd=100000,
            created_at=_BASE_CREATED + timedelta(seconds=1),
        ),
        _make_candidate(
            user_id=3,
            request_id=2,
            skill_level=10,
            gender=Gender.MALE,
            gender_policy=GenderPolicy.MALE_ONLY,
            budget_max_vnd=60000,
            created_at=_BASE_CREATED + timedelta(seconds=2),
        ),
        _make_candidate(
            user_id=4,
            request_id=3,
            skill_level=10,
            gender=Gender.FEMALE,
            gender_policy=GenderPolicy.ANY,
            budget_max_vnd=39999,
            created_at=_BASE_CREATED + timedelta(seconds=3),
        ),
        _make_candidate(
            user_id=5,
            request_id=4,
            skill_level=10,
            gender=Gender.FEMALE,
            gender_policy=GenderPolicy.ANY,
            budget_max_vnd=40000,
            created_at=_BASE_CREATED + timedelta(seconds=4),
        ),
        _make_candidate(
            user_id=6,
            request_id=5,
            skill_level=10,
            gender=Gender.MALE,
            gender_policy=GenderPolicy.ANY,
            budget_max_vnd=60000,
            created_at=_BASE_CREATED + timedelta(seconds=5),
        ),
        _make_candidate(
            user_id=7,
            request_id=6,
            skill_level=10,
            gender=Gender.FEMALE,
            gender_policy=GenderPolicy.ANY,
            budget_max_vnd=40000,
            created_at=_BASE_CREATED + timedelta(seconds=6),
        ),
    ]

    expected = _oracle_find_group_member_ids(caller, caller_req, candidates)
    suggestion = find_group(caller, caller_req, candidates)

    assert expected == [1, 5, 6, 7]
    assert suggestion is not None
    assert [m.id for m in suggestion.members] == expected


def _generate_random_matching_case(
    rng: random.Random, regime: str
) -> tuple[PlayerSummary, MatchingRequestRecord, list[MatchingCandidate]]:
    play_type = PlayType.SINGLES if regime == "singles" else PlayType.DOUBLES
    fee_choices = (0, 25000, 35000, 45000, 60000, 80000)
    fee_male = rng.choice(fee_choices)
    fee_female = rng.choice(fee_choices)

    if regime == "adversarial":
        n_candidates = rng.randint(3, 18)
        caller_rank = rng.randint(3, 17)
        policy_weights = (0.70, 0.15, 0.15)
        timestamp_buckets = rng.randint(1, 4)
        unspecified_prob = 0.05
    elif regime == "singles":
        n_candidates = rng.randint(0, 20)
        caller_rank = rng.randint(1, 19)
        policy_weights = (0.60, 0.20, 0.20)
        timestamp_buckets = rng.randint(1, 8)
        unspecified_prob = 0.05
    else:
        n_candidates = rng.randint(0, 14)
        caller_rank = rng.randint(1, 19)
        policy_weights = (0.65, 0.175, 0.175)
        timestamp_buckets = rng.randint(1, 6)
        unspecified_prob = 0.04

    policies = (GenderPolicy.ANY, GenderPolicy.MALE_ONLY, GenderPolicy.FEMALE_ONLY)
    caller_gender = rng.choice((Gender.MALE, Gender.FEMALE))
    caller_fee = fee_male if caller_gender == Gender.MALE else fee_female

    if regime == "adversarial" and rng.random() < 0.10:
        # Thỉnh thoảng tạo caller không hợp lệ (vượt budget hoặc trái policy) để kiểm tra oracle.
        if rng.random() < 0.5:
            caller_budget = max(0, caller_fee - 1) if caller_fee > 0 else 0
            caller_policy = rng.choices(policies, weights=policy_weights, k=1)[0]
        else:
            caller_budget = caller_fee + rng.choice((0, 10000, 30000))
            caller_policy = (
                GenderPolicy.FEMALE_ONLY if caller_gender == Gender.MALE else GenderPolicy.MALE_ONLY
            )
    else:
        caller_policy = rng.choice(
            (
                GenderPolicy.ANY,
                GenderPolicy.MALE_ONLY
                if caller_gender == Gender.MALE
                else GenderPolicy.FEMALE_ONLY,
            )
        )
        caller_budget = caller_fee + rng.choice((0, 1, 10000, 40000))

    caller, caller_req = _make_pair(
        user_id=1,
        request_id=10000,
        skill_level=caller_rank,
        gender=caller_gender,
        gender_policy=caller_policy,
        budget_max_vnd=caller_budget,
        play_type=play_type,
        proposed_fee_male_vnd=fee_male,
        proposed_fee_female_vnd=fee_female,
        created_at=_BASE_CREATED,
    )

    use_clustered_ranks = regime == "adversarial" or rng.random() < 0.5
    request_ids = list(range(1, n_candidates + 1))
    rng.shuffle(request_ids)

    candidates: list[MatchingCandidate] = []
    for idx in range(n_candidates):
        user_id = idx + 2
        if use_clustered_ranks:
            rank = max(1, min(19, caller_rank + rng.randint(-3, 3)))
        else:
            rank = rng.randint(1, 19)

        if rng.random() < unspecified_prob:
            gender = Gender.UNSPECIFIED
        else:
            gender = rng.choice((Gender.MALE, Gender.FEMALE))

        policy = rng.choices(policies, weights=policy_weights, k=1)[0]
        base_fee = fee_male if gender == Gender.MALE else fee_female
        if regime == "adversarial":
            offset = rng.choice((-1, 0, 1, 10000, 20000))
            budget = max(0, base_fee + offset)
        elif rng.random() < 0.5:
            budget = max(0, base_fee + rng.choice((-10000, -1, 0, 1, 10000)))
        else:
            budget = base_fee + rng.randint(0, 40000)

        created_at = _BASE_CREATED + timedelta(seconds=rng.randint(0, timestamp_buckets - 1))
        candidates.append(
            _make_candidate(
                user_id=user_id,
                request_id=request_ids[idx],
                skill_level=rank,
                gender=gender,
                gender_policy=policy,
                budget_max_vnd=budget,
                play_type=play_type,
                proposed_fee_male_vnd=rng.choice(fee_choices),
                proposed_fee_female_vnd=rng.choice(fee_choices),
                created_at=created_at,
            )
        )

    rng.shuffle(candidates)
    return caller, caller_req, candidates


def test_find_group_matches_independent_oracle_over_3000_random_cases():
    rng = random.Random(20261222)
    regimes = [
        ("singles", 800),
        ("doubles_general", 1200),
        ("adversarial", 1200),
    ]
    counts: dict[tuple[PlayType, bool], int] = {
        (PlayType.SINGLES, True): 0,
        (PlayType.SINGLES, False): 0,
        (PlayType.DOUBLES, True): 0,
        (PlayType.DOUBLES, False): 0,
    }
    total_cases = 0

    for regime, num_cases in regimes:
        for case_idx in range(num_cases):
            caller, caller_req, candidates = _generate_random_matching_case(rng, regime)
            expected_ids = _oracle_find_group_member_ids(caller, caller_req, candidates)
            suggestion = find_group(caller, caller_req, list(candidates))

            counts[(caller_req.play_type, expected_ids is not None)] += 1
            total_cases += 1

            context = f"regime={regime}, case_idx={case_idx}"
            if expected_ids is None:
                assert suggestion is None, context
                continue

            assert suggestion is not None, context
            assert [member.id for member in suggestion.members] == expected_ids, context
            expected_capacity = 2 if caller_req.play_type == PlayType.SINGLES else 4
            assert suggestion.capacity == expected_capacity, context
            assert suggestion.requires_confirmation is True, context
            for member in suggestion.members:
                expected_fee = (
                    caller_req.proposed_fee_male_vnd
                    if member.gender == Gender.MALE
                    else caller_req.proposed_fee_female_vnd
                )
                assert member.estimated_fee_vnd == expected_fee, context

    assert total_cases == 3200
    assert total_cases > 3000
    for key, count in counts.items():
        assert count >= 200, f"Low coverage for {key}: {count}"


def test_find_group_dp_handles_large_doubles_pool_efficiently():
    caller, caller_req = _make_pair(
        user_id=1,
        request_id=9000,
        skill_level=10,
        gender=Gender.MALE,
        gender_policy=GenderPolicy.ANY,
        budget_max_vnd=60000,
        play_type=PlayType.DOUBLES,
        proposed_fee_male_vnd=50000,
        proposed_fee_female_vnd=40000,
    )

    def _ineligible(idx: int) -> MatchingCandidate:
        if idx % 3 == 0:
            return _make_candidate(
                user_id=idx + 2,
                request_id=idx + 1,
                skill_level=10,
                gender=Gender.MALE,
                budget_max_vnd=49999,
                created_at=_BASE_CREATED + timedelta(seconds=idx),
            )
        if idx % 3 == 1:
            return _make_candidate(
                user_id=idx + 2,
                request_id=idx + 1,
                skill_level=13,
                gender=Gender.MALE,
                budget_max_vnd=60000,
                created_at=_BASE_CREATED + timedelta(seconds=idx),
            )
        return _make_candidate(
            user_id=idx + 2,
            request_id=idx + 1,
            skill_level=10,
            gender=Gender.FEMALE,
            gender_policy=GenderPolicy.FEMALE_ONLY,
            budget_max_vnd=60000,
            created_at=_BASE_CREATED + timedelta(seconds=idx),
        )

    # 1. Pool lớn (500 ứng viên) không có bộ 3 hợp lệ dù có 2 ứng viên hợp lệ (rank 8 và 12).
    unmatched_pool = [
        _make_candidate(
            user_id=2,
            request_id=1,
            skill_level=8,
            gender=Gender.MALE,
            budget_max_vnd=60000,
            created_at=_BASE_CREATED,
        ),
        _make_candidate(
            user_id=3,
            request_id=2,
            skill_level=12,
            gender=Gender.MALE,
            budget_max_vnd=60000,
            created_at=_BASE_CREATED + timedelta(seconds=1),
        ),
        *(_ineligible(i) for i in range(2, 500)),
    ]
    start = time.perf_counter()
    assert find_group(caller, caller_req, unmatched_pool) is None
    assert time.perf_counter() - start < 0.5

    # 2. Pool lớn khớp muộn: kết hợp ứng viên rank 8 sớm nhất (ID 2) với 2 ứng viên rank 10 cuối.
    late_match_pool = [
        _make_candidate(
            user_id=2,
            request_id=1,
            skill_level=8,
            gender=Gender.MALE,
            budget_max_vnd=60000,
            created_at=_BASE_CREATED,
        ),
        _make_candidate(
            user_id=3,
            request_id=2,
            skill_level=12,
            gender=Gender.MALE,
            budget_max_vnd=60000,
            created_at=_BASE_CREATED + timedelta(seconds=1),
        ),
        *(_ineligible(i) for i in range(2, 497)),
        *(
            _make_candidate(
                user_id=499 + j,
                request_id=498 + j,
                skill_level=10,
                gender=Gender.MALE,
                budget_max_vnd=60000,
                created_at=_BASE_CREATED + timedelta(seconds=497 + j),
            )
            for j in range(3)
        ),
    ]
    start = time.perf_counter()
    late_result = find_group(caller, caller_req, late_match_pool)
    assert time.perf_counter() - start < 0.5
    assert late_result is not None
    assert [m.id for m in late_result.members] == [1, 2, 499, 500]

    # 3. Pool lớn gồm 500 ứng viên đều hợp lệ (trộn thứ tự đầu vào), đối chiếu với oracle đầu pool.
    rng = random.Random(117)
    all_eligible = [
        _make_candidate(
            user_id=i + 2,
            request_id=i + 1,
            skill_level=8 + (i % 5),
            gender=Gender.MALE if i % 2 == 0 else Gender.FEMALE,
            gender_policy=GenderPolicy.ANY,
            budget_max_vnd=60000,
            created_at=_BASE_CREATED + timedelta(seconds=i),
        )
        for i in range(500)
    ]
    expected_head = _oracle_find_group_member_ids(caller, caller_req, all_eligible[:18])
    rng.shuffle(all_eligible)
    start = time.perf_counter()
    eligible_result = find_group(caller, caller_req, all_eligible)
    assert time.perf_counter() - start < 0.5
    assert expected_head is not None
    assert eligible_result is not None
    assert [m.id for m in eligible_result.members] == expected_head
