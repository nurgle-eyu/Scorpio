"""Official Telegram Bot API channel adapter."""

from __future__ import annotations

import hmac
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
    chunk_text_for_platform,
    get_header_ci,
    parse_mode_and_workspace,
    redact_secret_text,
    resolve_env_secret,
)
from companion_core.extensions.config import TelegramChannelConfig

TELEGRAM_MAX_TEXT_LEN = 4096


class TelegramAdapter(ChannelAdapter):
    """Telegram Bot API webhook parser and `sendMessage` multi-bubble sender."""

    channel_name = "telegram"

    def __init__(
        self,
        config: TelegramChannelConfig | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.config = config or TelegramChannelConfig()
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
        provided = (get_header_ci(headers, "x-telegram-bot-api-secret-token") or "").strip()
        if not provided:
            return False
        return hmac.compare_digest(provided, secret)

    def parse_incoming(self, payload: dict[str, Any]) -> InboundChannelEvent | None:
        msg = payload.get("message") or payload.get("edited_message")
        if not isinstance(msg, dict):
            return None

        sender = msg.get("from") if isinstance(msg.get("from"), dict) else {}
        if sender.get("is_bot") is True:
            return None
        user_id = str(sender.get("id") or "").strip()
        if not user_id:
            return None

        chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
        chat_id = str(chat.get("id") or "").strip()
        if not chat_id:
            return None
        if self.config.allowed_chat_ids and chat_id not in self.config.allowed_chat_ids:
            return None

        tg_chat_type = str(chat.get("type") or "private").lower()
        chat_type = "private" if tg_chat_type == "private" else "group"

        raw_text = str(msg.get("text") or msg.get("caption") or "").strip()
        if not raw_text:
            return None

        if chat_type == "group" and self.config.require_mention_in_group:
            bot_user = self.config.bot_username.lstrip("@").strip().lower()
            if bot_user and f"@{bot_user}" not in raw_text.lower():
                return None
            if bot_user:
                raw_text = raw_text.replace(f"@{self.config.bot_username.lstrip('@')}", "").strip()

        cleaned, mode, workspace_id = parse_mode_and_workspace(raw_text)
        if not cleaned:
            return None

        msg_id = str(msg.get("message_id") or payload.get("update_id") or "tg_msg")
        ts_val = msg.get("date")
        received_at = (
            datetime.fromtimestamp(float(ts_val), tz=UTC)
            if isinstance(ts_val, (int, float))
            else None
        )
        return InboundChannelEvent(
            channel=self.channel_name,
            event_id=f"tg_{msg_id}",
            companion_id=self.companion_id,
            session_id=build_safe_session_id(self.channel_name, chat_type, chat_id, user_id),
            user_id=user_id,
            chat_id=chat_id,
            chat_type=chat_type,  # type: ignore[arg-type]
            content=cleaned,
            mode=mode,
            workspace_id=workspace_id,
            reply_to_message_id=str(msg.get("message_id") or "") or None,
            received_at=received_at,
            metadata={"update_id": payload.get("update_id"), "tg_chat_type": tg_chat_type},
        )

    def format_outbound(
        self,
        event: InboundChannelEvent,
        bubbles: Sequence[OutputBubble],
    ) -> list[OutboundChannelMessage]:
        messages: list[OutboundChannelMessage] = []
        target_chat: int | str = (
            int(event.chat_id)
            if event.chat_id.lstrip("-").isdigit()
            else event.chat_id
        )
        out_idx = 0
        for bubble in bubbles:
            for chunk in chunk_text_for_platform(bubble.content.strip(), TELEGRAM_MAX_TEXT_LEN):
                payload: dict[str, Any] = {"chat_id": target_chat, "text": chunk}
                if (
                    out_idx == 0
                    and event.reply_to_message_id
                    and event.reply_to_message_id.isdigit()
                ):
                    payload["reply_to_message_id"] = int(event.reply_to_message_id)
                messages.append(
                    OutboundChannelMessage(
                        channel=self.channel_name,
                        target_chat_id=event.chat_id,
                        chat_type=event.chat_type,
                        bubble_index=out_idx,
                        content=chunk,
                        delay_ms=bubble.delay_ms if out_idx == bubble.bubble_index else 250,
                        reply_to_message_id=(
                            event.reply_to_message_id if out_idx == 0 else None
                        ),
                        payload=payload,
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

        bot_token = resolve_env_secret(self.config.bot_token_env)
        if not bot_token:
            return [
                ChannelDeliveryResult(
                    channel=self.channel_name,
                    delivered=False,
                    bubble_index=item.bubble_index,
                    error=f"Missing env credential '{self.config.bot_token_env}'.",
                )
                for item in formatted
            ]

        base = self.config.api_base_url.rstrip("/")
        url = f"{base}/bot{bot_token}/sendMessage"
        client = self._client()
        results: list[ChannelDeliveryResult] = []
        for item in formatted:
            if not self.enabled:
                break
            try:
                resp = await client.post(url, json=item.payload)
                resp.raise_for_status()
                body = resp.json() if resp.content else {}
                ok = isinstance(body, dict) and bool(body.get("ok", True))
                res_msg = body.get("result") if isinstance(body, dict) else None
                msg_id = (
                    str(res_msg.get("message_id"))
                    if isinstance(res_msg, dict) and res_msg.get("message_id") is not None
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
                        error=redact_secret_text(str(exc), bot_token),
                    )
                )
        return results
