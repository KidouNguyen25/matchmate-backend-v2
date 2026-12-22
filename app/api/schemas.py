from datetime import datetime
from typing import Annotated, Any

from pydantic import AfterValidator, AwareDatetime, BaseModel, BeforeValidator

from app.domain.time_rules import to_utc


def parse_iso_datetime(value):
    """Không nhận Unix timestamp; JSON phải gửi datetime ISO 8601 có timezone."""
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            raise ValueError("Thời gian phải là ISO 8601 có múi giờ") from None
    if not isinstance(value, datetime):
        raise ValueError("Thời gian phải là ISO 8601 có múi giờ")
    return value


def reject_nul(value: str) -> str:
    """SQLite coi NUL là hết chuỗi khi kiểm độ dài, nên chặn trước khi ghi."""
    if "\x00" in value:
        raise ValueError("Không được chứa ký tự NUL")
    return value


UtcDatetime = Annotated[AwareDatetime, BeforeValidator(parse_iso_datetime), AfterValidator(to_utc)]


class ErrorPayload(BaseModel):
    code: str
    message: str
    details: dict[str, Any]
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorPayload
