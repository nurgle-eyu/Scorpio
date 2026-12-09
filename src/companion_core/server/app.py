"""FastAPI application factory wiring auth, CORS, static Web UI, runtime lifespan, and routes."""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from companion_core import __version__
from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.protocols import MCPBridge, ModelRouter
from companion_core.server.auth import AuthPrincipal, AuthRegistry, validate_bind_host
from companion_core.server.routes_api import router as api_router
from companion_core.server.routes_openai import router as openai_router
from companion_core.server.routes_ws import router as ws_router
from companion_core.server.runtime import CompanionServerRuntime


def resolve_web_dir(custom_web_dir: Path | None = None) -> Path | None:
    """Locate the static single-page Web UI directory (zero Node runtime required)."""
    candidates: list[Path] = []
    if custom_web_dir is not None:
        candidates.append(Path(custom_web_dir))
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "web")
    candidates.extend(
        [
            Path(__file__).resolve().parents[3] / "web",
            Path.cwd() / "web",
        ]
    )
    for candidate in candidates:
        if candidate.is_dir() and (candidate / "index.html").is_file():
            return candidate.resolve()
    return None


def create_app(
    config: AppConfig | None = None,
    *,
    model_router: ModelRouter | None = None,
    mcp_bridge: MCPBridge | None = None,
    clock: VirtualClock | None = None,
    principals: Sequence[AuthPrincipal] = (),
    web_dir: Path | None = None,
    config_path: Path | None = None,
    env_file: Path | None = None,
    model_test_client: httpx.AsyncClient | None = None,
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
        runtime.start_maintenance()
        try:
            yield
        finally:
            await runtime.shutdown()

    app = FastAPI(
        title="Companion Core Server",
        version=__version__,
        lifespan=_lifespan,
    )
    app.state.config = cfg
    app.state.runtime = runtime
    app.state.auth_registry = registry
    app.state.config_path = Path(config_path) if config_path is not None else Path("config.yaml")
    app.state.env_file = Path(env_file) if env_file is not None else Path(".env")
    app.state.model_test_client = model_test_client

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

    static_web = resolve_web_dir(web_dir)
    app.state.web_dir = static_web
    if static_web is not None:
        index_file = static_web / "index.html"

        @app.get("/", include_in_schema=False)
        async def serve_web_console() -> FileResponse:
            return FileResponse(
                index_file,
                media_type="text/html; charset=utf-8",
                headers={
                    "Cache-Control": "no-cache",
                    "X-Content-Type-Options": "nosniff",
                },
            )

        app.mount("/web", StaticFiles(directory=str(static_web)), name="web")

    return app
