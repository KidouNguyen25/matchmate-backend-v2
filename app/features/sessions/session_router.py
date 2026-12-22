from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Path, Request, Response, status
from fastapi.security import HTTPBearer

from app.api.schemas import ErrorResponse
from app.db.idempotency import (
    SqlAlchemyIdempotencyStore,
    hash_request_body,
    normalize_idempotency_key,
)
from app.db.session import create_session_factory, engine
from app.db.unit_of_work import SqlAlchemyUnitOfWork
from app.domain.errors import DatabaseBusyError
from app.domain.ports import Clock
from app.domain.time_rules import SystemClock
from app.features.auth.repository import SqlAlchemyUserRepository
from app.features.sessions.session_repository import SqlAlchemySessionRepository
from app.features.sessions.session_schemas import CreateSessionRequest, SessionDetail
from app.features.sessions.session_service import SessionService

router = APIRouter(tags=["Sessions"])
_bearer = HTTPBearer(auto_error=False)
_session_factory = create_session_factory(engine)


@dataclass(frozen=True)
class CreateSessionContext:
    service: SessionService
    idempotency: SqlAlchemyIdempotencyStore
    clock: Clock


# Mở transaction ngay trong thread của endpoint. Nếu mở ở Depends dạng yield, endpoint phải xin
# thread thứ hai trong lúc giữ khóa/kết nối và có thể kẹt khi thread pool đã đầy.
@contextmanager
def provide_create_session_context() -> Iterator[CreateSessionContext]:
    uow = SqlAlchemyUnitOfWork(
        session_factory=_session_factory,
        busy_error_factory=DatabaseBusyError,
    )

    with uow.write():
        clock = SystemClock()
        yield CreateSessionContext(
            service=SessionService(
                sessions=SqlAlchemySessionRepository(uow.session),
                users=SqlAlchemyUserRepository(uow.session),
                clock=clock,
            ),
            idempotency=SqlAlchemyIdempotencyStore(uow.session),
            clock=clock,
        )
        uow.commit()


@contextmanager
def provide_create_session_service() -> Iterator[SessionService]:
    uow = SqlAlchemyUnitOfWork(
        session_factory=_session_factory,
        busy_error_factory=DatabaseBusyError,
    )

    with uow.write():
        yield SessionService(
            sessions=SqlAlchemySessionRepository(uow.session),
            users=SqlAlchemyUserRepository(uow.session),
            clock=SystemClock(),
        )
        uow.commit()


@contextmanager
def provide_read_session_service() -> Iterator[SessionService]:
    uow = SqlAlchemyUnitOfWork(
        session_factory=_session_factory,
        busy_error_factory=DatabaseBusyError,
    )

    with uow.read():
        yield SessionService(
            sessions=SqlAlchemySessionRepository(uow.session),
            users=SqlAlchemyUserRepository(uow.session),
            clock=SystemClock(),
        )


@router.post(
    "/sessions",
    status_code=status.HTTP_201_CREATED,
    response_model=SessionDetail,
    dependencies=[Depends(_bearer)],
    responses={
        401: {"model": ErrorResponse, "description": "UNAUTHORIZED"},
        404: {"model": ErrorResponse, "description": "VENUE_NOT_FOUND"},
        409: {"model": ErrorResponse, "description": "Xung đột nghiệp vụ"},
        422: {"model": ErrorResponse, "description": "Dữ liệu không hợp lệ"},
        503: {"model": ErrorResponse, "description": "DATABASE_BUSY"},
    },
)
def create_session(
    payload: CreateSessionRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Any:
    key = normalize_idempotency_key(idempotency_key)
    host_id = request.state.principal.id

    with provide_create_session_context() as context:
        if key is None:
            session_id = context.service.create(
                data=payload.to_input(),
                host_id=host_id,
            )
            return SessionDetail.model_validate(context.service.get_detail(session_id, host_id))

        now = context.clock.now()
        request_hash = hash_request_body(payload.model_dump(mode="json"))
        stored = context.idempotency.get_or_purge_expired(
            user_id=host_id,
            method="POST",
            path="/sessions",
            key=key,
            request_hash=request_hash,
            now=now,
        )
        if stored is not None:
            return Response(
                content=stored.body,
                status_code=stored.status_code,
                media_type="application/json",
            )

        session_id = context.service.create(
            data=payload.to_input(),
            host_id=host_id,
        )
        detail = SessionDetail.model_validate(context.service.get_detail(session_id, host_id))
        context.idempotency.save(
            user_id=host_id,
            method="POST",
            path="/sessions",
            key=key,
            request_hash=request_hash,
            status_code=status.HTTP_201_CREATED,
            body=detail.model_dump_json(),
            now=now,
        )
        return detail


@router.get(
    "/sessions/{session_id}",
    response_model=SessionDetail,
    dependencies=[Depends(_bearer)],
    responses={
        401: {"model": ErrorResponse, "description": "UNAUTHORIZED"},
        404: {"model": ErrorResponse, "description": "SESSION_NOT_FOUND"},
        422: {"model": ErrorResponse, "description": "VALIDATION_ERROR"},
        503: {"model": ErrorResponse, "description": "DATABASE_BUSY"},
    },
)
def get_session_detail(
    session_id: Annotated[int, Path(gt=0, le=9223372036854775807)],
    request: Request,
) -> SessionDetail:
    with provide_read_session_service() as service:
        return SessionDetail.model_validate(
            service.get_detail(session_id, request.state.principal.id)
        )


@router.delete(
    "/sessions/{session_id}",
    response_model=SessionDetail,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(_bearer)],
    responses={
        401: {"model": ErrorResponse, "description": "UNAUTHORIZED"},
        403: {"model": ErrorResponse, "description": "FORBIDDEN"},
        404: {"model": ErrorResponse, "description": "SESSION_NOT_FOUND"},
        409: {"model": ErrorResponse, "description": "SESSION_ALREADY_STARTED"},
        422: {"model": ErrorResponse, "description": "VALIDATION_ERROR"},
        503: {"model": ErrorResponse, "description": "DATABASE_BUSY"},
    },
)
def cancel_session(
    session_id: Annotated[int, Path(gt=0, le=9223372036854775807)],
    request: Request,
) -> SessionDetail:
    with provide_create_session_service() as service:
        return SessionDetail.model_validate(service.cancel(session_id, request.state.principal.id))
