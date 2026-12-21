import pytest

from app import config


def test_dotenv_is_read_once_but_env_changes_still_apply(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[object] = []
    monkeypatch.setattr(config, "load_dotenv", lambda *args, **kwargs: calls.append(args))
    monkeypatch.setattr(config, "_dotenv_loaded", False)
    monkeypatch.setenv("JWT_SECRET_KEY", "a" * 32)
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "10")

    assert config.load_settings().access_token_expire_seconds == 600

    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "20")

    assert config.load_settings().access_token_expire_seconds == 1200
    assert len(calls) == 1
