"""FastAPI application entrypoint for CodePilot."""

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.exceptions import (
    CodePilotError,
    codepilot_exception_handler,
    http_exception_handler,
)
from app.core.logging import configure_logging
from app.db import Base, get_engine


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize logging and database schema on startup in dev/test."""
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.app_env in ("development", "test"):
        Base.metadata.create_all(bind=get_engine())
    yield


def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title="CodePilot API",
        version="0.1.0",
        description="Production-oriented AI software engineering platform",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_exception_handler(CodePilotError, codepilot_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(HTTPException, http_exception_handler)  # type: ignore[arg-type]
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    # Also expose top-level health & metrics for container probes
    app.include_router(api_router)
    return app


app = create_app()
