from app.config import load_settings
from app.db.session import create_session_factory, engine
from app.db.unit_of_work import SqlAlchemyUnitOfWork
from app.domain.errors import DatabaseBusyError
from app.features.auth.contracts import NewUser, User, UserCredentials
from app.features.auth.repository import SqlAlchemyUserRepository
from app.features.auth.security import Argon2PasswordHasher
from app.features.auth.service import AuthService
from app.features.auth.tokens import JwtTokenIssuer

_session_factory = create_session_factory(engine)


class TransactionalAuthRepository:
    """Short, independent transactions around auth persistence operations."""

    def __init__(self) -> None:
        self.uow = SqlAlchemyUnitOfWork(
            session_factory=_session_factory,
            busy_error_factory=DatabaseBusyError,
        )

    def get_by_email(self, email: str) -> User | None:
        with self.uow.read():
            return SqlAlchemyUserRepository(self.uow.session).get_by_email(email)

    def get_credentials_by_email(self, email: str) -> UserCredentials | None:
        with self.uow.read():
            return SqlAlchemyUserRepository(self.uow.session).get_credentials_by_email(email)

    def get_by_id(self, user_id: int) -> User | None:
        with self.uow.read():
            return SqlAlchemyUserRepository(self.uow.session).get_by_id(user_id)

    def create(self, data: NewUser) -> User:
        with self.uow.write():
            user = SqlAlchemyUserRepository(self.uow.session).create(data)
            self.uow.commit()
            return user


def provide_registration_service() -> AuthService:
    return AuthService(TransactionalAuthRepository(), Argon2PasswordHasher())


def provide_login_service() -> AuthService:
    return AuthService(TransactionalAuthRepository(), Argon2PasswordHasher())


def provide_token_issuer() -> JwtTokenIssuer:
    settings = load_settings()
    return JwtTokenIssuer(
        secret_key=settings.jwt_secret_key,
        ttl_seconds=settings.access_token_expire_seconds,
    )


def lookup_authenticated_user(user_id: int) -> User | None:
    uow = SqlAlchemyUnitOfWork(
        session_factory=_session_factory,
        busy_error_factory=DatabaseBusyError,
    )

    with uow.read():
        return SqlAlchemyUserRepository(uow.session).get_by_id(user_id)
