"""FastAPI service layer (OpenAI-compatible, WebSocket, REST management & debug API)."""

from companion_core.server.app import create_app
from companion_core.server.auth import AuthPrincipal, AuthRegistry, validate_bind_host
from companion_core.server.runtime import CompanionServerRuntime

__all__ = [
    "AuthPrincipal",
    "AuthRegistry",
    "CompanionServerRuntime",
    "create_app",
    "validate_bind_host",
]
