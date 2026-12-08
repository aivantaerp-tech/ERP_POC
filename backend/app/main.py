"""FastAPI application (modular monolith)."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.db import dispose_engine
from app.core.errors import install_error_handlers
from app.core.logging import setup_logging
from app.core.middleware import BodySizeLimitMiddleware, RequestContextMiddleware

API = "/api/v1"


def create_app() -> FastAPI:
    settings = get_settings()   # fails fast if ERP_JWT_SECRET is missing/short
    setup_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await dispose_engine()

    api = FastAPI(
        title="ERP API", version="1.0.0", lifespan=lifespan,
        openapi_url=f"{API}/openapi.json",
        docs_url=None if settings.is_production else "/api/docs",
        redoc_url=None,
    )
    install_error_handlers(api)
    # Tokens travel in the Authorization header (no cookies), so credentials mode is not needed.
    api.add_middleware(BodySizeLimitMiddleware)
    api.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                       allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Request-ID"],
                       expose_headers=["X-Request-ID", "Content-Disposition"], max_age=600)
    api.add_middleware(RequestContextMiddleware)

    from app.platform.auth.router import router as auth_router
    from app.platform.admin.router import router as admin_router
    from app.platform.flex.router import router as flex_router
    from app.platform.workflow.router import router as wf_router
    from app.platform.notifications.router import router as ntf_router
    from app.platform.apihub.router import router as apihub_router
    from app.platform.imports.router import router as imp_router
    from app.platform.orgs.router import router as orgs_router
    from app.modules.gl.router import router as gl_router
    from app.modules.gl import workflow_hooks  # noqa: F401  (registers workflow callback)

    for r in (auth_router, admin_router, flex_router, wf_router, ntf_router, apihub_router, imp_router,
              orgs_router, gl_router):
        api.include_router(r, prefix=API)

    @api.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"status": "ok"}

    return api


app = create_app()
