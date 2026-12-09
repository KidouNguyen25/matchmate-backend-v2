"""Prevent the missing-account login path from skipping password verification."""

from unittest.mock import Mock

import pytest

from app.features.auth import security
from app.features.auth.contracts import (
    InvalidCredentialsError,
    PasswordHasher,
    UserCredentials,
    UserRepository,
)
from app.features.auth.service import AuthService


@pytest.mark.parametrize("credentials", [None, UserCredentials(1, "stored-hash")])
def test_failed_login_always_performs_one_password_verification(credentials):
    repository = Mock(spec=UserRepository)
    repository.get_credentials_by_email.return_value = credentials
    hasher = Mock(spec=PasswordHasher)
    hasher.verify.return_value = False
    service = AuthService(repository, hasher)

    with pytest.raises(InvalidCredentialsError):
        service.authenticate(email=" UNKNOWN@example.com ", password="incorrect-password")

    repository.get_credentials_by_email.assert_called_once_with("unknown@example.com")
    hasher.verify.assert_called_once_with(
        "incorrect-password", credentials.password_hash if credentials is not None else None
    )


def test_dummy_hash_is_verified_but_never_authenticates(monkeypatch):
    verify = Mock(wraps=security.verify_password)
    monkeypatch.setattr(security, "verify_password", verify)
    hasher = security.Argon2PasswordHasher()

    assert hasher.verify("matchmate-non-account-placeholder", None) is False
    verify.assert_called_once_with(
        "matchmate-non-account-placeholder", security._dummy_password_hash
    )
