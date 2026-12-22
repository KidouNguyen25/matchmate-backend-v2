"""Đo thời gian find_group (DP vs vét cạn cũ) với n = 10, 50, 100, 200 ứng viên."""

from __future__ import annotations

import argparse
import json
import math
import random
import time
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path
from typing import Any, Callable

from app.domain.enums import Gender, GenderPolicy, MatchingStatus, PlayType
from app.features.discovery.contracts import (
    MatchingCandidate,
    MatchingRequestRecord,
    MatchingSuggestion,
    PlayerSummary,
)
from app.features.discovery.service import (
    CAPACITY,
    MAX_RANK_SPREAD,
    build_suggestion,
    fee_for,
    find_group,
    policy_allows,
)

_BASE_START = datetime(2030, 11, 2, 12, 0, tzinfo=timezone.utc)
_BASE_END = _BASE_START + timedelta(hours=2)
_BASE_CREATED = datetime(2030, 11, 1, 10, 0, tzinfo=timezone.utc)
_DEFAULT_SIZES = (10, 50, 100, 200)


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (len(sorted_values) - 1) * (pct / 100.0)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return sorted_values[low]
    weight = rank - low
    return sorted_values[low] * (1.0 - weight) + sorted_values[high] * weight


def _make_pair(
    *,
    user_id: int,
    request_id: int,
    skill_level: int,
    gender: Gender,
    gender_policy: GenderPolicy = GenderPolicy.ANY,
    budget_max_vnd: int = 60000,
    play_type: PlayType = PlayType.DOUBLES,
    proposed_fee_male_vnd: int = 50000,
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


def _make_candidate(**kwargs: Any) -> MatchingCandidate:
    player, request = _make_pair(**kwargs)
    return MatchingCandidate(request=request, player=player)


def _legacy_group_is_valid(
    members: list[tuple[PlayerSummary, MatchingRequestRecord]],
    caller_request: MatchingRequestRecord,
) -> bool:
    if not members:
        return False

    users = [user for user, _ in members]
    if any(user.gender not in (Gender.MALE, Gender.FEMALE) for user in users):
        return False

    ranks = [user.skill_level for user in users]
    if max(ranks) - min(ranks) > MAX_RANK_SPREAD:
        return False

    requests = [request for _, request in members]
    for request in requests:
        for user in users:
            if not policy_allows(request.gender_policy, user.gender):
                return False

    for user, request in members:
        fee = fee_for(
            user.gender,
            caller_request.proposed_fee_male_vnd,
            caller_request.proposed_fee_female_vnd,
        )
        if fee > request.budget_max_vnd:
            return False

    return True


def _legacy_find_group(
    caller: PlayerSummary,
    caller_request: MatchingRequestRecord,
    candidates: list[MatchingCandidate],
) -> MatchingSuggestion | None:
    """Thuật toán vét cạn O(n^3) trước khi chuyển sang DP để đo so sánh."""
    capacity = CAPACITY[caller_request.play_type]
    need = capacity - 1

    candidate_members = [(c.player, c.request) for c in candidates]
    candidate_members.sort(key=lambda m: (m[1].created_at, m[1].id))
    caller_member = (caller, caller_request)

    for combo in combinations(candidate_members, need):
        group = [caller_member, *combo]
        if _legacy_group_is_valid(group, caller_request):
            return build_suggestion(group, caller_request, capacity)

    return None


def build_late_match_case(
    n: int,
    seed: int = 20261222,
) -> tuple[PlayerSummary, MatchingRequestRecord, list[MatchingCandidate]]:
    """Worst-case O(n^3) cho bản vét cạn: 3 ứng viên hợp lệ nằm ở cuối danh sách."""
    del seed
    if n < 3:
        raise ValueError("n phải >= 3 cho kịch bản DOUBLES")

    caller, caller_req = _make_pair(
        user_id=1,
        request_id=100000,
        skill_level=10,
        gender=Gender.MALE,
        gender_policy=GenderPolicy.ANY,
        budget_max_vnd=60000,
        play_type=PlayType.DOUBLES,
        proposed_fee_male_vnd=50000,
        proposed_fee_female_vnd=40000,
    )

    candidates: list[MatchingCandidate] = []
    for i in range(n - 3):
        created_at = _BASE_CREATED + timedelta(seconds=i)
        if i % 3 == 0:
            candidates.append(
                _make_candidate(
                    user_id=i + 2,
                    request_id=i + 1,
                    skill_level=10,
                    gender=Gender.MALE,
                    budget_max_vnd=49999,
                    created_at=created_at,
                )
            )
        elif i % 3 == 1:
            candidates.append(
                _make_candidate(
                    user_id=i + 2,
                    request_id=i + 1,
                    skill_level=14,
                    gender=Gender.MALE,
                    budget_max_vnd=60000,
                    created_at=created_at,
                )
            )
        else:
            candidates.append(
                _make_candidate(
                    user_id=i + 2,
                    request_id=i + 1,
                    skill_level=10,
                    gender=Gender.FEMALE,
                    gender_policy=GenderPolicy.FEMALE_ONLY,
                    budget_max_vnd=60000,
                    created_at=created_at,
                )
            )

    for j in range(3):
        idx = n - 3 + j
        candidates.append(
            _make_candidate(
                user_id=idx + 2,
                request_id=idx + 1,
                skill_level=10,
                gender=Gender.MALE,
                gender_policy=GenderPolicy.ANY,
                budget_max_vnd=60000,
                created_at=_BASE_CREATED + timedelta(seconds=idx),
            )
        )

    return caller, caller_req, candidates


def build_random_mixed_case(
    n: int,
    seed: int = 20261222,
) -> tuple[PlayerSummary, MatchingRequestRecord, list[MatchingCandidate]]:
    """Pool ngẫu nhiên hỗn hợp (trình 1..19, policy, phí/ngân sách, timestamp trùng)."""
    rng = random.Random(seed + n)
    policies = (GenderPolicy.ANY, GenderPolicy.MALE_ONLY, GenderPolicy.FEMALE_ONLY)
    policy_weights = (0.65, 0.175, 0.175)
    fee_male, fee_female = 50000, 40000

    caller, caller_req = _make_pair(
        user_id=1,
        request_id=100000,
        skill_level=10,
        gender=Gender.MALE,
        gender_policy=GenderPolicy.ANY,
        budget_max_vnd=60000,
        play_type=PlayType.DOUBLES,
        proposed_fee_male_vnd=fee_male,
        proposed_fee_female_vnd=fee_female,
    )

    request_ids = list(range(1, n + 1))
    rng.shuffle(request_ids)

    candidates: list[MatchingCandidate] = []
    for i in range(n):
        gender = Gender.MALE if rng.random() < 0.5 else Gender.FEMALE
        base_fee = fee_male if gender == Gender.MALE else fee_female
        budget = max(0, base_fee + rng.choice((-10000, -1, 0, 10000, 20000)))
        candidates.append(
            _make_candidate(
                user_id=i + 2,
                request_id=request_ids[i],
                skill_level=rng.randint(1, 19),
                gender=gender,
                gender_policy=rng.choices(policies, weights=policy_weights, k=1)[0],
                budget_max_vnd=budget,
                created_at=_BASE_CREATED + timedelta(seconds=rng.randint(0, max(1, n // 4))),
            )
        )

    rng.shuffle(candidates)
    return caller, caller_req, candidates


def _suggestion_ids(suggestion: MatchingSuggestion | None) -> list[int] | None:
    if suggestion is None:
        return None
    return [member.id for member in suggestion.members]


def measure_callable(
    func: Callable[
        [PlayerSummary, MatchingRequestRecord, list[MatchingCandidate]],
        MatchingSuggestion | None,
    ],
    caller: PlayerSummary,
    caller_req: MatchingRequestRecord,
    candidates: list[MatchingCandidate],
    *,
    iterations: int,
    warmup: int,
) -> dict[str, Any]:
    for _ in range(warmup):
        func(caller, caller_req, list(candidates))

    latencies_ms: list[float] = []
    last_result: MatchingSuggestion | None = None
    for _ in range(iterations):
        pool = list(candidates)
        start = time.perf_counter()
        last_result = func(caller, caller_req, pool)
        latencies_ms.append((time.perf_counter() - start) * 1000.0)

    latencies_ms.sort()
    return {
        "p50_ms": round(_percentile(latencies_ms, 50), 4),
        "p95_ms": round(_percentile(latencies_ms, 95), 4),
        "mean_ms": round(sum(latencies_ms) / len(latencies_ms), 4),
        "runs": iterations,
        "member_ids": _suggestion_ids(last_result),
    }


def _speedup(legacy_ms: float, dp_ms: float) -> float:
    if dp_ms <= 0:
        return 0.0
    return round(legacy_ms / dp_ms, 2)


def run_benchmark(
    sizes: tuple[int, ...] = _DEFAULT_SIZES,
    iterations: int = 50,
    legacy_iterations: int | None = None,
    warmup: int = 3,
    seed: int = 20261222,
) -> dict[str, Any]:
    builders = {
        "doubles_late_match": build_late_match_case,
        "doubles_random_mixed": build_random_mixed_case,
    }

    scenarios: dict[str, dict[str, dict[str, Any]]] = {}
    for scenario_name, builder in builders.items():
        per_size: dict[str, dict[str, Any]] = {}
        for n in sizes:
            caller, caller_req, candidates = builder(n, seed)
            dp_stats = measure_callable(
                find_group,
                caller,
                caller_req,
                candidates,
                iterations=iterations,
                warmup=warmup,
            )

            if legacy_iterations is not None:
                leg_runs = legacy_iterations
            elif scenario_name == "doubles_late_match":
                leg_runs = min(iterations, max(3, 500_000 // max(1, math.comb(n, 3))))
            else:
                leg_runs = min(iterations, 20)

            leg_warmup = min(warmup, 1 if leg_runs <= 5 else warmup)
            legacy_stats = measure_callable(
                _legacy_find_group,
                caller,
                caller_req,
                candidates,
                iterations=leg_runs,
                warmup=leg_warmup,
            )

            exact_match = dp_stats["member_ids"] == legacy_stats["member_ids"]
            assert exact_match, (
                f"Mismatch in {scenario_name} (n={n}): "
                f"dp={dp_stats['member_ids']} vs legacy={legacy_stats['member_ids']}"
            )

            per_size[str(n)] = {
                "n": n,
                "dp": dp_stats,
                "legacy": legacy_stats,
                "speedup_p50": _speedup(legacy_stats["p50_ms"], dp_stats["p50_ms"]),
                "speedup_p95": _speedup(legacy_stats["p95_ms"], dp_stats["p95_ms"]),
                "exact_match": exact_match,
            }
        scenarios[scenario_name] = per_size

    return {
        "config": {
            "sizes": list(sizes),
            "iterations": iterations,
            "legacy_iterations": legacy_iterations,
            "warmup": warmup,
            "seed": seed,
        },
        "scenarios": scenarios,
    }


def format_report(report: dict[str, Any]) -> str:
    cfg = report["config"]
    lines = [
        f"# Benchmark matching find_group (sizes={cfg['sizes']}, "
        f"dp_iterations={cfg['iterations']}, warmup={cfg['warmup']}, seed={cfg['seed']})",
        "",
    ]

    for scenario_name, per_size in report["scenarios"].items():
        lines.extend(
            [
                f"## `{scenario_name}`",
                "",
                "| n | DP p50 (ms) | Legacy p50 (ms) | p50 Speedup | "
                "DP p95 (ms) | Legacy p95 (ms) | p95 Speedup | Match |",
                "|---:|---:|---:|---:|---:|---:|---:|:---:|",
            ]
        )
        for entry in per_size.values():
            dp = entry["dp"]
            leg = entry["legacy"]
            match_label = "OK" if entry["exact_match"] else "FAIL"
            lines.append(
                f"| {entry['n']} | {dp['p50_ms']:.4f} | {leg['p50_ms']:.4f} | "
                f"{entry['speedup_p50']:.2f}x | {dp['p95_ms']:.4f} | {leg['p95_ms']:.4f} | "
                f"{entry['speedup_p95']:.2f}x | {match_label} |"
            )
        lines.append("")

    return "\n".join(lines).rstrip()


def _parse_sizes(raw: str) -> tuple[int, ...]:
    values = tuple(int(part.strip()) for part in raw.split(",") if part.strip())
    if not values or any(v < 3 for v in values):
        raise argparse.ArgumentTypeError("sizes phải là danh sách số nguyên >= 3, cách nhau dấu ,")
    return values


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Đo thời gian matching với nhiều cỡ n.")
    parser.add_argument(
        "--sizes",
        type=_parse_sizes,
        default=_DEFAULT_SIZES,
        help="Danh sách số lượng ứng viên, mặc định: 10,50,100,200.",
    )
    parser.add_argument("--iterations", type=int, default=50, help="Số lần đo DP mỗi cỡ n.")
    parser.add_argument(
        "--legacy-iterations",
        type=int,
        default=None,
        help="Ghi đè số lần đo bản vét cạn cũ (mặc định tự giảm theo cỡ n).",
    )
    parser.add_argument("--warmup", type=int, default=3, help="Số lần warmup.")
    parser.add_argument("--seed", type=int, default=20261222, help="Seed ngẫu nhiên.")
    parser.add_argument("--json-out", type=Path, default=None, help="Đường dẫn lưu JSON kết quả.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    report = run_benchmark(
        sizes=args.sizes,
        iterations=args.iterations,
        legacy_iterations=args.legacy_iterations,
        warmup=args.warmup,
        seed=args.seed,
    )
    print(format_report(report))
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
