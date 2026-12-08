"""Standard IM ChannelAdapter base contract, DTOs, and runtime dispatcher."""

from __future__ import annotations

import hashlib
import os
import re
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, model_validator

from companion_core.core.types import IncomingMessage, InteractionMode, OutputBubble
from companion_core.extensions.config import ExtensionDisabledError
from companion_core.safety.sandbox import SandboxViolationError, validate_identifier

_SAFE_TOKEN_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_MODE_CMD_RE = re.compile(r"^/(chat|rp|writing)(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)
_WS_CMD_RE = re.compile(r"^/ws\s+([a-zA-Z0-9][a-zA-Z0-9_-]{0,63})(?:\s+(.*))?$", re.DOTALL)


def get_header_ci(headers: Mapping[str, str], name: str) -> str | None:
    """Case-insensitive HTTP header lookup."""
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return None


def resolve_env_secret(env_name: str) -> str | None:
    """Resolve a credential exclusively from environment variables."""
    if not env_name or not env_name.strip():
        return None
    val = os.getenv(env_name.strip(), "").strip()
    return val or None


def redact_secret_text(text: str, *secrets: str | None) -> str:
    """Scrub secret values from outbound exception/error strings before logging or returning."""
    cleaned = text
    for sec in secrets:
        if sec and sec in cleaned:
            cleaned = cleaned.replace(sec, "[REDACTED]")
    return cleaned


def build_safe_session_id(channel: str, chat_type: str, chat_id: str, user_id: str) -> str:
    """Derive a sandbox-safe, per-user/per-chat deterministic session_id (<= 64 chars)."""
    raw_key = f"{channel}:{chat_type}:{chat_id}:{user_id}"
    cleaned_parts = [
        _SAFE_TOKEN_RE.sub("_", part).strip("_") or "x"
        for part in (channel, chat_type, chat_id, user_id)
    ]
    candidate = "_".join(cleaned_parts)
    if len(candidate) <= 64 and candidate[0].isalnum():
        try:
            return validate_identifier(candidate, label="session_id")
        except SandboxViolationError:
            pass
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:16]
    prefix = _SAFE_TOKEN_RE.sub("", channel.lower())[:12] or "chan"
    return f"{prefix}_{chat_type}_{digest}"


def parse_mode_and_workspace(
    text: str,
    *,
    default_mode: InteractionMode = InteractionMode.CHAT,
) -> tuple[str, InteractionMode, str | None]:
    """Extract optional `/chat|/rp|/writing` or `/ws <id>` prefix commands cleanly."""
    cleaned = text.strip()
    mode = default_mode
    workspace_id: str | None = None

    if match := _MODE_CMD_RE.match(cleaned):
        raw_mode = match.group(1).lower()
        mode = (
            InteractionMode.RP
            if raw_mode == "rp"
            else InteractionMode.WRITING
            if raw_mode == "writing"
            else InteractionMode.CHAT
        )
        cleaned = (match.group(2) or "").strip()

    if ws_match := _WS_CMD_RE.match(cleaned):
        workspace_id = validate_identifier(ws_match.group(1), label="workspace_id")
        cleaned = (ws_match.group(2) or "").strip()
        if mode == InteractionMode.CHAT:
            mode = InteractionMode.WRITING

    return cleaned, mode, workspace_id


def chunk_text_for_platform(text: str, max_chars: int) -> list[str]:
    """Split oversized bubble text into platform-compliant slices without dropping content."""
    if max_chars <= 0 or len(text) <= max_chars:
        return [text] if text else []
    chunks: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= max_chars:
            chunks.append(remaining)
            break
        split_at = remaining.rfind("\n", 0, max_chars)
        if split_at < max_chars // 2:
            split_at = remaining.rfind(" ", 0, max_chars)
        if split_at < max_chars // 2:
            split_at = max_chars
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    return [c for c in chunks if c]


class InboundChannelEvent(BaseModel):
    """Normalized incoming IM message event routed into Companion Core."""

    channel: str
    event_id: str
    companion_id: str
    session_id: str
    user_id: str
    chat_id: str
    chat_type: Literal["private", "group"]
    content: str
    mode: InteractionMode = InteractionMode.CHAT
    workspace_id: str | None = None
    reply_to_message_id: str | None = None
    received_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def isolate_creative_mode(self) -> InboundChannelEvent:
        if self.mode != InteractionMode.CHAT and self.workspace_id is None:
            digest = hashlib.sha256(self.session_id.encode("utf-8")).hexdigest()[:24]
            self.workspace_id = f"{self.mode.value}_{digest}"
        return self


class OutboundChannelMessage(BaseModel):
    """Formatted platform-specific outbound bubble message."""

    channel: str
    target_chat_id: str
    chat_type: Literal["private", "group"]
    bubble_index: int
    content: str
    delay_ms: int = 0
    reply_to_message_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class ChannelDeliveryResult(BaseModel):
    """Delivery receipt for one outbound bubble."""

    channel: str
    delivered: bool
    bubble_index: int
    remote_message_id: str | None = None
    error: str | None = None


class ChannelDispatchReport(BaseModel):
    """End-to-end summary of processing one channel webhook/event."""

    channel: str
    accepted: bool
    reason: str = "ok"
    turn_id: str | None = None
    inbound: InboundChannelEvent | None = None
    deliveries: list[ChannelDeliveryResult] = Field(default_factory=list)


class ChannelAdapter(ABC):
    """Abstract base class for pluggable IM channel adapters."""

    channel_name: str = "base"

    def __init__(
        self,
        *,
        enabled: bool = False,
        companion_id: str = "linwan",
        timeout_sec: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.enabled = enabled
        self.companion_id = validate_identifier(companion_id, label="companion_id")
        self.timeout_sec = timeout_sec
        self._external_client = http_client is not None
        self._http_client = http_client

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=self.timeout_sec)
        return self._http_client

    @abstractmethod
    def verify_incoming(self, headers: Mapping[str, str], raw_body: bytes) -> bool:
        """Verify inbound request authenticity and reject missing verifier credentials."""

    @abstractmethod
    def parse_incoming(self, payload: dict[str, Any]) -> InboundChannelEvent | None:
        """Normalize platform webhook payload into `InboundChannelEvent` (or None to ignore)."""

    @abstractmethod
    def format_outbound(
        self,
        event: InboundChannelEvent,
        bubbles: Sequence[OutputBubble],
    ) -> list[OutboundChannelMessage]:
        """Convert Companion Core output bubbles into platform outbound payloads."""

    @abstractmethod
    async def send_outbound(
        self,
        event: InboundChannelEvent,
        bubbles: Sequence[OutputBubble],
    ) -> list[ChannelDeliveryResult]:
        """Deliver formatted bubbles to the remote IM platform."""

    def immediate_challenge_response(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Optional synchronous platform handshake (e.g. Discord Interaction PING)."""
        return None

    def to_incoming_message(self, event: InboundChannelEvent) -> IncomingMessage:
        """Convert normalized channel event into core `IncomingMessage` DTO."""
        return IncomingMessage(
            msg_id=event.event_id,
            companion_id=event.companion_id,
            session_id=event.session_id,
            content=event.content,
            mode=event.mode,
            workspace_id=event.workspace_id,
            received_at=event.received_at,
        )

    async def close(self) -> None:
        if self._http_client is not None and not self._external_client:
            await self._http_client.aclose()
            self._http_client = None


TurnExecutor = Callable[[InboundChannelEvent], Awaitable[tuple[str, list[OutputBubble]]]]


class ChannelDispatcher:
    """Routes verified IM channel events into CompanionServerRuntime (or custom executor)."""

    def __init__(
        self,
        adapters: Mapping[str, ChannelAdapter] | None = None,
        *,
        runtime: Any | None = None,
        turn_executor: TurnExecutor | None = None,
    ) -> None:
        self._adapters: dict[str, ChannelAdapter] = dict(adapters or {})
        self.runtime = runtime
        self._turn_executor = turn_executor

    def register(self, adapter: ChannelAdapter) -> None:
        self._adapters[adapter.channel_name] = adapter

    def unregister(self, channel_name: str) -> None:
        self._adapters.pop(channel_name, None)

    def get(self, channel_name: str) -> ChannelAdapter | None:
        return self._adapters.get(channel_name)

    def list_adapters(self) -> dict[str, ChannelAdapter]:
        return dict(self._adapters)

    async def _run_turn(self, event: InboundChannelEvent) -> tuple[str, list[OutputBubble]]:
        if self._turn_executor is not None:
            return await self._turn_executor(event)
        if self.runtime is None:
            raise RuntimeError("ChannelDispatcher requires either `runtime` or `turn_executor`.")
        ctx, _trace = await self.runtime.run_turn(
            companion_id=event.companion_id,
            session_id=event.session_id,
            content=event.content,
            mode=event.mode,
            workspace_id=event.workspace_id,
            raw_msg_ids=[event.event_id],
        )
        return ctx.turn.turn_id, list(ctx.output_bubbles)

    async def dispatch_webhook(
        self,
        channel_name: str,
        payload: dict[str, Any],
        *,
        headers: Mapping[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> ChannelDispatchReport:
        """Authenticate, parse, execute turn, and send multi-bubble reply for one IM event."""
        adapter = self._adapters.get(channel_name)
        if adapter is None or not adapter.enabled:
            raise ExtensionDisabledError(
                f"Channel adapter '{channel_name}' is disabled or not registered."
            )

        body_bytes = raw_body if raw_body is not None else b""
        hdrs = headers or {}
        if not adapter.verify_incoming(hdrs, body_bytes):
            return ChannelDispatchReport(
                channel=channel_name,
                accepted=False,
                reason="invalid_signature_or_token",
            )

        event = adapter.parse_incoming(payload)
        if event is None:
            return ChannelDispatchReport(
                channel=channel_name,
                accepted=True,
                reason="ignored_event",
            )

        turn_id, bubbles = await self._run_turn(event)
        if not adapter.enabled:
            return ChannelDispatchReport(
                channel=channel_name,
                accepted=True,
                reason="channel_disabled_during_turn",
                turn_id=turn_id,
            )
        deliveries = await adapter.send_outbound(event, bubbles)
        if not adapter.enabled:
            reason = "channel_disabled_during_delivery"
        elif not deliveries:
            reason = "no_reply"
        elif all(item.delivered for item in deliveries):
            reason = "delivered"
        else:
            reason = "delivery_failed"
        return ChannelDispatchReport(
            channel=channel_name,
            accepted=True,
            reason=reason,
            turn_id=turn_id,
            inbound=event,
            deliveries=deliveries,
        )

    async def close(self) -> None:
        for adapter in self._adapters.values():
            await adapter.close()


def create_channel_webhook_router(dispatcher: ChannelDispatcher) -> APIRouter:
    """Build an optional FastAPI APIRouter for IM webhook ingestion (mounted opt-in only)."""
    router = APIRouter(prefix="/extensions/channels", tags=["extensions-channels"])

    @router.post("/{channel_name}/webhook")
    async def channel_webhook(channel_name: str, request: Request) -> dict[str, Any]:
        adapter = dispatcher.get(channel_name)
        if adapter is None or not adapter.enabled:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Channel '{channel_name}' is not enabled.",
            )

        raw_body = await request.body()
        if not adapter.verify_incoming(request.headers, raw_body):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Channel webhook signature or token verification failed.",
            )

        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON webhook body.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Webhook payload must be a JSON object.")

        challenge = adapter.immediate_challenge_response(payload)
        if challenge is not None:
            return challenge

        report = await dispatcher.dispatch_webhook(
            channel_name,
            payload,
            headers=request.headers,
            raw_body=raw_body,
        )
        return report.model_dump()

    return router
