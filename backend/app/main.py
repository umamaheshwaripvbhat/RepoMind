"""FastAPI application entrypoint for RepoMind."""

from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_v1_router
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    if settings.app_env == "production":
        jwt_secret = settings.jwt_secret_key.get_secret_value()
        if "dev-only" in jwt_secret or len(jwt_secret) < 32:
            raise RuntimeError(
                "JWT_SECRET_KEY must be a strong 32+ character secret in production."
            )

    app = FastAPI(
        title=f"{settings.app_name} API",
        version=settings.app_version,
        description=(
            "AI-powered Codebase Intelligence Platform using Advanced RAG, "
            "Hybrid Retrieval, and Graph-Based Code Analysis."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
    )

    register_exception_handlers(app)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID", "Last-Event-ID"],
    )

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next) -> Response:
        request_id = request.headers.get("X-Request-ID") or f"req_{uuid4().hex[:12]}"
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    app.include_router(api_v1_router)
    return app


app = create_app()
