"""FastAPI application factory wiring auth, CORS, runtime lifespan, and all Phase 2 routes."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.protocols import MCPBridge, ModelRouter
from companion_core.server.auth import AuthPrincipal, AuthRegistry, validate_bind_host
from companion_core.server.routes_api import router as api_router
from companion_core.server.routes_openai import router as openai_router
from companion_core.server.routes_ws import router as ws_router
from companion_core.server.runtime import CompanionServerRuntime


def create_app(
    config: AppConfig | None = None,
    *,
    model_router: ModelRouter | None = None,
    mcp_bridge: MCPBridge | None = None,
    clock: VirtualClock | None = None,
    principals: Sequence[AuthPrincipal] = (),
) -> FastAPI:
    """Create a configured, fail-closed FastAPI application for Companion Core."""
    cfg = config or AppConfig()
    validate_bind_host(cfg.server.host, allow_non_loopback=cfg.server.allow_non_loopback)

    runtime = CompanionServerRuntime(
        cfg,
        model_router=model_router,
        mcp_bridge=mcp_bridge,
        clock=clock,
    )
    registry = AuthRegistry.from_server_config(cfg.server, extra_principals=principals)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await runtime.shutdown()

    app = FastAPI(
        title="Companion Core Server",
        version="0.1.0",
        lifespan=_lifespan,
    )
    app.state.config = cfg
    app.state.runtime = runtime
    app.state.auth_registry = registry

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.server.effective_allowed_origins(),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-API-Key",
            "X-Session-Id",
            "X-Mode",
            "X-Workspace-Id",
        ],
    )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(openai_router)
    app.include_router(api_router)
    app.include_router(ws_router)
    return app
