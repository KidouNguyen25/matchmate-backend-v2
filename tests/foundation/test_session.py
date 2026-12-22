import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

import pytest
from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from sqlalchemy.pool import QueuePool

from app.db.session import (
    DEFAULT_MAX_OVERFLOW,
    DEFAULT_POOL_SIZE,
    DEFAULT_POOL_TIMEOUT,
    create_db_engine,
)


@pytest.mark.parametrize("busy_timeout", [None, 1200])
def test_pragmas_on_every_connection(
    tmp_path: Path,
    busy_timeout: int | None,
) -> None:
    """Kiểm PRAGMA trên hai connection tới cùng SQLite file."""
    database_url = f"sqlite:///{tmp_path / 'test.db'}"

    if busy_timeout is None:
        # Không truyền timeout để kiểm giá trị mặc định.
        engine = create_db_engine(database_url)
        expected_timeout = 5000
    else:
        engine = create_db_engine(database_url, busy_timeout=busy_timeout)
        expected_timeout = busy_timeout

    try:
        # Giữ connection đầu mở để engine phải cấp connection khác.
        with engine.connect() as first, engine.connect() as second:
            for connection in (first, second):
                foreign_keys = connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
                timeout = connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one()
                journal_mode = connection.exec_driver_sql("PRAGMA journal_mode").scalar_one()
                synchronous = connection.exec_driver_sql("PRAGMA synchronous").scalar_one()

                assert foreign_keys == 1
                assert timeout == expected_timeout
                assert journal_mode.lower() == "wal"
                assert synchronous == 2  # FULL
    finally:
        # Trả tài nguyên để pytest dọn thư mục tạm.
        engine.dispose()


def test_wal_enabled_once_on_first_connect(tmp_path: Path) -> None:
    """WAL chỉ bật một lần khi khởi tạo DB file và giữ bền trên file."""
    db_path = tmp_path / "wal_once.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    executed_pragmas: list[str] = []

    def trace(sql: str) -> None:
        if sql.upper().startswith("PRAGMA "):
            executed_pragmas.append(sql)

    @event.listens_for(engine, "first_connect", insert=True)
    def trace_first_connect(connection, _record) -> None:
        connection.set_trace_callback(trace)

    @event.listens_for(engine, "connect", insert=True)
    def trace_connect(connection, _record) -> None:
        connection.set_trace_callback(trace)

    try:
        with engine.connect() as first, engine.connect() as second:
            assert first.exec_driver_sql("PRAGMA journal_mode").scalar_one().lower() == "wal"
            assert second.exec_driver_sql("PRAGMA journal_mode").scalar_one().lower() == "wal"
        wal_pragmas = [sql for sql in executed_pragmas if "JOURNAL_MODE = WAL" in sql.upper()]
        sync_pragmas = [sql for sql in executed_pragmas if "SYNCHRONOUS = FULL" in sql.upper()]
        assert len(wal_pragmas) == 1
        assert len(sync_pragmas) == 2
    finally:
        engine.dispose()

    raw = sqlite3.connect(db_path)
    try:
        assert raw.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    finally:
        raw.close()


@pytest.mark.parametrize("database_url", ["sqlite:///:memory:", "sqlite://"])
def test_memory_database_skips_wal_and_keeps_synchronous_full(database_url: str) -> None:
    """Bỏ qua bật WAL với :memory:, vẫn giữ foreign_keys, busy_timeout và synchronous=FULL."""
    engine = create_db_engine(database_url)
    executed_pragmas: list[str] = []

    @event.listens_for(engine, "connect", insert=True)
    def trace_connect(connection, _record) -> None:
        connection.set_trace_callback(
            lambda sql: executed_pragmas.append(sql) if sql.upper().startswith("PRAGMA ") else None
        )

    try:
        with engine.connect() as connection:
            journal_mode = connection.exec_driver_sql("PRAGMA journal_mode").scalar_one()
            assert journal_mode.lower() == "memory"
            assert connection.exec_driver_sql("PRAGMA synchronous").scalar_one() == 2
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 5000
        assert not any("JOURNAL_MODE = WAL" in sql.upper() for sql in executed_pragmas)
    finally:
        engine.dispose()


def test_pool_config_uses_explicit_defaults_and_custom_values(tmp_path: Path) -> None:
    """Engine DB file dùng cấu hình QueuePool tường minh (mặc định và tùy chỉnh)."""
    default_engine = create_db_engine(f"sqlite:///{tmp_path / 'pool_default.db'}")
    custom_engine = create_db_engine(
        f"sqlite:///{tmp_path / 'pool_custom.db'}",
        pool_size=3,
        max_overflow=4,
        pool_timeout=2.5,
    )
    try:
        assert isinstance(default_engine.pool, QueuePool)
        assert default_engine.pool.size() == DEFAULT_POOL_SIZE
        assert default_engine.pool._max_overflow == DEFAULT_MAX_OVERFLOW
        assert default_engine.pool._timeout == DEFAULT_POOL_TIMEOUT

        assert isinstance(custom_engine.pool, QueuePool)
        assert custom_engine.pool.size() == 3
        assert custom_engine.pool._max_overflow == 4
        assert custom_engine.pool._timeout == 2.5
    finally:
        default_engine.dispose()
        custom_engine.dispose()


def test_pool_limits_are_enforced(tmp_path: Path) -> None:
    """Vượt pool_size + max_overflow phải hết hạn sau pool_timeout."""
    engine = create_db_engine(
        f"sqlite:///{tmp_path / 'pool_limit.db'}",
        pool_size=1,
        max_overflow=1,
        pool_timeout=0.05,
    )
    try:
        with engine.connect(), engine.connect():
            with pytest.raises(SQLAlchemyTimeoutError):
                engine.connect()
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"pool_size": 0},
        {"pool_size": -1},
        {"pool_size": True},
        {"pool_size": 1.5},
        {"max_overflow": -1},
        {"max_overflow": False},
        {"max_overflow": 1.5},
        {"pool_timeout": 0},
        {"pool_timeout": -2},
        {"pool_timeout": True},
        {"pool_timeout": float("inf")},
        {"pool_timeout": float("nan")},
        {"pool_timeout": "10"},
    ],
)
def test_invalid_pool_arguments_raise_value_error(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        create_db_engine("sqlite:///:memory:", **kwargs)


def test_runtime_engine_reads_pool_env_vars(tmp_path: Path) -> None:
    """Engine runtime đọc DB_POOL_SIZE, DB_MAX_OVERFLOW và DB_POOL_TIMEOUT từ env."""
    database_url = f"sqlite:///{tmp_path / 'pool_env.db'}"
    command = (
        "import json; from app.db.session import engine; "
        "print(json.dumps({"
        "'pool_size': engine.pool.size(), "
        "'max_overflow': engine.pool._max_overflow, "
        "'pool_timeout': engine.pool._timeout"
        "})); engine.dispose()"
    )
    result = subprocess.run(
        [sys.executable, "-c", command],
        capture_output=True,
        text=True,
        check=True,
        env=os.environ
        | {
            "DATABASE_URL": database_url,
            "DB_POOL_SIZE": "4",
            "DB_MAX_OVERFLOW": "6",
            "DB_POOL_TIMEOUT": "7.5",
        },
    )
    assert json.loads(result.stdout) == {
        "pool_size": 4,
        "max_overflow": 6,
        "pool_timeout": 7.5,
    }


def test_runtime_engine_uses_explicit_test_database(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'environment.db'}"
    command = (
        "import json; from app.db.session import engine; "
        "connection=engine.connect(); "
        "print(json.dumps({'url': str(engine.url), "
        "'timeout': connection.exec_driver_sql('PRAGMA busy_timeout').scalar_one()})); "
        "connection.close(); engine.dispose()"
    )
    result = subprocess.run(
        [sys.executable, "-c", command],
        capture_output=True,
        text=True,
        check=True,
        env=os.environ | {"DATABASE_URL": database_url, "SQLITE_BUSY_TIMEOUT_MS": "1200"},
    )
    payload = json.loads(result.stdout)
    actual_db = Path(unquote(make_url(payload["url"]).database or "")).resolve()
    assert actual_db == (tmp_path / "environment.db").resolve()
    assert payload["timeout"] == 1200
