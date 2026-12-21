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


def test_login_burst_isolated_from_reads(client, monkeypatch, game_data, auth_headers) -> None:
    entered = threading.Event()
    release = threading.Event()

    class BlockingHasher(dependencies.Argon2PasswordHasher):
        def verify(self, password: str, password_hash: str) -> bool:
            result = super().verify(password, password_hash)
            # Keep the worker occupied until both read endpoints have responded.
            entered.set()
            assert release.wait(10)
            return result

    monkeypatch.setattr(dependencies, "Argon2PasswordHasher", BlockingHasher)
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_MINUTE", "0")
    monkeypatch.setattr(client.app.state, "auth_limiter", None)
    admission = AuthAdmission(concurrency=1, max_waiting=0)
    monkeypatch.setattr(client.app.state, "auth_admission", admission)
    account = {
        "email": "burst@example.com",
        "password": "correct-password",
        "display_name": "Burst",
        "skill_level": "NEWBIE",
        "gender": "MALE",
    }
    assert client.post("/auth/register", json=account).status_code == 201
    body = {"email": account["email"], "password": "wrong-password"}
    headers = auth_headers(game_data["host"])
    paths = {route.path for route in client.app.routes if hasattr(route, "path")}
    health_path = "/health/live" if "/health/live" in paths else "/health"

    try:
        with ThreadPoolExecutor(max_workers=5) as pool:
            first = pool.submit(client.post, "/auth/login", json=body)
            try:
                assert entered.wait(5)
                # Exceed the default IP budget to prove that only the bulkhead rejects requests.
                burst = [pool.submit(client.post, "/auth/login", json=body) for _ in range(24)]
                started = time.perf_counter()
                assert client.get(health_path).status_code == 200
                assert client.get("/sessions", headers=headers).status_code == 200
                assert time.perf_counter() - started < 1
                for task in burst:
                    response = task.result(timeout=5)
                    assert response.status_code == 503
                    assert response.json()["error"]["code"] == "AUTH_OVERLOADED"
                    assert response.headers["Retry-After"] == "1"
                assert not first.done()
            finally:
                release.set()
            assert first.result(timeout=5).status_code == 401
            assert client.post("/auth/login", json=body).status_code == 401
    finally:
        admission.shutdown()
