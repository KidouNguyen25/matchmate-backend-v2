from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

_password_hash = PasswordHash((Argon2Hasher(),))
# A non-account placeholder, generated once using the same Argon2 policy.
_dummy_password_hash = _password_hash.hash("matchmate-non-account-placeholder")


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _password_hash.verify(password, password_hash)


class Argon2PasswordHasher:
    def hash(self, password: str) -> str:
        return hash_password(password)

    def verify(self, password: str, password_hash: str | None) -> bool:
        if password_hash is None:
            verify_password(password, _dummy_password_hash)
            return False
        return verify_password(password, password_hash)
