"""Phase 2 tests: FastAPI security/auth/origin, official OpenAI SDK, WebSocket, and REST API."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
import zipfile
from io import BytesIO
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from openai import AsyncOpenAI
from starlette.websockets import WebSocketDisconnect

from companion_core.character.card_importer import build_png_with_card
from companion_core.config import AppConfig, MCPConfig, MCPServerConfig, load_config
from companion_core.core.types import LLMStreamEvent, ToolCallRequest
from companion_core.llm.mock_router import MockModelRouter
from companion_core.mcp.bridge import StandardMCPBridge
from companion_core.server.app import create_app
from companion_core.server.auth import AuthPrincipal, validate_bind_host


def _build_test_app(
    tmp_path: Path,
    *,
    router: MockModelRouter | None = None,
    mcp_bridge: StandardMCPBridge | None = None,
    debounce_ms: int = 0,
):
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    cfg.features.input_debounce_ms = debounce_ms
    cfg.server.host = "127.0.0.1"
    cfg.server.port = 8000

    owner = AuthPrincipal(
        name="owner",
        token="tok-owner-secret-12345",
        allowed_companions=frozenset({"*"}),
        scopes=frozenset({"chat", "admin", "debug"}),
    )
    luna_chat_only = AuthPrincipal(
        name="luna_sdk",
        token="tok-luna-chat-67890",
        allowed_companions=frozenset({"luna"}),
        scopes=frozenset({"chat"}),
    )
    app = create_app(
        cfg,
        model_router=router or MockModelRouter(),
        mcp_bridge=mcp_bridge,
        principals=[owner, luna_chat_only],
    )
    app.state.runtime.bundle.init_companion("luna", display_name="Luna")
    app.state.runtime.bundle.init_companion("iris", display_name="Iris")
    app.state.runtime.memory.get_store("luna")
    app.state.runtime.memory.get_store("iris")
    return app, owner, luna_chat_only


def test_loopback_default_and_inline_server_token_rejection(tmp_path: Path) -> None:
    cfg = AppConfig()
    assert cfg.server.host == "127.0.0.1"
    assert validate_bind_host("127.0.0.1") == "127.0.0.1"
    assert validate_bind_host("localhost") == "localhost"
    with pytest.raises(ValueError, match="non-loopback"):
        validate_bind_host("0.0.0.0")
    assert validate_bind_host("0.0.0.0", allow_non_loopback=True) == "0.0.0.0"

    bad_yaml = tmp_path / "bad_server.yaml"
    bad_yaml.write_text(
        "server:\n  auth_tokens:\n    - name: bad\n      token: inline-secret\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="token_env"):
        load_config(bad_yaml, load_env=False)


def test_auth_cross_companion_and_untrusted_origin_rejected(tmp_path: Path) -> None:
    """Exit Gate: verify unauthorized read/write, cross-companion ops, and untrusted Origin WS."""
    app, owner, luna_only = _build_test_app(tmp_path)
    owner_headers = {"Authorization": f"Bearer {owner.token}"}
    luna_headers = {"Authorization": f"Bearer {luna_only.token}"}

    with TestClient(app) as client:
        # 1. Unauthenticated requests rejected with 401 across OpenAI, chat, admin, and debug
        assert client.get("/v1/models").status_code == 401
        assert (
            client.post(
                "/v1/chat/completions",
                json={"model": "companion:luna", "messages": [{"role": "user", "content": "hi"}]},
            ).status_code
            == 401
        )
        assert client.get("/api/v1/companions").status_code == 401
        assert client.get("/api/v1/companions/luna/files/memory").status_code == 401
        assert client.put(
            "/api/v1/companions/luna/files/memory", json={"content": "hacked"}
        ).status_code == 401
        assert client.post("/api/v1/companions/luna/maintenance/dream").status_code == 401
        assert client.get("/api/v1/companions/luna/traces/t1").status_code == 401

        # 2. Scoped caller (luna chat-only): sees only luna, blocked from iris & admin/debug routes
        models_resp = client.get("/v1/models", headers=luna_headers)
        assert models_resp.status_code == 200
        model_ids = [m["id"] for m in models_resp.json()["data"]]
        assert model_ids == ["companion:luna"]

        # Allowed: chat with luna
        chat_luna = client.post(
            "/api/v1/companions/luna/chat",
            headers=luna_headers,
            json={"session_id": "s1", "content": "你好 Luna"},
        )
        assert chat_luna.status_code == 200
        turn_id = chat_luna.json()["turn_id"]

        # Cross-companion chat with iris -> 403 Forbidden
        chat_iris = client.post(
            "/api/v1/companions/iris/chat",
            headers=luna_headers,
            json={"session_id": "s1", "content": "你好 Iris"},
        )
        assert chat_iris.status_code == 403
        oai_iris = client.post(
            "/v1/chat/completions",
            headers=luna_headers,
            json={"model": "companion:iris", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert oai_iris.status_code == 403

        # Chat-only caller blocked from admin & debug routes on luna -> 403 Forbidden
        assert (
            client.get("/api/v1/companions/luna/files/memory", headers=luna_headers).status_code
            == 403
        )
        assert (
            client.post("/api/v1/companions/luna/maintenance/dream", headers=luna_headers)
            .status_code
            == 403
        )
        assert (
            client.get(f"/api/v1/companions/luna/traces/{turn_id}", headers=luna_headers)
            .status_code
            == 403
        )

        # 3. Untrusted browser Origin rejected even with owner token
        evil_headers = {**owner_headers, "Origin": "https://evil.example"}
        assert (
            client.get("/api/v1/companions/luna/files/memory", headers=evil_headers).status_code
            == 403
        )

        # Untrusted Origin WebSocket rejected (even with valid owner token)
        with (
            pytest.raises(WebSocketDisconnect) as ws_exc,
            client.websocket_connect(
                "/api/v1/ws/luna/s1",
                headers={
                    "Origin": "https://evil.example",
                    "Authorization": f"Bearer {owner.token}",
                },
            ),
        ):
            pass
        assert ws_exc.value.code == 1008

        # Unauthenticated WebSocket rejected
        with (
            pytest.raises(WebSocketDisconnect) as ws_unauth,
            client.websocket_connect(
                "/api/v1/ws/luna/s1",
                headers={"Origin": "http://127.0.0.1:8000"},
            ),
        ):
            pass
        assert ws_unauth.value.code == 1008

        # Cross-companion WebSocket rejected for luna-only token
        with (
            pytest.raises(WebSocketDisconnect) as ws_cross,
            client.websocket_connect(
                "/api/v1/ws/iris/s1",
                headers={
                    "Origin": "http://127.0.0.1:8000",
                    "Authorization": f"Bearer {luna_only.token}",
                },
            ),
        ):
            pass
        assert ws_cross.value.code == 1008

        # 4. Authorized trusted-origin debug/owner paths succeed cleanly
        trusted_owner = {**owner_headers, "Origin": "http://127.0.0.1:8000"}
        trace_resp = client.get(
            f"/api/v1/companions/luna/traces/{turn_id}", headers=trusted_owner
        )
        assert trace_resp.status_code == 200
        assert trace_resp.json()["trace"]["turn_id"] == turn_id


async def test_official_openai_python_sdk_streaming_and_non_streaming(tmp_path: Path) -> None:
    """Exit Gate: official `openai` Python SDK streaming & non-streaming against local server."""
    reply_text = "晚上好呀！今天风挺大的，回家记得喝点热的。\n\n明天周末你打算睡到自然醒吗？"
    app, _owner, luna_sdk = _build_test_app(
        tmp_path, router=MockModelRouter(scripted_responses=[reply_text, reply_text])
    )

    # Start real local uvicorn server on an ephemeral loopback port to test genuine HTTP + SSE
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    # Wait until bound socket is ready
    bound_port: int | None = None
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if server.started and server.servers:
            sockets = server.servers[0].sockets
            if sockets:
                bound_port = sockets[0].getsockname()[1]
                break
        await asyncio.sleep(0.05)
    assert bound_port is not None, "Local uvicorn server failed to bind."

    try:
        async with httpx.AsyncClient() as http_client:
            sdk_client = AsyncOpenAI(
                api_key=luna_sdk.token,
                base_url=f"http://127.0.0.1:{bound_port}/v1",
                http_client=http_client,
                max_retries=0,
            )

            # 1. models.list()
            models = await sdk_client.models.list()
            assert [m.id for m in models.data] == ["companion:luna"]

            # 2. Non-streaming chat.completions.create()
            completion = await sdk_client.chat.completions.create(
                model="companion:luna",
                messages=[{"role": "user", "content": "刚到家好冷呀"}],
                stream=False,
                extra_headers={"X-Session-Id": "sdk_s1", "X-Mode": "chat"},
            )
            assert completion.model == "companion:luna"
            assert completion.choices[0].message.role == "assistant"
            assert "晚上好呀" in (completion.choices[0].message.content or "")
            assert completion.choices[0].finish_reason == "stop"

            # 3. Streaming chat.completions.create(stream=True)
            stream = await sdk_client.chat.completions.create(
                model="companion:luna",
                messages=[{"role": "user", "content": "明天想睡懒觉"}],
                stream=True,
                extra_headers={"X-Session-Id": "sdk_s1", "X-Mode": "chat"},
            )
            collected: list[str] = []
            finish_reasons: list[str] = []
            async for chunk in stream:
                if chunk.choices:
                    delta = chunk.choices[0].delta
                    if delta and delta.content:
                        collected.append(delta.content)
                    if chunk.choices[0].finish_reason:
                        finish_reasons.append(chunk.choices[0].finish_reason)
            full_streamed = "".join(collected)
            assert "晚上好呀" in full_streamed
            assert "明天周末" in full_streamed
            assert "stop" in finish_reasons
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


class _WSToolRouter(MockModelRouter):
    def __init__(self) -> None:
        super().__init__()
        self._called = False

    async def stream_chat(self, slot, bundle, tools=None):  # type: ignore[override]
        if not self._called:
            self._called = True
            yield LLMStreamEvent(
                event_type="tool_call",
                tool_call=ToolCallRequest(
                    call_id="ws_music_1",
                    tool_name="play_music",
                    arguments={"track": "晴天"},
                ),
            )
            yield LLMStreamEvent(event_type="done", finish_reason="tool_calls")
            return
        yield LLMStreamEvent(
            event_type="delta",
            delta="已经帮你放上《晴天》啦。\n\n边听边歇会儿吧。",
        )
        yield LLMStreamEvent(event_type="done", finish_reason="stop")


def test_websocket_interrupt_cancels_reported_turn(tmp_path: Path, monkeypatch) -> None:
    app, owner, _ = _build_test_app(tmp_path)
    runtime = app.state.runtime
    run_turn = runtime.run_turn

    async def slow_turn(**kwargs):
        if kwargs["content"] == "slow message":
            await asyncio.sleep(1)
        return await run_turn(**kwargs)

    monkeypatch.setattr(runtime, "run_turn", slow_turn)
    with (
        TestClient(app) as client,
        client.websocket_connect(
            "/api/v1/ws/luna/interrupt_test",
            headers={"Authorization": f"Bearer {owner.token}"},
        ) as ws,
    ):
        ws.send_json({"type": "user_message", "msg_id": "slow", "content": "slow message"})
        started = ws.receive_json()
        assert started["type"] == "turn_started"
        ws.send_json({"type": "interrupt", "turn_id": started["turn_id"]})
        assert ws.receive_json() == {"type": "turn_interrupted", "turn_id": started["turn_id"]}

        ws.send_json({"type": "user_message", "msg_id": "next", "content": "next message"})
        next_turn = ws.receive_json()
        assert next_turn["type"] == "turn_started"
        assert next_turn["coalesced_msg_ids"] == ["next"]
        while (event := ws.receive_json())["type"] in {"bubble_delta", "bubble_done"}:
            assert event["turn_id"] == next_turn["turn_id"]
        assert event["type"] == "turn_completed"
        assert event["turn_id"] == next_turn["turn_id"]


def test_websocket_authorized_multi_bubble_and_hitl_confirm(tmp_path: Path) -> None:
    """Verify trusted-origin WS with subprotocol bearer auth, multi-bubble, & tool_confirm."""
    server_cfg = MCPServerConfig(
        name="sample_ws",
        transport="stdio",
        command=[sys.executable, "-m", "companion_core.mcp.sample_server"],
    )
    bridge = StandardMCPBridge(MCPConfig(enabled=True, servers=[server_cfg]))
    app, owner, _ = _build_test_app(
        tmp_path,
        router=_WSToolRouter(),
        mcp_bridge=bridge,
        debounce_ms=0,
    )

    with (
        TestClient(app) as client,
        client.websocket_connect(
            "/api/v1/ws/luna/ws_s1",
            headers={"Origin": "http://127.0.0.1:8000"},
            subprotocols=[f"companion.bearer.{owner.token}"],
        ) as ws,
    ):
            ws.send_json(
                {
                    "type": "user_message",
                    "msg_id": "m_ws_1",
                    "content": "帮我放一首晴天",
                    "mode": "chat",
                }
            )
            events: list[dict[str, object]] = []
            while True:
                ev = ws.receive_json()
                events.append(ev)
                if ev.get("type") == "tool_event" and ev.get("status") == "pending_confirm":
                    ws.send_json(
                        {
                            "type": "tool_confirm",
                            "call_id": ev["call_id"],
                            "approved": True,
                        }
                    )
                if ev.get("type") == "turn_completed":
                    break

            types = [e["type"] for e in events]
            assert "turn_started" in types
            assert "bubble_delta" in types
            assert "bubble_done" in types
            assert "turn_completed" in types
            tool_statuses = [e["status"] for e in events if e["type"] == "tool_event"]
            assert "pending_confirm" in tool_statuses
            assert "success" in tool_statuses
            bubbles_done = [e for e in events if e["type"] == "bubble_done"]
            assert len(bubbles_done) == 2


def test_rest_api_full_management_and_debug_lifecycle(tmp_path: Path) -> None:
    """Verify REST endpoints: create, config, files, memories, rollback, workspace, dream, IO."""
    app, owner, _ = _build_test_app(tmp_path)
    headers = {"Authorization": f"Bearer {owner.token}", "Origin": "http://127.0.0.1:8000"}

    with TestClient(app) as client:
        # 1. Conversational creation via POST /api/v1/companions
        s0 = client.post(
            "/api/v1/companions",
            headers=headers,
            json={"conversational_action": "start", "companion_id": "nova"},
        )
        assert s0.status_code == 201
        sid = s0.json()["session"]["session_id"]
        for reply in ("诺瓦", "温和冷静的写作搭档", "简短口语", "叫我阿明"):
            r = client.post(
                "/api/v1/companions",
                headers=headers,
                json={
                    "conversational_action": "advance",
                    "creation_session_id": sid,
                    "user_reply": reply,
                },
            )
            assert r.status_code == 201
        conf = client.post(
            "/api/v1/companions",
            headers=headers,
            json={"conversational_action": "confirm", "creation_session_id": sid},
        )
        assert conf.status_code == 201
        assert conf.json()["companion_id"] == "nova"

        # 2. PATCH /config toggles relationship_friction
        patch = client.patch(
            "/api/v1/companions/nova/config",
            headers=headers,
            json={"relationship_friction": True, "multi_bubble_pacing": False},
        )
        assert patch.status_code == 200
        assert patch.json()["features"]["relationship_friction"] is True

        # 3. PUT / GET files (USER.md + MEMORY.md) syncs index
        put_mem = client.put(
            "/api/v1/companions/nova/files/memory",
            headers=headers,
            json={"content": "# MEMORY\n- 用户最喜欢抹茶拿铁\n"},
        )
        assert put_mem.status_code == 200
        assert put_mem.json()["synced"] is True
        get_mem = client.get("/api/v1/companions/nova/files/memory", headers=headers)
        assert "抹茶拿铁" in get_mem.json()["content"]

        # 4. Memories query & retract
        mems = client.get(
            "/api/v1/companions/nova/memories",
            headers=headers,
            params={"q": "抹茶拿铁"},
        )
        assert mems.status_code == 200
        assert len(mems.json()["memories"]) >= 1
        mem_id = mems.json()["memories"][0]["id"]
        ret = client.post(
            f"/api/v1/companions/nova/memories/{mem_id}/retract",
            headers=headers,
            json={"reason": "outdated"},
        )
        assert ret.status_code == 200
        assert ret.json()["retracted"] is True

        # 5. State snapshot + rollback
        client.post(
            "/api/v1/companions/nova/chat",
            headers=headers,
            json={"session_id": "s1", "content": "我今天真生气，你太敷衍我了"},
        )
        st_after_conflict = client.get(
            "/api/v1/companions/nova/state", headers=headers
        ).json()["state"]
        v1 = st_after_conflict["version"]
        client.post(
            "/api/v1/companions/nova/chat",
            headers=headers,
            json={"session_id": "s1", "content": "认真道歉，是我刚才太急躁了"},
        )
        rb = client.post(f"/api/v1/companions/nova/state/rollback/{v1}", headers=headers)
        assert rb.status_code == 200
        assert rb.json()["state"]["mood"] == st_after_conflict["mood"]

        # 6. Workspace doc read/write
        w_put = client.put(
            "/api/v1/companions/nova/workspaces/novel_01/docs/canon_sheet.md",
            headers=headers,
            json={"content": "# Canon\n- 主角：林深\n"},
        )
        assert w_put.status_code == 200
        w_get = client.get(
            "/api/v1/companions/nova/workspaces/novel_01/docs/canon_sheet.md",
            headers=headers,
        )
        assert "林深" in w_get.json()["content"]

        # 7. Time-travel + Auto Dream + Rebuild Index
        tt = client.post(
            "/api/v1/companions/nova/debug/time-travel",
            headers=headers,
            json={"offset_seconds": 86400},
        )
        assert tt.status_code == 200
        dream = client.post("/api/v1/companions/nova/maintenance/dream", headers=headers)
        assert dream.status_code == 200
        reb = client.post("/api/v1/companions/nova/maintenance/rebuild-index", headers=headers)
        assert reb.status_code == 200

        # 8. Import CCv3 PNG & Export stripped template via HTTP API
        card_png = build_png_with_card(
            {
                "spec": "chara_card_v3",
                "spec_version": "3.0",
                "data": {"name": "Cloudia", "description": "天空城旅人"},
            },
            keyword="ccv3",
        )
        imp = client.post(
            "/api/v1/companions/import",
            headers=headers,
            data={"companion_id": "cloudia"},
            files={"file": ("cloudia.png", card_png, "image/png")},
        )
        assert imp.status_code == 200
        assert imp.json()["result"]["companion_id"] == "cloudia"

        exp = client.post(
            "/api/v1/companions/nova/export",
            headers=headers,
            json={"strip_personal_memory": True},
        )
        assert exp.status_code == 200
        with zipfile.ZipFile(BytesIO(exp.content), "r") as zf:
            names = set(zf.namelist())
            assert "nova/SOUL.md" in names
            assert not any("traces" in n for n in names)
            assert not any("novel_01" in n for n in names)
            assert "抹茶拿铁" not in zf.read("nova/memory/MEMORY.md").decode("utf-8")
            assert json.loads(zf.read("nova/state.json").decode("utf-8"))["version"] == 0
