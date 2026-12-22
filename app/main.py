"""Application entry point for MatchMate."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from sqlalchemy import inspect, select

from app.api.body_limit import BodyLimitMiddleware
from app.api.cors import configure_cors
from app.api.error_handlers import make_error_response, register_error_handlers
from app.db.base import Base
from app.db.models import (
    IdempotencyKeyModel,
    MatchingRequestModel,
    ParticipationModel,
    SessionModel,
    UserModel,
    VenueModel,
)
from app.db.session import create_session_factory, engine
from app.features.auth.admission import create_auth_admission
from app.features.auth.dependencies import (
    provide_login_service,
    provide_registration_service,
    provide_token_issuer,
)
from app.features.auth.middleware import JwtMiddleware
from app.features.auth.rate_limit import create_auth_limiter
from app.features.auth.router import create_auth_router, create_login_router
from app.features.discovery.dependencies import provide_discovery_service
from app.features.discovery.router import create_discovery_router
from app.features.sessions.participation_router import router as participation_router
from app.features.sessions.session_router import router as session_router

_session_factory = create_session_factory(engine)
REQUIRED_TABLES = frozenset(
    {
        UserModel.__tablename__,
        VenueModel.__tablename__,
        SessionModel.__tablename__,
        ParticipationModel.__tablename__,
        MatchingRequestModel.__tablename__,
        IdempotencyKeyModel.__tablename__,
    }
)


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    # Cấu hình sai thì dừng ngay lúc khởi động; mỗi lần khởi động có bộ đếm mới.
    application.state.auth_limiter = create_auth_limiter()
    application.state.auth_admission = create_auth_admission()
    yield
    application.state.auth_admission.shutdown()
    engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        lifespan=lifespan,
        title="MatchMate",
        version="0.0.1",
        description="MatchMate Phase 2 backend.",
    )
    app.add_middleware(JwtMiddleware)
    app.add_middleware(BodyLimitMiddleware)
    configure_cors(app)

    register_error_handlers(app)

    app.include_router(create_auth_router(provide_registration_service))
    app.include_router(
        create_login_router(
            provide_login_service,
            provide_token_issuer,
        )
    )
    app.include_router(create_discovery_router(provide_discovery_service))
    app.include_router(session_router)
    app.include_router(participation_router)

    # Hai endpoint này là async để không phải chờ thread pool khi API đang tải cao.
    @app.get("/health", tags=["Technical"], summary="Application liveness")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/live", tags=["Technical"], summary="Application liveness probe")
    async def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(
        "/health/ready",
        tags=["Technical"],
        summary="Application readiness probe",
        response_model=dict[str, str],
        responses={503: {"description": "Database is not ready"}},
    )
    def health_ready(request: Request) -> Any:
        ready = False
        try:
            with _session_factory() as session:
                existing_tables = set(inspect(session.connection()).get_table_names())
                if REQUIRED_TABLES.issubset(existing_tables):
                    # Đọc thử từng bảng để phát hiện thiếu cột hoặc bảng không truy vấn được.
                    for table in Base.metadata.sorted_tables:
                        session.execute(select(table).limit(1))
                    ready = True
        except Exception:
            ready = False
        if not ready:
            return make_error_response(
                request,
                status_code=503,
                code="SERVICE_UNAVAILABLE",
                message="Cơ sở dữ liệu chưa sẵn sàng",
                headers={"Retry-After": "1"},
            )
        return {"status": "ok"}

    return app


app = create_app()
