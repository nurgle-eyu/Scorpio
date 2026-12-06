"""Caller authentication, per-companion authorization, loopback & browser Origin enforcement."""

from __future__ import annotations

import hmac
import ipaddress
import os
import secrets
from collections.abc import Sequence
from dataclasses import dataclass, field

from fastapi import HTTPException, Request, WebSocket, status

from companion_core.config import ServerConfig

_LOOPBACK_HOSTNAMES = {"127.0.0.1", "localhost", "::1"}
_WS_SUBPROTOCOL_PREFIX = "companion.bearer."


def is_loopback_host(host: str) -> bool:
    cleaned = host.strip().lower().strip("[]")
    if cleaned in _LOOPBACK_HOSTNAMES:
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def validate_bind_host(host: str, *, allow_non_loopback: bool = False) -> str:
    """Enforce loopback-only binding by default unless explicitly opted in."""
    if not is_loopback_host(host) and not allow_non_loopback:
        raise ValueError(
            f"Refusing to bind non-loopback host {host!r} without explicit "
            "server.allow_non_loopback=True."
        )
    return host


@dataclass(frozen=True)
class AuthPrincipal:
    """Authenticated caller identity with companion-level and scope-level permissions."""

    name: str
    token: str = field(repr=False)
    allowed_companions: frozenset[str] = field(default_factory=lambda: frozenset({"*"}))
    scopes: frozenset[str] = field(default_factory=lambda: frozenset({"chat", "admin", "debug"}))

    def can_access_companion(self, companion_id: str) -> bool:
        return "*" in self.allowed_companions or companion_id in self.allowed_companions

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes

    def has_any_scope(self, scopes: Sequence[str]) -> bool:
        return any(scope in self.scopes for scope in scopes)


class AuthRegistry:
    """Fail-closed token & origin verification registry."""

    def __init__(
        self,
        principals: Sequence[AuthPrincipal] = (),
        *,
        allowed_origins: Sequence[str] = (),
    ) -> None:
        self._principals: list[AuthPrincipal] = [p for p in principals if p.token]
        self.allowed_origins: set[str] = {
            origin.strip().rstrip("/").lower()
            for origin in allowed_origins
            if origin.strip()
        }
        self.ephemeral_owner_token: str | None = None
        if not self._principals:
            # Fail-closed: generate a random per-process token rather than allowing open access
            generated = secrets.token_urlsafe(32)
            self.ephemeral_owner_token = generated
            self._principals.append(
                AuthPrincipal(
                    name="ephemeral_owner",
                    token=generated,
                    allowed_companions=frozenset({"*"}),
                    scopes=frozenset({"chat", "admin", "debug"}),
                )
            )

    @classmethod
    def from_server_config(
        cls,
        server_cfg: ServerConfig,
        *,
        extra_principals: Sequence[AuthPrincipal] = (),
    ) -> AuthRegistry:
        principals: list[AuthPrincipal] = list(extra_principals)
        for token_cfg in server_cfg.auth_tokens:
            resolved = token_cfg.resolve_token()
            if resolved:
                principals.append(
                    AuthPrincipal(
                        name=token_cfg.name,
                        token=resolved,
                        allowed_companions=frozenset(token_cfg.allowed_companions),
                        scopes=frozenset(token_cfg.scopes),
                    )
                )
        # Convenience fallback: if no auth_tokens entries matched, check COMPANION_SERVER_TOKEN
        if not principals:
            fallback = os.getenv("COMPANION_SERVER_TOKEN", "").strip()
            if fallback:
                principals.append(
                    AuthPrincipal(
                        name="owner",
                        token=fallback,
                        allowed_companions=frozenset({"*"}),
                        scopes=frozenset({"chat", "admin", "debug"}),
                    )
                )
        return cls(
            principals=principals,
            allowed_origins=server_cfg.effective_allowed_origins(),
        )

    def verify_token(self, raw_token: str | None) -> AuthPrincipal | None:
        if not raw_token:
            return None
        candidate = raw_token.strip()
        if not candidate:
            return None
        for principal in self._principals:
            if hmac.compare_digest(principal.token, candidate):
                return principal
        return None

    def is_origin_allowed(self, origin: str | None) -> bool:
        """Verify browser Origin header against strict allowlist (empty allowed for SDKs)."""
        if origin is None or not origin.strip():
            return True
        normalized = origin.strip().rstrip("/").lower()
        return normalized in self.allowed_origins


def extract_http_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip() or None
    api_key = request.headers.get("x-api-key", "").strip()
    if api_key:
        return api_key
    return None


def extract_ws_token(websocket: WebSocket) -> tuple[str | None, str | None]:
    """Extract token from WS headers, `Sec-WebSocket-Protocol`, or query param.

    Returns `(token, accepted_subprotocol)`.
    """
    auth_header = websocket.headers.get("authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip() or None, None

    api_key = websocket.headers.get("x-api-key", "").strip()
    if api_key:
        return api_key, None

    proto_header = websocket.headers.get("sec-websocket-protocol", "")
    for proto in (p.strip() for p in proto_header.split(",") if p.strip()):
        if proto.startswith(_WS_SUBPROTOCOL_PREFIX):
            tok = proto[len(_WS_SUBPROTOCOL_PREFIX) :].strip()
            if tok:
                return tok, proto

    query_token = websocket.query_params.get("token", "").strip()
    if query_token:
        return query_token, None

    return None, None


def authenticate_http_request(
    request: Request,
    registry: AuthRegistry,
    *,
    required_scopes: Sequence[str] = (),
    companion_id: str | None = None,
) -> AuthPrincipal:
    """Authenticate an HTTP request, verify browser Origin if present, and enforce RBAC."""
    origin = request.headers.get("origin")
    if origin and not registry.is_origin_allowed(origin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Untrusted browser Origin rejected.",
        )

    token = extract_http_token(request)
    principal = registry.verify_token(token)
    if principal is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authentication credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if required_scopes and not principal.has_any_scope(required_scopes):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Caller '{principal.name}' lacks required scope ({'/'.join(required_scopes)}).",
        )

    if companion_id is not None and not principal.can_access_companion(companion_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Caller '{principal.name}' is not authorized to access companion "
                f"'{companion_id}'."
            ),
        )

    return principal


def authorize_websocket(
    websocket: WebSocket,
    registry: AuthRegistry,
    *,
    companion_id: str,
    required_scope: str = "chat",
) -> tuple[AuthPrincipal | None, str | None, str | None]:
    """Validate Origin, token, scope, and companion access BEFORE accepting a WebSocket.

    Returns `(principal, selected_subprotocol, rejection_reason)`.
    """
    origin = websocket.headers.get("origin")
    if origin and not registry.is_origin_allowed(origin):
        return None, None, "Untrusted Origin"

    token, subprotocol = extract_ws_token(websocket)
    principal = registry.verify_token(token)
    if principal is None:
        return None, None, "Unauthorized"

    if not principal.has_scope(required_scope):
        return None, None, "Forbidden scope"

    if not principal.can_access_companion(companion_id):
        return None, None, "Forbidden companion"

    return principal, subprotocol, None
