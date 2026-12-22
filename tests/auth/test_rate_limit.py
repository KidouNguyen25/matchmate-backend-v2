from app.features.auth.rate_limit import RateLimitedError, SlidingWindowLimiter

LOGIN = {"email": "nobody@example.com", "password": "wrong-password"}


def test_limiter_blocks_after_limit_and_recovers():
    now = [0.0]
    limiter = SlidingWindowLimiter(2, window=60, clock=lambda: now[0])
    limiter.check("a")
    limiter.check("a")
    try:
        limiter.check("a")
    except RateLimitedError as error:
        assert error.retry_after == 60
    else:
        raise AssertionError("expected RateLimitedError")
    limiter.check("b")
    now[0] = 61
    limiter.check("a")


def test_limiter_bounds_tracked_keys():
    limiter = SlidingWindowLimiter(1, max_keys=3, clock=lambda: 0.0)
    for index in range(10):
        limiter.check(f"ip{index}")
    assert len(limiter._hits) <= 3


def test_limit_zero_disables():
    limiter = SlidingWindowLimiter(0)
    for _ in range(100):
        limiter.check("a")


def test_login_returns_429_with_retry_after(client, monkeypatch):
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_MINUTE", "2")
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, raise_server_exceptions=False) as limited:
        assert limited.post("/auth/login", json=LOGIN).status_code == 401
        assert limited.post("/auth/login", json=LOGIN).status_code == 401
        blocked = limited.post("/auth/login", json=LOGIN)
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "RATE_LIMITED"
        assert int(blocked.headers["Retry-After"]) >= 1
        assert "wrong-password" not in blocked.text


def test_register_has_separate_budget_from_login(client, monkeypatch):
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_MINUTE", "1")
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, raise_server_exceptions=False) as limited:
        assert limited.post("/auth/login", json=LOGIN).status_code == 401
        assert limited.post("/auth/login", json=LOGIN).status_code == 429
        assert limited.post("/auth/register", json={}).status_code == 422
        assert limited.post("/auth/register", json={}).status_code == 429


def test_login_password_longer_than_128_is_rejected(client):
    response = client.post("/auth/login", json={"email": "a@example.com", "password": "x" * 129})
    assert response.status_code == 422
    assert "x" * 129 not in response.text


def test_oversized_body_is_rejected_by_content_length(client):
    response = client.post("/auth/login", content=b"x" * (64 * 1024 + 1))
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "REQUEST_TOO_LARGE"


def test_oversized_chunked_body_is_rejected(client):
    def chunks():
        for _ in range(65):
            yield b"x" * 1024
        yield b"x" * 1024

    response = client.post("/auth/login", content=chunks())
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "REQUEST_TOO_LARGE"
