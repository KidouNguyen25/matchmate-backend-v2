import math
import os
import sqlite3
import threading
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./app.db")

DEFAULT_BUSY_TIMEOUT_MS = 5000
DEFAULT_POOL_SIZE = 10
DEFAULT_MAX_OVERFLOW = 20
DEFAULT_POOL_TIMEOUT = 10


def _is_memory_database(url: URL) -> bool:
    database = url.database
    if database in (None, ":memory:"):
        return True
    if database.startswith("file:") and ":memory:" in database:
        return True
    mode = url.query.get("mode")
    return mode == "memory" or (isinstance(mode, tuple) and "memory" in mode)


def _parse_pool_timeout(raw: str) -> int | float:
    value = float(raw)
    return int(value) if value.is_integer() else value


def create_db_engine(
    database_url: str,
    busy_timeout: int = DEFAULT_BUSY_TIMEOUT_MS,
    pool_size: int = DEFAULT_POOL_SIZE,
    max_overflow: int = DEFAULT_MAX_OVERFLOW,
    pool_timeout: int | float = DEFAULT_POOL_TIMEOUT,
) -> Engine:
    """Tạo engine SQLite và cấu hình pool, PRAGMA cho các connection."""
    # Kiểm đúng kiểu int để loại cả True/False.
    if type(busy_timeout) is not int or busy_timeout < 0:
        raise ValueError("busy_timeout must be a non-negative integer")
    if type(pool_size) is not int or pool_size <= 0:
        raise ValueError("pool_size must be a positive integer")
    if type(max_overflow) is not int or max_overflow < 0:
        raise ValueError("max_overflow must be a non-negative integer")
    if (
        isinstance(pool_timeout, bool)
        or not isinstance(pool_timeout, (int, float))
        or not math.isfinite(pool_timeout)
        or pool_timeout <= 0
    ):
        raise ValueError("pool_timeout must be a positive finite number")

    is_memory = _is_memory_database(make_url(database_url))
    engine_kwargs: dict[str, Any] = {
        "connect_args": {"check_same_thread": False},
        # UnitOfWork xếp hàng thao tác ghi bằng khóa này trước khi lấy connection.
        "execution_options": {
            "write_lock": threading.Lock(),
            "write_lock_timeout": busy_timeout / 1000,
        },
    }
    if not is_memory:
        # Đặt cấu hình QueuePool tường minh thay vì dùng mặc định của SQLAlchemy.
        engine_kwargs.update(
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_timeout=pool_timeout,
        )

    engine = create_engine(database_url, **engine_kwargs)

    if not is_memory:
        # Bật WAL một lần lúc khởi tạo DB file; bỏ qua :memory:.
        @event.listens_for(engine, "first_connect")
        def enable_wal_mode(
            connection: sqlite3.Connection,
            _record: object,
        ) -> None:
            cursor = connection.cursor()
            try:
                cursor.execute(f"PRAGMA busy_timeout = {busy_timeout}")
                cursor.execute("PRAGMA journal_mode = WAL")
                cursor.fetchone()
            finally:
                cursor.close()

    # PRAGMA áp dụng riêng cho từng connection, nên cấu hình ngay khi mở mới.
    @event.listens_for(engine, "connect")
    def configure_connection(
        connection: sqlite3.Connection,
        _record: object,
    ) -> None:
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON")
            # Thời gian chờ khóa ghi tính bằng mili giây, mặc định 5 giây.
            cursor.execute(f"PRAGMA busy_timeout = {busy_timeout}")
            # Giữ độ bền ghi đầy đủ (FULL = 2) trên mọi connection.
            cursor.execute("PRAGMA synchronous = FULL")
        finally:
            cursor.close()

    return engine


engine = create_db_engine(
    DATABASE_URL,
    busy_timeout=int(os.getenv("SQLITE_BUSY_TIMEOUT_MS", str(DEFAULT_BUSY_TIMEOUT_MS))),
    pool_size=int(os.getenv("DB_POOL_SIZE", str(DEFAULT_POOL_SIZE))),
    max_overflow=int(os.getenv("DB_MAX_OVERFLOW", str(DEFAULT_MAX_OVERFLOW))),
    pool_timeout=_parse_pool_timeout(os.getenv("DB_POOL_TIMEOUT", str(DEFAULT_POOL_TIMEOUT))),
)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Tạo bộ cấp DB Session để repository sử dụng."""
    return sessionmaker(
        bind=engine,
        # Repository chủ động flush khi cần ghi dữ liệu.
        autoflush=False,
        # Giữ dữ liệu ORM đã nạp sau khi commit.
        expire_on_commit=False,
    )
