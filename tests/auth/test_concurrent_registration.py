from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import UserModel
from app.domain.enums import Gender, SkillLevel
from app.features.auth import dependencies
from app.features.auth.contracts import EmailAlreadyExistsError
from app.features.auth.service import AuthService


class SynchronizedHasher:
    """Force both requests past the preflight read before either insert."""

    def __init__(self, barrier: Barrier) -> None:
        self.barrier = barrier

    def hash(self, password: str) -> str:
        self.barrier.wait(timeout=10)
        return f"test-hash:{password}"

    def verify(self, password: str, password_hash: str | None) -> bool:
        return password_hash == f"test-hash:{password}"


def test_concurrent_registration_same_email_creates_exactly_one_user(
    monkeypatch: pytest.MonkeyPatch,
    db_session_factory: sessionmaker[Session],
) -> None:
    monkeypatch.setattr(dependencies, "_session_factory", db_session_factory)
    barrier = Barrier(2)

    def register() -> str:
        service = AuthService(
            dependencies.TransactionalAuthRepository(),
            SynchronizedHasher(barrier),
        )
        try:
            user = service.register(
                email=" RACE@example.com ",
                password="same-password",
                display_name="Race",
                skill_level=SkillLevel.TB,
                gender=Gender.MALE,
            )
            return f"created:{user.id}"
        except EmailAlreadyExistsError:
            return "duplicate"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: register(), range(2)))

    assert sorted(result.split(":")[0] for result in results) == ["created", "duplicate"]

    with db_session_factory() as session:
        count = session.scalar(
            select(func.count()).select_from(UserModel).where(UserModel.email == "race@example.com")
        )
    assert count == 1
