import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.features.auth import dependencies
from app.features.auth.admission import AuthAdmission, AuthOverloadedError, create_auth_admission


def test_admission_limits_concurrent_runs() -> None:
    async def scenario() -> int:
        admission = AuthAdmission(concurrency=2, max_waiting=10, queue_timeout=5)
        lock = threading.Lock()
        state = {"running": 0, "peak": 0}

        def work() -> None:
            with lock:
                state["running"] += 1
                state["peak"] = max(state["peak"], state["running"])
            time.sleep(0.05)
            with lock:
                state["running"] -= 1

        await asyncio.gather(*(admission.run(work) for _ in range(6)))
        admission.shutdown()
        return state["peak"]

    assert asyncio.run(scenario()) == 2


def test_admission_rejects_when_queue_is_full_or_too_slow() -> None:
    async def scenario() -> None:
        release = threading.Event()
        admission = AuthAdmission(concurrency=1, max_waiting=1, queue_timeout=0.1)
        busy = asyncio.create_task(admission.run(release.wait, 5))
        await asyncio.sleep(0.05)

        waiter = asyncio.create_task(admission.run(lambda: None))
        await asyncio.sleep(0.02)
        with pytest.raises(AuthOverloadedError):
            await admission.run(lambda: None)  # hàng đợi đầy
        with pytest.raises(AuthOverloadedError):
            await waiter  # chờ quá hạn

        release.set()
        await busy
        admission.shutdown()

    asyncio.run(scenario())


def test_permit_is_kept_until_work_really_finishes_after_cancel() -> None:
    async def scenario() -> None:
        release = threading.Event()
        admission = AuthAdmission(concurrency=1, max_waiting=0, queue_timeout=0.1)
        task = asyncio.create_task(admission.run(release.wait, 5))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.sleep(0.05)

        with pytest.raises(AuthOverloadedError):
            await admission.run(lambda: None)  # thread vẫn đang chạy nên chưa có lượt trống

        release.set()
        await asyncio.sleep(0.1)
        assert await admission.run(lambda: "ok") == "ok"
        admission.shutdown()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "name,value",
    [
        ("AUTH_MAX_CONCURRENT", "0"),
        ("AUTH_MAX_WAITING", "abc"),
        ("AUTH_QUEUE_TIMEOUT_SECONDS", "-1"),
    ],
)
def test_invalid_admission_settings_stop_startup(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        create_auth_admission()


class SlowHasher:
    def hash(self, password: str) -> str:
        time.sleep(0.6)
        return f"slow:{password}"

    def verify(self, password: str, password_hash: str | None) -> bool:
        time.sleep(0.6)
        return False


def test_login_burst_returns_503_while_health_stays_fast(client, monkeypatch) -> None:
    monkeypatch.setattr(dependencies, "Argon2PasswordHasher", SlowHasher)
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_MINUTE", "0")
    client.app.state.auth_limiter = None
    admission = AuthAdmission(concurrency=1, max_waiting=0, queue_timeout=0.1)
    client.app.state.auth_admission = admission
    body = {"email": "nobody@example.com", "password": "whatever-password"}

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            first = pool.submit(client.post, "/auth/login", json=body)
            time.sleep(0.2)
            others = [pool.submit(client.post, "/auth/login", json=body) for _ in range(3)]

            started = time.perf_counter()
            health = client.get("/health")
            health_seconds = time.perf_counter() - started

            statuses = [r.result().status_code for r in others]
            overloaded = [r.result() for r in others]
            assert first.result().status_code == 401
    finally:
        admission.shutdown()

    assert health.status_code == 200
    assert health_seconds < 0.4
    assert statuses == [503, 503, 503]
    assert overloaded[0].json()["error"]["code"] == "AUTH_OVERLOADED"
    assert overloaded[0].headers["Retry-After"] == "1"
