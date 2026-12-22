import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import IdempotencyKeyModel
from app.domain.errors import DomainError


@dataclass(frozen=True)
class StoredIdempotentResponse:
    status_code: int
    body: str


def normalize_idempotency_key(raw_key: str | None) -> str | None:
    """Chuẩn hóa header Idempotency-Key; từ chối chuỗi rỗng hoặc vượt 255 ký tự."""
    if raw_key is None:
        return None
    key = raw_key.strip()
    if not key or len(key) > 255:
        raise DomainError("VALIDATION_ERROR", "Idempotency-Key không hợp lệ")
    return key


def hash_request_body(payload: Any) -> str:
    """Tính SHA-256 hex digest từ JSON body đã chuẩn hóa."""
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class SqlAlchemyIdempotencyStore:
    """Tra cứu và lưu phản hồi theo Idempotency-Key trong cùng transaction ghi."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_or_purge_expired(
        self,
        *,
        user_id: int | None,
        method: str,
        path: str,
        key: str,
        request_hash: str,
        now: datetime,
    ) -> StoredIdempotentResponse | None:
        # Dọn key hết hạn của mọi người dùng để bảng không tăng mãi.
        self._session.execute(
            delete(IdempotencyKeyModel).where(IdempotencyKeyModel.expires_at <= now)
        )

        user_filter = (
            IdempotencyKeyModel.user_id.is_(None)
            if user_id is None
            else IdempotencyKeyModel.user_id == user_id
        )
        record = self._session.scalar(
            select(IdempotencyKeyModel).where(
                user_filter,
                IdempotencyKeyModel.method == method,
                IdempotencyKeyModel.path == path,
                IdempotencyKeyModel.key == key,
            )
        )
        if record is None:
            return None

        if record.request_hash != request_hash:
            raise DomainError(
                "IDEMPOTENCY_KEY_REUSED",
                "Idempotency-Key đã được dùng với nội dung khác",
            )

        return StoredIdempotentResponse(
            status_code=record.response_status,
            body=record.response_body,
        )

    def save(
        self,
        *,
        user_id: int | None,
        method: str,
        path: str,
        key: str,
        request_hash: str,
        status_code: int,
        body: str,
        now: datetime,
    ) -> None:
        self._session.add(
            IdempotencyKeyModel(
                key=key,
                user_id=user_id,
                method=method,
                path=path,
                request_hash=request_hash,
                response_status=status_code,
                response_body=body,
                created_at=now,
            )
        )
        self._session.flush()
