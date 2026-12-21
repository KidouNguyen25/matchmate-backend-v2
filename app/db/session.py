import os
import sqlite3

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./app.db")


def _is_memory_database(url: URL) -> bool:
    database = url.database
    if database in (None, ":memory:"):
        return True
    if database.startswith("file:") and ":memory:" in database:
        return True
    mode = url.query.get("mode")
    return mode == "memory" or (isinstance(mode, tuple) and "memory" in mode)


def create_db_engine(
    database_url: str,
    busy_timeout: int = 5000,
) -> Engine:
    """Tạo engine SQLite và cấu hình các connection."""
    # Kiểm đúng kiểu int để loại cả True/False.
    if type(busy_timeout) is not int or busy_timeout < 0:
        raise ValueError("busy_timeout must be a non-negative integer")

    engine = create_engine(
        database_url,
        connect_args={"check_same_thread": False},
    )

    if not _is_memory_database(engine.url):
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
    DATABASE_URL, busy_timeout=int(os.getenv("SQLITE_BUSY_TIMEOUT_MS", "5000"))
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
