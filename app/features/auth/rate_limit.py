"""Giới hạn tần suất đăng nhập và đăng ký theo IP, lưu trong bộ nhớ tiến trình."""

import math
import os
import time
from collections import OrderedDict, deque
from collections.abc import Callable

from fastapi import Request

DEFAULT_PER_MINUTE = 20
WINDOW_SECONDS = 60.0
MAX_TRACKED_KEYS = 10_000


class RateLimitedError(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("rate limited")
        self.retry_after = retry_after


class SlidingWindowLimiter:
    def __init__(
        self,
        limit: int,
        window: float = WINDOW_SECONDS,
        max_keys: int = MAX_TRACKED_KEYS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = limit
        self._window = window
        self._max_keys = max_keys
        self._clock = clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def check(self, key: str) -> None:
        if self._limit == 0:
            return
        now = self._clock()
        hits = self._hits.get(key)
        if hits is None:
            if len(self._hits) >= self._max_keys:
                self._evict(now)
            hits = self._hits[key] = deque()
        while hits and now - hits[0] >= self._window:
            hits.popleft()
        if len(hits) >= self._limit:
            raise RateLimitedError(max(1, math.ceil(self._window - (now - hits[0]))))
        hits.append(now)

    def _evict(self, now: float) -> None:
        # Bỏ các IP đã hết cửa sổ; nếu vẫn đầy thì bỏ IP cũ nhất để bộ nhớ không tăng vô hạn.
        for key in [k for k, h in self._hits.items() if not h or now - h[-1] >= self._window]:
            del self._hits[key]
        while len(self._hits) >= self._max_keys:
            self._hits.popitem(last=False)


def create_auth_limiter() -> SlidingWindowLimiter:
    raw = os.environ.get("AUTH_RATE_LIMIT_PER_MINUTE", str(DEFAULT_PER_MINUTE))
    try:
        limit = int(raw)
    except ValueError:
        limit = -1
    if limit < 0:
        raise ValueError("AUTH_RATE_LIMIT_PER_MINUTE must be a non-negative integer (0 disables)")
    return SlidingWindowLimiter(limit)


def auth_rate_limit(scope: str) -> Callable[[Request], None]:
    async def dependency(request: Request) -> None:
        limiter = getattr(request.app.state, "auth_limiter", None)
        if limiter is None:
            limiter = request.app.state.auth_limiter = create_auth_limiter()
        client = request.client.host if request.client else "unknown"
        limiter.check(f"{scope}:{client}")

    return dependency
