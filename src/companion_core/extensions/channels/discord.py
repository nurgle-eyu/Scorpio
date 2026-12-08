"""Official Discord Bot Gateway/Interaction/REST channel adapter."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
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
    resolve_env_secret,
)
from companion_core.extensions.config import DiscordChannelConfig

DISCORD_MAX_TEXT_LEN = 2000

SignatureVerifier = Callable[[str, str, bytes, str], bool]


def _strip_discord_mention(text: str, bot_user_id: str) -> tuple[str, bool]:
    if not bot_user_id:
        return text.strip(), False
    pattern = re.compile(rf"<@!?{re.escape(bot_user_id)}>")
    mentioned = bool(pattern.search(text))
    return pattern.sub("", text).strip(), mentioned


class DiscordAdapter(ChannelAdapter):
    """Discord `MESSAGE_CREATE` / Interaction webhook adapter + Bot REST sender."""

    channel_name = "discord"

    def __init__(
        self,
        config: DiscordChannelConfig | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
        signature_verifier: SignatureVerifier | None = None,
    ) -> None:
        self.config = config or DiscordChannelConfig()
        self._signature_verifier = signature_verifier
        super().__init__(
            enabled=self.config.enabled,
            companion_id=self.config.companion_id,
            timeout_sec=self.config.timeout_sec,
            http_client=http_client,
        )

    def immediate_challenge_response(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        if payload.get("type") == 1:
            return {"type": 1}
        return None

    def verify_incoming(self, headers: Mapping[str, str], raw_body: bytes) -> bool:
        if not self.config.public_key_hex:
            return False
        sig = (get_header_ci(headers, "x-signature-ed25519") or "").strip()
        ts = (get_header_ci(headers, "x-signature-timestamp") or "").strip()
        if not sig or not ts:
            return False
        if self._signature_verifier is not None:
            return bool(self._signature_verifier(self.config.public_key_hex, ts, raw_body, sig))
        # Try optional pynacl Ed25519 verification if installed; fail-closed if invalid/unavailable
        try:
            from nacl.signing import VerifyKey  # type: ignore[import-not-found]

            verify_key = VerifyKey(bytes.fromhex(self.config.public_key_hex))
            verify_key.verify(ts.encode("utf-8") + raw_body, bytes.fromhex(sig))
            return True
        except Exception:
            return False

    def parse_incoming(self, payload: dict[str, Any]) -> InboundChannelEvent | None:
        # Handle Discord Interaction PING
        if payload.get("type") == 1:
            return None

        # Normalize either Gateway MESSAGE_CREATE (`d` or direct) or Interaction payload
        msg_obj = payload.get("d") if isinstance(payload.get("d"), dict) else payload
        if not isinstance(msg_obj, dict):
            return None

        author = msg_obj.get("author")
        if not isinstance(author, dict):
            member = msg_obj.get("member")
            author = member.get("user") if isinstance(member, dict) else None
        if not isinstance(author, dict) or author.get("bot") is True:
            return None

        user_id = str(author.get("id") or "").strip()
        channel_id = str(msg_obj.get("channel_id") or "").strip()
        if not user_id or not channel_id:
            return None

        if self.config.allowed_channel_ids and channel_id not in self.config.allowed_channel_ids:
            return None

        guild_id = str(msg_obj.get("guild_id") or "").strip()
        chat_type = "group" if guild_id else "private"

        raw_content = str(msg_obj.get("content") or "").strip()
        if not raw_content and isinstance(msg_obj.get("data"), dict):
            # Slash command option extraction
            options = msg_obj["data"].get("options") or []
            if options and isinstance(options[0], dict):
                raw_content = str(options[0].get("value") or "").strip()
        if not raw_content:
            return None

        stripped, mentioned = _strip_discord_mention(raw_content, self.config.bot_user_id)
        if chat_type == "group" and self.config.require_mention_in_guild:
            mentions = msg_obj.get("mentions") or []
            mention_ids = {
                str(m.get("id")) for m in mentions if isinstance(m, dict) and m.get("id")
            }
            bot_id = self.config.bot_user_id
            if bot_id and not mentioned and bot_id not in mention_ids:
                return None

        cleaned, mode, workspace_id = parse_mode_and_workspace(stripped)
        if not cleaned:
            return None

        msg_id = str(msg_obj.get("id") or "dc_msg")
        return InboundChannelEvent(
            channel=self.channel_name,
            event_id=f"dc_{msg_id}",
            companion_id=self.companion_id,
            session_id=build_safe_session_id(self.channel_name, chat_type, channel_id, user_id),
            user_id=user_id,
            chat_id=channel_id,
            chat_type=chat_type,  # type: ignore[arg-type]
            content=cleaned,
            mode=mode,
            workspace_id=workspace_id,
            reply_to_message_id=msg_id,
            metadata={"guild_id": guild_id},
        )

    def format_outbound(
        self,
        event: InboundChannelEvent,
        bubbles: Sequence[OutputBubble],
    ) -> list[OutboundChannelMessage]:
        messages: list[OutboundChannelMessage] = []
        out_idx = 0
        for bubble in bubbles:
            for chunk in chunk_text_for_platform(bubble.content.strip(), DISCORD_MAX_TEXT_LEN):
                payload: dict[str, Any] = {"content": chunk}
                if out_idx == 0 and event.reply_to_message_id:
                    payload["message_reference"] = {"message_id": event.reply_to_message_id}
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
        url = f"{base}/channels/{event.chat_id}/messages"
        headers = {
            "Authorization": f"Bot {bot_token}",
            "Content-Type": "application/json",
        }
        client = self._client()
        results: list[ChannelDeliveryResult] = []
        for item in formatted:
            if not self.enabled:
                break
            try:
                resp = await client.post(url, json=item.payload, headers=headers)
                resp.raise_for_status()
                body = resp.json() if resp.content else {}
                msg_id = str(body.get("id")) if isinstance(body, dict) and body.get("id") else None
                results.append(
                    ChannelDeliveryResult(
                        channel=self.channel_name,
                        delivered=True,
                        bubble_index=item.bubble_index,
                        remote_message_id=msg_id,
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
