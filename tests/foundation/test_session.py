import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import event

from app.db.session import create_db_engine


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
    assert json.loads(result.stdout) == {"url": database_url, "timeout": 1200}
