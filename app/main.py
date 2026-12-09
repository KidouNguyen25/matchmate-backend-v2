"""Application entry point for MatchMate."""

from fastapi import FastAPI

from app.api.cors import configure_cors
from app.api.error_handlers import register_error_handlers
from app.features.auth.dependencies import (
    provide_login_service,
    provide_registration_service,
    provide_token_issuer,
)
from app.features.auth.middleware import JwtMiddleware
from app.features.auth.router import create_auth_router, create_login_router
from app.features.discovery.dependencies import provide_discovery_service
from app.features.discovery.router import create_discovery_router
from app.features.sessions.participation_router import router as participation_router
from app.features.sessions.session_router import router as session_router


def create_app() -> FastAPI:
    application = FastAPI(
        title="MatchMate",
        version="0.0.1",
        description="MatchMate Phase 2 backend.",
    )
    application.add_middleware(JwtMiddleware)
    configure_cors(application)

    register_error_handlers(application)

    application.include_router(create_auth_router(provide_registration_service))
    application.include_router(
        create_login_router(
            provide_login_service,
            provide_token_issuer,
        )
    )
    application.include_router(create_discovery_router(provide_discovery_service))
    application.include_router(session_router)
    application.include_router(participation_router)

    @application.get("/health", tags=["Technical"], summary="Application liveness")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return application


app = create_app()
