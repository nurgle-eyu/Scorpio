"""Compliant Enterprise WeChat (WeCom) Group Robot Webhook / Official Callback adapter.

Explicitly complies with AGENTS.md §2.2: personal WeChat reverse-engineering
protocols (itchat, wxauto, wxhook, etc.) are strictly forbidden.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from companion_core.core.types import OutputBubble
from companion_core.extensions.channels.base import (
    ChannelAdapter,
    ChannelDeliveryResult,
    InboundChannelEvent,
    OutboundChannelMessage,
    build_safe_session_id,
    chunk_text_for_platform,
    get_header_ci,
    parse_mode_and_workspace,
    redact_secret_text,
    resolve_env_secret,
)
from companion_core.extensions.config import WeComChannelConfig

WECOM_MAX_TEXT_LEN = 1800


class WeComWebhookAdapter(ChannelAdapter):
    """Official Enterprise WeChat (WeCom) Group Robot Webhook adapter."""

    channel_name = "wecom"

    def __init__(
        self,
        config: WeComChannelConfig | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.config = config or WeComChannelConfig()
        super().__init__(
            enabled=self.config.enabled,
            companion_id=self.config.companion_id,
            timeout_sec=self.config.timeout_sec,
            http_client=http_client,
        )

    def verify_incoming(self, headers: Mapping[str, str], raw_body: bytes) -> bool:
        callback_token = resolve_env_secret(self.config.callback_token_env)
        if not callback_token:
            return False
        provided = (get_header_ci(headers, "x-wecom-signature") or "").strip().lower()
        timestamp = (get_header_ci(headers, "x-wecom-timestamp") or "").strip()
        nonce = (get_header_ci(headers, "x-wecom-nonce") or "").strip()
        if not provided or not timestamp or not nonce:
            return False
        parts = sorted([callback_token, timestamp, nonce])
        expected = hashlib.sha1("".join(parts).encode("utf-8")).hexdigest().lower()
        return hmac.compare_digest(provided, expected)

    def parse_incoming(self, payload: dict[str, Any]) -> InboundChannelEvent | None:
        msg_type = str(payload.get("msgtype") or payload.get("MsgType") or "").lower()
        if msg_type != "text":
            return None

        text_obj = payload.get("text")
        raw_text = (
            str(text_obj.get("content") or "")
            if isinstance(text_obj, dict)
            else str(payload.get("Content") or "")
        ).strip()
        if not raw_text:
            return None

        user_id = str(
            payload.get("from_user") or payload.get("FromUserName") or ""
        ).strip()
        chat_id = str(payload.get("chatid") or payload.get("ChatId") or user_id).strip()
        if not user_id or not chat_id:
            return None

        cleaned, mode, workspace_id = parse_mode_and_workspace(raw_text)
        if not cleaned:
            return None

        chat_type = "group" if (payload.get("chatid") or payload.get("ChatId")) else "private"
        msg_id = str(payload.get("msgid") or payload.get("MsgId") or "wecom_msg")
        return InboundChannelEvent(
            channel=self.channel_name,
            event_id=f"wc_{msg_id}",
            companion_id=self.companion_id,
            session_id=build_safe_session_id(self.channel_name, chat_type, chat_id, user_id),
            user_id=user_id,
            chat_id=chat_id,
            chat_type=chat_type,  # type: ignore[arg-type]
            content=cleaned,
            mode=mode,
            workspace_id=workspace_id,
            reply_to_message_id=msg_id,
        )

    def format_outbound(
        self,
        event: InboundChannelEvent,
        bubbles: Sequence[OutputBubble],
    ) -> list[OutboundChannelMessage]:
        messages: list[OutboundChannelMessage] = []
        out_idx = 0
        for bubble in bubbles:
            for chunk in chunk_text_for_platform(bubble.content.strip(), WECOM_MAX_TEXT_LEN):
                messages.append(
                    OutboundChannelMessage(
                        channel=self.channel_name,
                        target_chat_id=event.chat_id,
                        chat_type=event.chat_type,
                        bubble_index=out_idx,
                        content=chunk,
                        delay_ms=bubble.delay_ms if out_idx == bubble.bubble_index else 250,
                        payload={
                            "msgtype": "text",
                            "text": {"content": chunk},
                        },
                    )
                )
                out_idx += 1
        return messages

    async def send_outbound(
        self,
        event: InboundChannelEvent,
        bubbles: Sequence[OutputBubble],
    ) -> list[ChannelDeliveryResult]:
        formatted = self.format_outbound(event, bubbles)
        if not formatted:
            return []

        webhook_key = resolve_env_secret(self.config.webhook_key_env)
        if not webhook_key:
            return [
                ChannelDeliveryResult(
                    channel=self.channel_name,
                    delivered=False,
                    bubble_index=item.bubble_index,
                    error=f"Missing env credential '{self.config.webhook_key_env}'.",
                )
                for item in formatted
            ]

        base = self.config.api_base_url.rstrip("/")
        url = f"{base}/cgi-bin/webhook/send?key={webhook_key}"
        client = self._client()
        results: list[ChannelDeliveryResult] = []
        for item in formatted:
            if not self.enabled:
                break
            try:
                resp = await client.post(url, json=item.payload)
                resp.raise_for_status()
                body = resp.json() if resp.content else {}
                ok = isinstance(body, dict) and body.get("errcode", 0) == 0
                results.append(
                    ChannelDeliveryResult(
                        channel=self.channel_name,
                        delivered=ok,
                        bubble_index=item.bubble_index,
                        error=None if ok else str(body),
                    )
                )
            except Exception as exc:
                results.append(
                    ChannelDeliveryResult(
                        channel=self.channel_name,
                        delivered=False,
                        bubble_index=item.bubble_index,
                        error=redact_secret_text(str(exc), webhook_key),
                    )
                )
        return results
