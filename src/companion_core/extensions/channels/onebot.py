"""OneBot v11 (QQ / NapCat / Lagrange) channel adapter."""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from companion_core.core.types import OutputBubble
from companion_core.extensions.channels.base import (
    ChannelAdapter,
    ChannelDeliveryResult,
    InboundChannelEvent,
    OutboundChannelMessage,
    build_safe_session_id,
    get_header_ci,
    parse_mode_and_workspace,
    resolve_env_secret,
)
from companion_core.extensions.config import OneBotChannelConfig

_CQ_AT_RE = re.compile(r"\[CQ:at,qq=([^,\]]+)[^\]]*\]")
_CQ_TAG_RE = re.compile(r"\[CQ:[^\]]+\]")


def _extract_onebot_text(
    raw_message: Any,
    *,
    bot_self_id: str,
) -> tuple[str, bool]:
    """Extract plain text and whether the bot was @mentioned from OneBot string or segments."""
    mentioned = False
    if isinstance(raw_message, list):
        parts: list[str] = []
        for seg in raw_message:
            if not isinstance(seg, dict):
                continue
            seg_type = str(seg.get("type") or "")
            data = seg.get("data") if isinstance(seg.get("data"), dict) else {}
            if seg_type == "text":
                parts.append(str(data.get("text") or ""))
            elif seg_type == "at":
                qq = str(data.get("qq") or "").strip()
                if bot_self_id and qq == bot_self_id:
                    mentioned = True
        return "".join(parts).strip(), mentioned

    text = str(raw_message or "")
    for match in _CQ_AT_RE.finditer(text):
        if bot_self_id and match.group(1).strip() == bot_self_id:
            mentioned = True
    cleaned = _CQ_TAG_RE.sub("", text).strip()
    return cleaned, mentioned


class OneBotV11Adapter(ChannelAdapter):
    """Standard OneBot v11 HTTP Webhook + HTTP API adapter for QQ/NapCat/Lagrange."""

    channel_name = "onebot"

    def __init__(
        self,
        config: OneBotChannelConfig | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.config = config or OneBotChannelConfig()
        super().__init__(
            enabled=self.config.enabled,
            companion_id=self.config.companion_id,
            timeout_sec=self.config.timeout_sec,
            http_client=http_client,
        )

    def verify_incoming(self, headers: Mapping[str, str], raw_body: bytes) -> bool:
        secret = resolve_env_secret(self.config.webhook_secret_env)
        if not secret:
            return False
        sig_header = (get_header_ci(headers, "x-signature") or "").strip()
        if not sig_header.lower().startswith("sha1="):
            return False
        provided = sig_header[5:].strip().lower()
        expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha1).hexdigest().lower()
        return hmac.compare_digest(provided, expected)

    def parse_incoming(self, payload: dict[str, Any]) -> InboundChannelEvent | None:
        if payload.get("post_type") != "message":
            return None

        msg_type = str(payload.get("message_type") or "").strip()
        if msg_type not in {"private", "group"}:
            return None

        self_id = str(payload.get("self_id") or self.config.bot_self_id or "").strip()
        user_id = str(payload.get("user_id") or "").strip()
        if not user_id or (self_id and user_id == self_id):
            return None

        if self.config.allowed_user_ids and user_id not in self.config.allowed_user_ids:
            return None

        group_id = str(payload.get("group_id") or "").strip() if msg_type == "group" else ""
        if msg_type == "group":
            if not group_id:
                return None
            if self.config.allowed_group_ids and group_id not in self.config.allowed_group_ids:
                return None

        raw_msg = payload.get("message")
        if raw_msg is None:
            raw_msg = payload.get("raw_message")
        plain_text, mentioned = _extract_onebot_text(raw_msg, bot_self_id=self_id)
        if not plain_text:
            return None
        if msg_type == "group" and self.config.require_at_in_group and not mentioned:
            return None

        cleaned, mode, workspace_id = parse_mode_and_workspace(plain_text)
        if not cleaned:
            return None

        chat_id = group_id if msg_type == "group" else user_id
        msg_id = str(payload.get("message_id") or payload.get("time") or "ob_msg")
        ts_val = payload.get("time")
        received_at = (
            datetime.fromtimestamp(float(ts_val), tz=UTC)
            if isinstance(ts_val, (int, float))
            else None
        )
        return InboundChannelEvent(
            channel=self.channel_name,
            event_id=f"ob_{msg_id}",
            companion_id=self.companion_id,
            session_id=build_safe_session_id(self.channel_name, msg_type, chat_id, user_id),
            user_id=user_id,
            chat_id=chat_id,
            chat_type=msg_type,  # type: ignore[arg-type]
            content=cleaned,
            mode=mode,
            workspace_id=workspace_id,
            reply_to_message_id=msg_id,
            received_at=received_at,
            metadata={"group_id": group_id, "self_id": self_id},
        )

    def format_outbound(
        self,
        event: InboundChannelEvent,
        bubbles: Sequence[OutputBubble],
    ) -> list[OutboundChannelMessage]:
        messages: list[OutboundChannelMessage] = []
        for bubble in bubbles:
            text = bubble.content.strip()
            if not text:
                continue
            if event.chat_type == "group":
                payload: dict[str, Any] = {
                    "group_id": int(event.chat_id) if event.chat_id.isdigit() else event.chat_id,
                    "message": text,
                    "auto_escape": False,
                }
            else:
                payload = {
                    "user_id": int(event.chat_id) if event.chat_id.isdigit() else event.chat_id,
                    "message": text,
                    "auto_escape": False,
                }
            messages.append(
                OutboundChannelMessage(
                    channel=self.channel_name,
                    target_chat_id=event.chat_id,
                    chat_type=event.chat_type,
                    bubble_index=bubble.bubble_index,
                    content=text,
                    delay_ms=bubble.delay_ms,
                    reply_to_message_id=(
                        event.reply_to_message_id if bubble.bubble_index == 0 else None
                    ),
                    payload=payload,
                )
            )
        return messages

    async def send_outbound(
        self,
        event: InboundChannelEvent,
        bubbles: Sequence[OutputBubble],
    ) -> list[ChannelDeliveryResult]:
        formatted = self.format_outbound(event, bubbles)
        if not formatted:
            return []

        base = self.config.api_base_url.rstrip("/")
        endpoint = "/send_group_msg" if event.chat_type == "group" else "/send_private_msg"
        url = f"{base}{endpoint}"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if access_token := resolve_env_secret(self.config.access_token_env):
            headers["Authorization"] = f"Bearer {access_token}"

        results: list[ChannelDeliveryResult] = []
        client = self._client()
        for item in formatted:
            if not self.enabled:
                break
            try:
                resp = await client.post(url, json=item.payload, headers=headers)
                resp.raise_for_status()
                body = resp.json() if resp.content else {}
                ok = isinstance(body, dict) and body.get("status", "ok") == "ok"
                msg_id = (
                    str((body.get("data") or {}).get("message_id"))
                    if isinstance(body, dict) and isinstance(body.get("data"), dict)
                    else None
                )
                results.append(
                    ChannelDeliveryResult(
                        channel=self.channel_name,
                        delivered=ok,
                        bubble_index=item.bubble_index,
                        remote_message_id=msg_id,
                        error=None if ok else str(body),
                    )
                )
            except Exception as exc:
                results.append(
                    ChannelDeliveryResult(
                        channel=self.channel_name,
                        delivered=False,
                        bubble_index=item.bubble_index,
                        error=str(exc),
                    )
                )
        return results
