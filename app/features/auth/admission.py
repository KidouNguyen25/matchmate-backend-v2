"""Vách ngăn (bulkhead) cho đăng nhập và đăng ký.

Băm Argon2 tốn 64 MiB và khoảng 84 ms CPU mỗi lần. Giới hạn số lượt chạy cùng lúc
và cho chúng một thread pool riêng để đợt đăng nhập dồn dập không làm nghẹt các API khác.
"""

import asyncio
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

from fastapi import Request

T = TypeVar("T")

DEFAULT_CONCURRENCY = 4
DEFAULT_MAX_WAITING = 32
DEFAULT_QUEUE_TIMEOUT_SECONDS = 2.0


class AuthOverloadedError(Exception):
    def __init__(self, retry_after: int = 1) -> None:
        super().__init__("auth overloaded")
        self.retry_after = retry_after


class AuthAdmission:
    def __init__(
        self,
        concurrency: int = DEFAULT_CONCURRENCY,
        max_waiting: int = DEFAULT_MAX_WAITING,
        queue_timeout: float = DEFAULT_QUEUE_TIMEOUT_SECONDS,
    ) -> None:
        self._semaphore = asyncio.Semaphore(concurrency)
        self._executor = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="auth")
        self._max_waiting = max_waiting
        self._queue_timeout = queue_timeout
        self._waiting = 0

    async def run(self, func: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        # Còn lượt trống thì vào ngay; hết lượt thì chỉ cho xếp hàng tới giới hạn.
        if self._semaphore.locked() and self._waiting >= self._max_waiting:
            raise AuthOverloadedError()

        self._waiting += 1
        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=self._queue_timeout)
        except asyncio.TimeoutError:
            raise AuthOverloadedError() from None
        finally:
            self._waiting -= 1

        loop = asyncio.get_running_loop()
        try:
            future = self._executor.submit(lambda: func(*args, **kwargs))
        except BaseException:
            self._semaphore.release()
            raise
        # Chỉ trả lượt khi công việc thật sự xong, kể cả khi client đã ngắt kết nối.
        future.add_done_callback(lambda _: loop.call_soon_threadsafe(self._semaphore.release))
        return await asyncio.wrap_future(future)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


def _positive_number(name: str, default: str, cast: Callable[[str], Any]) -> Any:
    try:
        value = cast(os.environ.get(name, default))
    except ValueError:
        value = 0
    if value <= 0:
        raise ValueError(f"{name} must be a positive number")
    return value


def create_auth_admission() -> AuthAdmission:
    return AuthAdmission(
        concurrency=_positive_number("AUTH_MAX_CONCURRENT", str(DEFAULT_CONCURRENCY), int),
        max_waiting=_positive_number("AUTH_MAX_WAITING", str(DEFAULT_MAX_WAITING), int),
        queue_timeout=_positive_number(
            "AUTH_QUEUE_TIMEOUT_SECONDS", str(DEFAULT_QUEUE_TIMEOUT_SECONDS), float
        ),
    )


def get_auth_admission(request: Request) -> AuthAdmission:
    admission = getattr(request.app.state, "auth_admission", None)
    if admission is None:
        admission = request.app.state.auth_admission = create_auth_admission()
    return admission
