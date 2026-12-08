"""Phase 4 tests: IM channel adapters (OneBot v11, Telegram, Discord, compliant WeCom)."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from companion_core.config import AppConfig
from companion_core.core.types import InteractionMode, OutputBubble
from companion_core.extensions.channels import (
    ChannelDispatcher,
    DiscordAdapter,
    OneBotV11Adapter,
    TelegramAdapter,
    WeComWebhookAdapter,
    create_channel_webhook_router,
)
from companion_core.extensions.config import (
    DiscordChannelConfig,
    ExtensionDisabledError,
    OneBotChannelConfig,
    TelegramChannelConfig,
    UnsafePluginConfigError,
    WeComChannelConfig,
    load_extensions_config,
)
from companion_core.llm.mock_router import MockModelRouter
from companion_core.server.runtime import CompanionServerRuntime


def test_enabled_webhooks_require_verification_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("COMPANION_ONEBOT_SECRET", raising=False)
    monkeypatch.delenv("COMPANION_TELEGRAM_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("COMPANION_WECOM_CALLBACK_TOKEN", raising=False)
    for adapter in (
        OneBotV11Adapter(OneBotChannelConfig(enabled=True)),
        TelegramAdapter(TelegramChannelConfig(enabled=True)),
        DiscordAdapter(DiscordChannelConfig(enabled=True)),
        WeComWebhookAdapter(WeComChannelConfig(enabled=True)),
    ):
        assert not adapter.verify_incoming({}, b"{}")


@pytest.mark.asyncio
async def test_onebot_v11_signature_parsing_and_multibubble_delivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "onebot-webhook-secret"
    access_token = "onebot-api-token"
    monkeypatch.setenv("COMPANION_ONEBOT_SECRET", secret)
    monkeypatch.setenv("COMPANION_ONEBOT_TOKEN", access_token)

    sent_requests: list[tuple[str, dict[str, Any], str | None]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        sent_requests.append(
            (
                str(request.url),
                json.loads(request.content.decode("utf-8")),
                request.headers.get("authorization"),
            )
        )
        return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": {"message_id": 901}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    adapter = OneBotV11Adapter(
        OneBotChannelConfig(
            enabled=True,
            companion_id="linwan",
            bot_self_id="10001",
            require_at_in_group=True,
        ),
        http_client=client,
    )
    try:
        payload = {
            "post_type": "message",
            "message_type": "group",
            "self_id": 10001,
            "user_id": 20002,
            "group_id": 30003,
            "message_id": 55,
            "message": [
                {"type": "at", "data": {"qq": "10001"}},
                {"type": "text", "data": {"text": " /writing 帮我列个小说大纲"}},
            ],
        }
        raw_body = json.dumps(payload).encode("utf-8")
        good_sig = "sha1=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha1).hexdigest()
        assert adapter.verify_incoming({"X-Signature": good_sig}, raw_body) is True
        assert adapter.verify_incoming({"X-Signature": "sha1=deadbeef"}, raw_body) is False

        # Self-message must be ignored to prevent bot echo loop
        assert adapter.parse_incoming({**payload, "user_id": 10001}) is None
        # Group message without @mention must be ignored when require_at_in_group=True
        no_at = {**payload, "message": [{"type": "text", "data": {"text": "路过聊聊"}}]}
        assert adapter.parse_incoming(no_at) is None

        event = adapter.parse_incoming(payload)
        assert event is not None
        assert event.channel == "onebot"
        assert event.chat_type == "group"
        assert event.mode == InteractionMode.WRITING
        assert event.content == "帮我列个小说大纲"

        results = await adapter.send_outbound(
            event,
            [
                OutputBubble(bubble_index=0, content="好呀，先定主线冲突。"),
                OutputBubble(bubble_index=1, content="主角可以从旧档案室入手。"),
            ],
        )
        assert len(results) == 2
        assert all(r.delivered and r.remote_message_id == "901" for r in results)
        assert sent_requests[0][0].endswith("/send_group_msg")
        assert sent_requests[0][2] == f"Bearer {access_token}"
        assert sent_requests[0][1]["group_id"] == 30003
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_telegram_adapter_secret_and_chunked_delivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPANION_TELEGRAM_WEBHOOK_SECRET", "tg-sec-99")
    monkeypatch.setenv("COMPANION_TELEGRAM_BOT_TOKEN", "12345:TEST_TOKEN")

    calls: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 777}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    adapter = TelegramAdapter(
        TelegramChannelConfig(
            enabled=True,
            companion_id="linwan",
            bot_username="linwan_bot",
            require_mention_in_group=True,
        ),
        http_client=client,
    )
    try:
        assert adapter.verify_incoming({"X-Telegram-Bot-Api-Secret-Token": "tg-sec-99"}, b"{}")
        assert not adapter.verify_incoming({"X-Telegram-Bot-Api-Secret-Token": "wrong"}, b"{}")

        bot_update = {
            "update_id": 1,
            "message": {
                "message_id": 10,
                "from": {"id": 99, "is_bot": True},
                "chat": {"id": 99, "type": "private"},
                "text": "hello",
            },
        }
        assert adapter.parse_incoming(bot_update) is None

        user_update = {
            "update_id": 2,
            "message": {
                "message_id": 42,
                "date": 1733450000,
                "from": {"id": 888, "is_bot": False},
                "chat": {"id": -1001234, "type": "supergroup"},
                "text": "@linwan_bot 今晚吃点清淡的",
            },
        }
        event = adapter.parse_incoming(user_update)
        assert event is not None
        assert event.chat_type == "group"
        assert event.content == "今晚吃点清淡的"

        oversized = "A" * 4500
        res = await adapter.send_outbound(event, [OutputBubble(bubble_index=0, content=oversized)])
        assert len(res) == 2
        assert all(r.delivered for r in res)
        assert calls[0]["reply_to_message_id"] == 42
        assert "reply_to_message_id" not in calls[1]
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_discord_adapter_ping_verify_and_rest_delivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPANION_DISCORD_BOT_TOKEN", "dc-bot-token-xyz")
    posted: list[tuple[dict[str, Any], str | None]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        posted.append(
            (
                json.loads(request.content.decode("utf-8")),
                request.headers.get("authorization"),
            )
        )
        return httpx.Response(200, json={"id": "msg_dc_1"})

    def _verifier(pub: str, ts: str, body: bytes, sig: str) -> bool:
        return pub == "aabbcc" and ts == "170000" and sig == "valid-sig"

    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    adapter = DiscordAdapter(
        DiscordChannelConfig(
            enabled=True,
            companion_id="linwan",
            public_key_hex="aabbcc",
            bot_user_id="99999",
            require_mention_in_guild=True,
        ),
        http_client=client,
        signature_verifier=_verifier,
    )
    try:
        assert adapter.immediate_challenge_response({"type": 1}) == {"type": 1}
        assert adapter.verify_incoming(
            {"X-Signature-Ed25519": "valid-sig", "X-Signature-Timestamp": "170000"},
            b"{}",
        )
        assert not adapter.verify_incoming(
            {"X-Signature-Ed25519": "bad", "X-Signature-Timestamp": "170000"},
            b"{}",
        )

        msg_payload = {
            "id": "m_101",
            "channel_id": "ch_55",
            "guild_id": "g_1",
            "author": {"id": "u_77", "bot": False},
            "content": "<@99999> /ws story_1 帮我润色一段对话",
            "mentions": [{"id": "99999"}],
        }
        event = adapter.parse_incoming(msg_payload)
        assert event is not None
        assert event.mode == InteractionMode.WRITING
        assert event.workspace_id == "story_1"
        assert event.content == "帮我润色一段对话"

        res = await adapter.send_outbound(
            event, [OutputBubble(bubble_index=0, content="好，我们看下节奏。")]
        )
        assert len(res) == 1 and res[0].delivered and res[0].remote_message_id == "msg_dc_1"
        assert posted[0][1] == "Bot dc-bot-token-xyz"
        assert posted[0][0]["message_reference"] == {"message_id": "m_101"}
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_wecom_compliant_adapter_and_rejects_personal_wechat_hacks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("COMPANION_WECOM_WEBHOOK_KEY", "wecom-key-123")
    monkeypatch.setenv("COMPANION_WECOM_CALLBACK_TOKEN", "wecom-cb-tok")

    sent: list[tuple[str, dict[str, Any]]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        sent.append((str(request.url), json.loads(request.content.decode("utf-8"))))
        return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    adapter = WeComWebhookAdapter(
        WeComChannelConfig(enabled=True, companion_id="linwan"),
        http_client=client,
    )
    try:
        ts, nonce = "1700000", "abc"
        sig = hashlib.sha1("".join(sorted(["wecom-cb-tok", ts, nonce])).encode("utf-8")).hexdigest()
        assert adapter.verify_incoming(
            {"x-wecom-signature": sig, "x-wecom-timestamp": ts, "x-wecom-nonce": nonce},
            b"{}",
        )
        assert not adapter.verify_incoming(
            {"x-wecom-signature": "bad", "x-wecom-timestamp": ts, "x-wecom-nonce": nonce},
            b"{}",
        )

        event = adapter.parse_incoming(
            {
                "msgtype": "text",
                "msgid": "wc_1",
                "from_user": "zhangsan",
                "chatid": "room_9",
                "text": {"content": "今天有点忙"},
            }
        )
        assert event is not None
        res = await adapter.send_outbound(
            event, [OutputBubble(bubble_index=0, content="先喝口水喘口气。")]
        )
        assert len(res) == 1 and res[0].delivered
        assert "key=wecom-key-123" in sent[0][0]
    finally:
        await adapter.close()

    # Personal WeChat reverse-engineering protocols MUST be rejected
    with pytest.raises(ValueError, match="Forbidden personal WeChat protocol"):
        WeComChannelConfig(enabled=True, protocol="itchat")

    # Inline plaintext credentials in YAML extensions block MUST be rejected
    bad_cfg = tmp_path / "bad_ext.yaml"
    bad_cfg.write_text(
        "extensions:\n  enabled: true\n  channels:\n    telegram:\n      bot_token: raw-secret\n",
        encoding="utf-8",
    )
    with pytest.raises(UnsafePluginConfigError, match="Inline credential"):
        load_extensions_config(bad_cfg)

    bad_mem_cfg = tmp_path / "bad_mem.yaml"
    bad_mem_cfg.write_text(
        "extensions:\n  enabled: true\n  external_memory:\n    mem0_api_key: sk-raw-mem0\n",
        encoding="utf-8",
    )
    with pytest.raises(UnsafePluginConfigError, match="Inline credential"):
        load_extensions_config(bad_mem_cfg)

    # Error messages on failed HTTP delivery MUST redact secrets from URLs
    def _fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, request=request)

    tg_fail = TelegramAdapter(
        TelegramChannelConfig(enabled=True, companion_id="linwan"),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_fail_handler)),
    )
    monkeypatch.setenv("COMPANION_TELEGRAM_BOT_TOKEN", "99999:SUPER_SECRET_BOT_TOK")
    tg_evt = tg_fail.parse_incoming(
        {
            "update_id": 9,
            "message": {
                "message_id": 1,
                "from": {"id": 12, "is_bot": False},
                "chat": {"id": 12, "type": "private"},
                "text": "测试",
            },
        }
    )
    assert tg_evt is not None
    tg_res = await tg_fail.send_outbound(tg_evt, [OutputBubble(bubble_index=0, content="hi")])
    assert tg_res[0].delivered is False and tg_res[0].error is not None
    assert "SUPER_SECRET_BOT_TOK" not in tg_res[0].error
    await tg_fail.close()


@pytest.mark.asyncio
async def test_channel_dispatcher_and_webhook_router_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("COMPANION_TELEGRAM_WEBHOOK_SECRET", "hook-secret")
    monkeypatch.setenv("COMPANION_TELEGRAM_BOT_TOKEN", "bot-tok")

    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    cfg.features.input_debounce_ms = 0
    runtime = CompanionServerRuntime(cfg, model_router=MockModelRouter())
    runtime.bundle.init_companion("linwan", display_name="林晚")
    runtime.memory.get_store("linwan")

    delivered_texts: list[str] = []

    def _mock_tg(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        delivered_texts.append(body["text"])
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 100}})

    tg = TelegramAdapter(
        TelegramChannelConfig(enabled=True, companion_id="linwan"),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_mock_tg)),
    )
    disabled_ob = OneBotV11Adapter(OneBotChannelConfig(enabled=False, companion_id="linwan"))

    dispatcher = ChannelDispatcher({"telegram": tg, "onebot": disabled_ob}, runtime=runtime)
    with pytest.raises(ExtensionDisabledError):
        await dispatcher.dispatch_webhook("onebot", {"post_type": "message"})

    app = FastAPI()
    app.include_router(create_channel_webhook_router(dispatcher))
    try:
        with TestClient(app) as client:
            # Disabled channel returns 404
            assert client.post("/extensions/channels/onebot/webhook", json={}).status_code == 404
            # Missing secret rejected with 401
            assert client.post("/extensions/channels/telegram/webhook", json={}).status_code == 401

            resp = client.post(
                "/extensions/channels/telegram/webhook",
                headers={"X-Telegram-Bot-Api-Secret-Token": "hook-secret"},
                json={
                    "update_id": 7,
                    "message": {
                        "message_id": 15,
                        "from": {"id": 321, "is_bot": False},
                        "chat": {"id": 321, "type": "private"},
                        "text": "今晚下班好累呀",
                    },
                },
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["accepted"] is True
            assert data["reason"] == "delivered"
            assert delivered_texts

            for update_id, mode in ((8, "writing"), (9, "rp")):
                creative = client.post(
                    "/extensions/channels/telegram/webhook",
                    headers={"X-Telegram-Bot-Api-Secret-Token": "hook-secret"},
                    json={
                        "update_id": update_id,
                        "message": {
                            "message_id": update_id,
                            "from": {"id": 321},
                            "chat": {"id": 321, "type": "private"},
                            "text": f"/{mode} 钟楼的虚构暗号",
                        },
                    },
                ).json()["inbound"]
                assert creative["workspace_id"].startswith(f"{mode}_")
                assert creative["session_id"] == data["inbound"]["session_id"]

            real_messages = await runtime.memory.get_recent_messages(
                "linwan", "character", data["inbound"]["session_id"]
            )
            assert [msg.content for msg in real_messages if msg.role == "user"] == [
                "今晚下班好累呀"
            ]
    finally:
        await dispatcher.close()
