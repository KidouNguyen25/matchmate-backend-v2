"""Đo độ trễ p50/p95 và EXPLAIN QUERY PLAN của GET /sessions trước/sau khi thêm index."""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, insert, select
from sqlalchemy.orm import Session

from app import main as app_main
from app.db.base import Base
from app.db.models import ParticipationModel, SessionModel, UserModel, VenueModel
from app.db.session import create_db_engine, create_session_factory
from app.features.auth import dependencies as auth_dependencies
from app.features.auth.tokens import JwtTokenIssuer
from app.features.discovery import dependencies as discovery_dependencies
from app.features.sessions import participation_dependencies, session_router
from app.main import app
from scripts.seed import VENUES

BENCHMARK_NOW = datetime(2030, 11, 1, 10, 0, tzinfo=timezone.utc)
BENCHMARK_SECRET = "matchmate-benchmark-secret-32-bytes"
_INSERT_CHUNK_SIZE = 1000
_NUM_USERS = 200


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


def seed_benchmark_db(
    engine: Engine,
    n_sessions: int,
    seed: int,
    now: datetime,
) -> dict[str, int]:
    """Tạo dữ liệu benchmark gồm 11 sân, 200 người chơi, n_sessions kèo và lượt tham gia."""
    Base.metadata.create_all(engine)
    rng = random.Random(seed)
    session_factory = create_session_factory(engine)

    venue_rows = [
        {
            "name": name,
            "address": address,
            "district_code": district_code,
            "is_active": True,
        }
        for name, address, district_code in VENUES
    ]
    venue_rows.append(
        {
            "name": "Sân Ngừng Hoạt Động",
            "address": "99 Cầu Giấy",
            "district_code": "CAU_GIAY",
            "is_active": False,
        }
    )

    user_rows = [
        {
            "email": f"bench_{i:04d}@example.com",
            "password_hash": "benchmark-only",
            "display_name": f"Player {i:04d}",
            "skill_level": 1 + (i % 19),
            "gender": "MALE" if i % 2 == 0 else "FEMALE",
            "created_at": now,
            "updated_at": now,
        }
        for i in range(1, _NUM_USERS + 1)
    ]

    fee_choices = ((30000, 30000), (50000, 40000), (60000, 40000), (80000, 60000), (0, 0))
    policies = ("ANY", "ANY", "ANY", "MALE_ONLY", "FEMALE_ONLY")

    with session_factory() as db:
        db.execute(insert(VenueModel.__table__), venue_rows)
        db.execute(insert(UserModel.__table__), user_rows)
        db.flush()

        venue_ids = list(db.scalars(select(VenueModel.id).order_by(VenueModel.id)))
        active_venue_ids = list(
            db.scalars(
                select(VenueModel.id).where(VenueModel.is_active.is_(True)).order_by(VenueModel.id)
            )
        )
        users = db.execute(select(UserModel.id, UserModel.gender).order_by(UserModel.id)).all()
        user_count = len(users)
        user_index_by_id = {u.id: idx for idx, u in enumerate(users)}

        session_rows: list[dict[str, Any]] = []
        for i in range(n_sessions):
            host_idx = i % user_count
            host_id, host_gender = users[host_idx]
            venue_id = venue_ids[i % len(venue_ids)]

            roll = rng.random()
            if roll < 0.75:
                status = "OPEN"
                starts_at = now + timedelta(minutes=60 + rng.randint(0, 30 * 24 * 60))
                cancelled_at = None
            elif roll < 0.90:
                status = "OPEN"
                starts_at = now - timedelta(minutes=60 + rng.randint(0, 14 * 24 * 60))
                cancelled_at = None
            else:
                status = "CANCELLED"
                starts_at = now + timedelta(minutes=60 + rng.randint(0, 30 * 24 * 60))
                cancelled_at = now - timedelta(hours=1)

            duration_minutes = rng.choice((60, 90, 120, 180, 240))
            ends_at = starts_at + timedelta(minutes=duration_minutes)
            play_type = "SINGLES" if rng.random() < 0.30 else "DOUBLES"
            fee_male, fee_female = rng.choice(fee_choices)

            min_level = rng.randint(1, 15)
            max_level = min(19, min_level + rng.randint(1, 6))
            policy = rng.choice(policies)
            if (policy == "MALE_ONLY" and host_gender != "MALE") or (
                policy == "FEMALE_ONLY" and host_gender != "FEMALE"
            ):
                policy = "ANY"

            session_rows.append(
                {
                    "host_user_id": host_id,
                    "venue_id": venue_id,
                    "title": f"Benchmark Session {i + 1:05d}",
                    "notes": "",
                    "starts_at": starts_at,
                    "ends_at": ends_at,
                    "play_type": play_type,
                    "fee_male_vnd": fee_male,
                    "fee_female_vnd": fee_female,
                    "min_level": min_level,
                    "max_level": max_level,
                    "gender_policy": policy,
                    "status": status,
                    "created_at": now - timedelta(days=2),
                    "cancelled_at": cancelled_at,
                }
            )

        _bulk_insert(db, SessionModel.__table__, session_rows)
        db.flush()

        saved_sessions = db.execute(
            select(
                SessionModel.id,
                SessionModel.host_user_id,
                SessionModel.play_type,
                SessionModel.status,
                SessionModel.fee_male_vnd,
                SessionModel.fee_female_vnd,
                SessionModel.cancelled_at,
            ).order_by(SessionModel.id)
        ).all()

        participation_rows: list[dict[str, Any]] = []
        for s in saved_sessions:
            host_idx = user_index_by_id[s.host_user_id]
            host_gender = users[host_idx].gender
            host_fee = s.fee_male_vnd if host_gender == "MALE" else s.fee_female_vnd

            if s.status == "CANCELLED":
                participation_rows.append(
                    {
                        "user_id": s.host_user_id,
                        "session_id": s.id,
                        "status": "CANCELLED",
                        "gender_at_join": host_gender,
                        "quoted_fee_vnd": host_fee,
                        "created_at": now - timedelta(days=2),
                        "decided_at": now - timedelta(days=2),
                        "cancelled_at": s.cancelled_at,
                    }
                )
                continue

            participation_rows.append(
                {
                    "user_id": s.host_user_id,
                    "session_id": s.id,
                    "status": "ACCEPTED",
                    "gender_at_join": host_gender,
                    "quoted_fee_vnd": host_fee,
                    "created_at": now - timedelta(days=2),
                    "decided_at": now - timedelta(days=2),
                    "cancelled_at": None,
                }
            )

            # ~25% kèo OPEN có thêm lượt ACCEPTED để có đủ kèo FULL và còn chỗ.
            if rng.random() < 0.25:
                capacity = 2 if s.play_type == "SINGLES" else 4
                extra_count = rng.randint(1, capacity - 1)
                for offset in range(1, extra_count + 1):
                    player_id, player_gender = users[(host_idx + offset) % user_count]
                    player_fee = s.fee_male_vnd if player_gender == "MALE" else s.fee_female_vnd
                    participation_rows.append(
                        {
                            "user_id": player_id,
                            "session_id": s.id,
                            "status": "ACCEPTED",
                            "gender_at_join": player_gender,
                            "quoted_fee_vnd": player_fee,
                            "created_at": now - timedelta(days=1),
                            "decided_at": now - timedelta(days=1),
                            "cancelled_at": None,
                        }
                    )

        _bulk_insert(db, ParticipationModel.__table__, participation_rows)
        db.commit()

        return {
            "n_sessions": n_sessions,
            "venue_id": active_venue_ids[0],
            "host_id": users[0].id,
        }


def _bulk_insert(db: Session, table: Any, rows: list[dict[str, Any]]) -> None:
    for start in range(0, len(rows), _INSERT_CHUNK_SIZE):
        db.execute(insert(table), rows[start : start + _INSERT_CHUNK_SIZE])


def build_scenarios(meta: dict[str, int]) -> list[dict[str, Any]]:
    return [
        {"name": "public_default", "params": {}, "auth": False},
        {"name": "public_all_slots", "params": {"only_available": "false"}, "auth": False},
        {"name": "public_venue", "params": {"venue_id": meta["venue_id"]}, "auth": False},
        {
            "name": "public_filters",
            "params": {
                "district_code": "CAU_GIAY",
                "skill_level": "TB",
                "max_fee_vnd": 60000,
                "play_type": "DOUBLES",
            },
            "auth": False,
        },
        {"name": "host_me", "params": {"host_me": "true"}, "auth": True},
    ]


def drop_session_indexes(engine: Engine) -> None:
    with engine.begin() as connection:
        for index in SessionModel.__table__.indexes:
            connection.exec_driver_sql(f"DROP INDEX IF EXISTS {index.name}")


def create_session_indexes(engine: Engine) -> None:
    for index in SessionModel.__table__.indexes:
        index.create(engine, checkfirst=True)


def _explain_query(engine: Engine, statement: str, parameters: Any) -> list[str]:
    with engine.connect() as connection:
        rows = connection.exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", parameters).all()
    return [str(row[3]) for row in rows]


def measure_phase(
    engine: Engine,
    scenarios: list[dict[str, Any]],
    *,
    host_id: int,
    now: datetime,
    iterations: int,
    warmup: int,
) -> dict[str, dict[str, Any]]:
    session_factory = create_session_factory(engine)
    modules = (
        app_main,
        auth_dependencies,
        discovery_dependencies,
        participation_dependencies,
        session_router,
    )
    saved_factories = {mod: mod._session_factory for mod in modules}
    saved_clock = discovery_dependencies.SystemClock
    saved_secret = os.environ.get("JWT_SECRET_KEY")

    for mod in modules:
        mod._session_factory = session_factory
    fixed_clock = SimpleNamespace(now=lambda: now)
    discovery_dependencies.SystemClock = lambda: fixed_clock
    os.environ["JWT_SECRET_KEY"] = BENCHMARK_SECRET

    results: dict[str, dict[str, Any]] = {}
    try:
        token = JwtTokenIssuer(BENCHMARK_SECRET, ttl_seconds=3600).issue(host_id)
        auth_headers = {"Authorization": f"Bearer {token.access_token}"}

        with TestClient(app) as client:
            for scenario in scenarios:
                name = scenario["name"]
                params = scenario["params"]
                headers = auth_headers if scenario["auth"] else {}

                captured: list[tuple[str, Any]] = []

                def _capture(
                    _conn: Any,
                    _cursor: Any,
                    statement: str,
                    parameters: Any,
                    _context: Any,
                    executemany: bool,
                ) -> None:
                    if not executemany and statement.lstrip().upper().startswith("SELECT"):
                        captured.append((statement, parameters))

                event.listen(engine, "before_cursor_execute", _capture)
                try:
                    probe = client.get("/sessions", params=params, headers=headers)
                    assert probe.status_code == 200, probe.text
                finally:
                    event.remove(engine, "before_cursor_execute", _capture)

                total = probe.json()["total"]
                count_query = next(
                    item
                    for item in captured
                    if item[0].lstrip().lower().startswith("select count(")
                )
                row_query = next(item for item in captured if "order by" in item[0].lower())
                count_plan = _explain_query(engine, count_query[0], count_query[1])
                row_plan = _explain_query(engine, row_query[0], row_query[1])

                for _ in range(warmup):
                    resp = client.get("/sessions", params=params, headers=headers)
                    assert resp.status_code == 200, resp.text

                latencies_ms: list[float] = []
                for _ in range(iterations):
                    start = time.perf_counter()
                    resp = client.get("/sessions", params=params, headers=headers)
                    elapsed_ms = (time.perf_counter() - start) * 1000.0
                    assert resp.status_code == 200, resp.text
                    latencies_ms.append(elapsed_ms)

                latencies_ms.sort()
                results[name] = {
                    "total": total,
                    "p50_ms": round(_percentile(latencies_ms, 50), 3),
                    "p95_ms": round(_percentile(latencies_ms, 95), 3),
                    "mean_ms": round(sum(latencies_ms) / len(latencies_ms), 3),
                    "count_plan": count_plan,
                    "select_plan": row_plan,
                }
    finally:
        for mod, factory in saved_factories.items():
            mod._session_factory = factory
        discovery_dependencies.SystemClock = saved_clock
        if saved_secret is None:
            os.environ.pop("JWT_SECRET_KEY", None)
        else:
            os.environ["JWT_SECRET_KEY"] = saved_secret

    return results


def _speedup(before_ms: float, after_ms: float) -> float:
    if after_ms <= 0:
        return 0.0
    return round(before_ms / after_ms, 2)


def run_benchmark(
    n_sessions: int = 10_000,
    iterations: int = 50,
    warmup: int = 5,
    seed: int = 20261222,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "benchmark.db"
        engine = create_db_engine(f"sqlite:///{db_path}")
        try:
            meta = seed_benchmark_db(engine, n_sessions=n_sessions, seed=seed, now=BENCHMARK_NOW)
            scenarios = build_scenarios(meta)

            drop_session_indexes(engine)
            before = measure_phase(
                engine,
                scenarios,
                host_id=meta["host_id"],
                now=BENCHMARK_NOW,
                iterations=iterations,
                warmup=warmup,
            )

            create_session_indexes(engine)
            after = measure_phase(
                engine,
                scenarios,
                host_id=meta["host_id"],
                now=BENCHMARK_NOW,
                iterations=iterations,
                warmup=warmup,
            )
        finally:
            engine.dispose()

    combined: dict[str, dict[str, Any]] = {}
    for scenario in scenarios:
        name = scenario["name"]
        b = before[name]
        a = after[name]
        combined[name] = {
            "before": b,
            "after": a,
            "speedup_p50": _speedup(b["p50_ms"], a["p50_ms"]),
            "speedup_p95": _speedup(b["p95_ms"], a["p95_ms"]),
        }

    return {
        "config": {
            "sessions": n_sessions,
            "iterations": iterations,
            "warmup": warmup,
            "seed": seed,
        },
        "scenarios": combined,
    }


def format_report(report: dict[str, Any]) -> str:
    cfg = report["config"]
    lines = [
        f"# Benchmark GET /sessions ({cfg['sessions']} kèo, "
        f"{cfg['iterations']} lần/kịch bản, warmup {cfg['warmup']}, seed {cfg['seed']})",
        "",
        "| Scenario | Total | p50 Before (ms) | p50 After (ms) | p50 Speedup | "
        "p95 Before (ms) | p95 After (ms) | p95 Speedup |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for name, entry in report["scenarios"].items():
        b = entry["before"]
        a = entry["after"]
        lines.append(
            f"| `{name}` | {a['total']} | {b['p50_ms']:.3f} | {a['p50_ms']:.3f} | "
            f"{entry['speedup_p50']:.2f}x | {b['p95_ms']:.3f} | {a['p95_ms']:.3f} | "
            f"{entry['speedup_p95']:.2f}x |"
        )

    lines.extend(["", "## EXPLAIN QUERY PLAN", ""])
    for name, entry in report["scenarios"].items():
        lines.append(f"### `{name}`")
        lines.append("- Before COUNT:")
        lines.extend(f"  - `{step}`" for step in entry["before"]["count_plan"])
        lines.append("- After COUNT:")
        lines.extend(f"  - `{step}`" for step in entry["after"]["count_plan"])
        lines.append("- Before SELECT:")
        lines.extend(f"  - `{step}`" for step in entry["before"]["select_plan"])
        lines.append("- After SELECT:")
        lines.extend(f"  - `{step}`" for step in entry["after"]["select_plan"])
        lines.append("")

    return "\n".join(lines).rstrip()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Đo GET /sessions trước/sau khi thêm index.")
    parser.add_argument("--sessions", type=int, default=10_000, help="Số lượng kèo cần tạo.")
    parser.add_argument("--iterations", type=int, default=50, help="Số lần đo mỗi kịch bản.")
    parser.add_argument("--warmup", type=int, default=5, help="Số lần warmup mỗi kịch bản.")
    parser.add_argument("--seed", type=int, default=20261222, help="Seed ngẫu nhiên.")
    parser.add_argument("--json-out", type=Path, default=None, help="Đường dẫn lưu JSON kết quả.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    report = run_benchmark(
        n_sessions=args.sessions,
        iterations=args.iterations,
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
