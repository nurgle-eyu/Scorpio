"""Tests for doc 05: output settings, fallbacks, and verified WebSocket chunks."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from companion_core.config import AppConfig, ModelsConfig, ModelSlotConfig, load_config
from companion_core.core.types import (
    ChatMessage,
    ContextBundle,
    LLMStreamEvent,
    MemoryItemRecord,
    RecalledMemory,
    TokenBudgetReport,
    ToolSchema,
)
from companion_core.eval.budget import RealEvalBudget
from companion_core.llm.mock_router import MockModelRouter
from companion_core.llm.router import HeterogeneousModelRouter
from companion_core.server.app import create_app
from companion_core.server.auth import AuthPrincipal


class _CaptureTransport:
    """Offline HTTPTransport capturing outbound payloads and replaying scripted streams."""

    def __init__(
        self,
        *,
        stream_chunks: list[str] | None = None,
        json_reply: dict[str, Any] | None = None,
    ) -> None:
        self.stream_chunks = list(stream_chunks or [])
        self.json_reply = json_reply or {}
        self.requests: list[dict[str, Any]] = []

    async def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        self.requests.append({"url": url, "headers": headers, "payload": payload})
        return self.json_reply

    async def stream_lines(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> AsyncIterator[str]:
        self.requests.append({"url": url, "headers": headers, "payload": payload})
        for line in self.stream_chunks:
            yield line


def _sample_bundle() -> ContextBundle:
    return ContextBundle(
        static_prefix="[Static] SOUL",
        semi_static_hot="[Hot] USER + MEMORY",
        dynamic_inject="[Dynamic]",
        recent_window=[ChatMessage(role="user", content="你好")],
        token_report=TokenBudgetReport(total_tokens=120),
    )


def test_model_slot_defaults_and_range() -> None:
    slot = ModelSlotConfig()
    assert slot.max_tokens == 8192
    assert slot.disable_thinking is False

    unlimited = ModelSlotConfig(max_tokens=None, disable_thinking=True)
    assert unlimited.max_tokens is None
    assert unlimited.disable_thinking is True

    large = ModelSlotConfig(max_tokens=65536)
    assert large.max_tokens == 65536


@pytest.mark.asyncio
async def test_router_payload_unlimited_max_tokens_and_disable_thinking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPANION_CHAT_API_KEY", "sk-test-123456")

    sse_lines = [
        'data: {"choices":[{"delta":{"content":"你好呀"}}]}',
        'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
        "data: [DONE]",
    ]
    transport = _CaptureTransport(stream_chunks=sse_lines)
    models_cfg = ModelsConfig(
        chat=ModelSlotConfig(
            provider="openai_compatible",
            base_url="https://api.example.com/v1",
            model="glm-5.3-flash",
            api_key_env="COMPANION_CHAT_API_KEY",
            max_tokens=None,
            disable_thinking=True,
        )
    )
    router = HeterogeneousModelRouter(models_cfg, transport=transport)
    events = [ev async for ev in router.stream_chat("chat", _sample_bundle())]

    deltas = [ev.delta for ev in events if ev.event_type == "delta"]
    assert "".join(deltas) == "你好呀"

    sent_payload = transport.requests[0]["payload"]
    assert "max_tokens" not in sent_payload
    assert sent_payload["enable_thinking"] is False
    assert sent_payload["thinking"] == {"type": "disabled"}

    # Ollama: omit num_predict when max_tokens is None and pass think=False
    ollama_transport = _CaptureTransport(
        stream_chunks=[
            json.dumps({"message": {"content": "收到"}, "done": False}),
            json.dumps({"message": {"content": ""}, "done": True, "eval_count": 4}),
        ]
    )
    ollama_models = ModelsConfig(
        chat=ModelSlotConfig(
            provider="ollama",
            base_url="http://127.0.0.1:11434",
            model="qwen3:8b",
            max_tokens=None,
            disable_thinking=True,
        )
    )
    ollama_router = HeterogeneousModelRouter(ollama_models, transport=ollama_transport)
    o_events = [ev async for ev in ollama_router.stream_chat("chat", _sample_bundle())]
    assert "".join(ev.delta for ev in o_events if ev.event_type == "delta") == "收到"
    ollama_payload = ollama_transport.requests[0]["payload"]
    assert "num_predict" not in ollama_payload["options"]
    assert ollama_payload["think"] is False


@pytest.mark.asyncio
async def test_router_empty_response_and_reasoning_length_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPANION_CHAT_API_KEY", "sk-test-123456")

    # Case 1: reasoning consumed entire max_tokens -> finish_reason=length, content empty
    reasoning_only_sse = [
        'data: {"choices":[{"delta":{"reasoning_content":"先思考很多步骤..."}}]}',
        'data: {"choices":[{"delta":{},"finish_reason":"length"}]}',
        "data: [DONE]",
    ]
    transport = _CaptureTransport(stream_chunks=reasoning_only_sse)
    models_cfg = ModelsConfig(
        chat=ModelSlotConfig(
            provider="openai_compatible",
            base_url="https://api.example.com/v1",
            model="glm-5.3-flash",
            api_key_env="COMPANION_CHAT_API_KEY",
            max_tokens=1024,
        )
    )
    router = HeterogeneousModelRouter(models_cfg, transport=transport)
    events = [ev async for ev in router.stream_chat("chat", _sample_bundle())]
    text = "".join(ev.delta for ev in events if ev.event_type == "delta")
    assert "内部思考" in text
    assert "输出额度" in text
    assert "关闭深度思考" in text

    # Case 2: completely empty response with finish_reason=stop
    empty_sse = [
        'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
        "data: [DONE]",
    ]
    transport_empty = _CaptureTransport(stream_chunks=empty_sse)
    router_empty = HeterogeneousModelRouter(models_cfg, transport=transport_empty)
    events_empty = [ev async for ev in router_empty.stream_chat("chat", _sample_bundle())]
    text_empty = "".join(ev.delta for ev in events_empty if ev.event_type == "delta")
    assert "空白正文" in text_empty


@pytest.mark.asyncio
async def test_model_settings_initial_use_same_for_all_and_null_max_tokens_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("COMPANION_CHAT_API_KEY", raising=False)
    monkeypatch.delenv("COMPANION_MEMORY_API_KEY", raising=False)

    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    owner = AuthPrincipal(
        name="owner",
        token="tok-doc05-owner",
        allowed_companions=frozenset({"*"}),
        scopes=frozenset({"chat", "admin", "debug"}),
    )
    config_path = tmp_path / "config.yaml"
    env_file = tmp_path / ".env"
    app = create_app(
        cfg,
        principals=[owner],
        config_path=config_path,
        env_file=env_file,
    )
    headers = {"Authorization": f"Bearer {owner.token}"}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        # Initial mock state (chat=mock-chat, memory=mock-memory) MUST default use_same_for_all=True
        init_data = (await client.get("/api/v1/settings/model", headers=headers)).json()
        assert init_data["use_same_for_all"] is True
        assert init_data["max_tokens"] == 8192
        assert init_data["disable_thinking"] is False

        # Save with max_tokens=None (auto/unlimited) + disable_thinking=True + use_same_for_all=True
        put_resp = await client.put(
            "/api/v1/settings/model",
            headers=headers,
            json={
                "provider": "openai_compatible",
                "base_url": "https://api.example.com/v1",
                "model": "glm-5.3-flash",
                "api_key": "sk-secret-doc05",
                "max_tokens": None,
                "disable_thinking": True,
                "use_same_for_all": True,
            },
        )
        assert put_resp.status_code == 200
        saved = put_resp.json()
        assert saved["max_tokens"] is None
        assert saved["disable_thinking"] is True
        assert saved["use_same_for_all"] is True

        # Verify YAML explicitly retains max_tokens: null and reloads cleanly
        raw_yaml = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        assert "max_tokens" in raw_yaml["models"]["chat"]
        assert raw_yaml["models"]["chat"]["max_tokens"] is None
        assert raw_yaml["models"]["chat"]["disable_thinking"] is True
        assert raw_yaml["models"]["memory"]["model"] == "glm-5.3-flash"
        assert raw_yaml["models"]["memory"]["max_tokens"] is None
        assert raw_yaml["models"]["memory"]["disable_thinking"] is True

        reloaded = load_config(config_path, load_env=False)
        assert reloaded.models.chat.max_tokens is None
        assert reloaded.models.chat.disable_thinking is True
        assert reloaded.models.memory.model == "glm-5.3-flash"


class _TokenByTokenRouter(MockModelRouter):
    """Test router yielding distinct chunks for checking the WebSocket event protocol."""

    def __init__(self, chunks: list[str]) -> None:
        super().__init__()
        self._chunks = chunks

    async def stream_chat(
        self,
        slot: str,
        bundle: ContextBundle,
        tools: list[ToolSchema] | None = None,
    ) -> AsyncIterator[LLMStreamEvent]:
        for ch in self._chunks:
            await asyncio.sleep(0.005)
            yield LLMStreamEvent(event_type="delta", delta=ch)
        yield LLMStreamEvent(
            event_type="usage",
            prompt_tokens=64,
            completion_tokens=len(self._chunks),
            cached_tokens=0,
        )
        yield LLMStreamEvent(event_type="done", finish_reason="stop")


def test_websocket_verified_chunks_rp_and_chat_modes(tmp_path: Path) -> None:
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    cfg.features.input_debounce_ms = 0
    owner = AuthPrincipal(
        name="owner",
        token="tok-stream-owner",
        allowed_companions=frozenset({"*"}),
        scopes=frozenset({"chat", "admin", "debug"}),
    )
    chunks = ["夜雨", "敲打着", "书店玻璃。\n\n", "他抬起头", "看向门铃。"]
    app = create_app(
        cfg,
        model_router=_TokenByTokenRouter(chunks),
        principals=[owner],
    )
    app.state.runtime.bundle.init_companion("shenyan", display_name="沈砚")
    app.state.runtime.memory.get_store("shenyan")

    with (
        TestClient(app) as client,
        client.websocket_connect(
            "/api/v1/ws/shenyan/stream_s1",
            headers={"Authorization": f"Bearer {owner.token}"},
        ) as ws,
    ):
        # 1. RP mode: streams each token chunk individually into bubble_index=0, then 1 final bubble
        ws.send_json(
            {
                "type": "user_message",
                "msg_id": "m_rp",
                "content": "我们开始这一幕吧",
                "mode": "rp",
                "workspace_id": "demo_story",
            }
        )
        rp_events: list[dict[str, Any]] = []
        while True:
            ev = ws.receive_json()
            rp_events.append(ev)
            if ev["type"] == "turn_completed":
                break

        rp_deltas = [e["delta"] for e in rp_events if e["type"] == "bubble_delta"]
        assert rp_deltas == chunks
        rp_done = [e for e in rp_events if e["type"] == "bubble_done"]
        assert len(rp_done) == 1
        assert rp_done[0]["content"] == "".join(chunks)
        assert rp_events[-1]["bubbles"] == ["".join(chunks)]

        # 2. Chat mode: verified deltas reconcile to the final multi-bubble array.
        ws.send_json(
            {
                "type": "user_message",
                "msg_id": "m_chat",
                "content": "刚泡了杯热茶",
                "mode": "chat",
            }
        )
        chat_events: list[dict[str, Any]] = []
        while True:
            ev = ws.receive_json()
            chat_events.append(ev)
            if ev["type"] == "turn_completed":
                break

        chat_b0_deltas = [
            e["delta"]
            for e in chat_events
            if e["type"] == "bubble_delta" and e["bubble_index"] == 0
        ]
        assert chat_b0_deltas == chunks
        chat_done = [e for e in chat_events if e["type"] == "bubble_done"]
        assert len(chat_done) == 2
        assert chat_events[-1]["bubbles"] == [b["content"] for b in chat_done]


@pytest.mark.asyncio
async def test_paid_evaluation_requires_request_token_bound(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPANION_REAL_EVAL", "1")
    monkeypatch.setenv("COMPANION_REAL_EVAL_MAX_USD", "1")
    transport = _CaptureTransport()
    router = HeterogeneousModelRouter(
        ModelsConfig(chat=ModelSlotConfig(provider="openai_compatible", max_tokens=None)),
        transport=transport,
        real_budget=RealEvalBudget(tmp_path),
    )
    with pytest.raises(ValueError, match="explicit max_tokens"):
        async for _ in router.stream_chat("chat", _sample_bundle()):
            pytest.fail("Unexpected upstream event")
    with pytest.raises(ValueError, match="explicit max_tokens"):
        await router.complete_json("chat", _sample_bundle().recent_window, TokenBudgetReport)
    assert transport.requests == []


@pytest.mark.parametrize("scope", ["chat", "admin"])
def test_websocket_sends_only_checked_text_and_authorized_notes(tmp_path, monkeypatch, scope):
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    cfg.features.input_debounce_ms = 0
    principal = AuthPrincipal(name="test", token="tok-test", scopes=frozenset({"chat", scope}))
    app = create_app(
        cfg,
        model_router=_TokenByTokenRouter(["初步", "文本"]),
        principals=[principal],
    )
    runtime = app.state.runtime
    runtime.bundle.init_companion("linwan")

    async def recall(*args, **kwargs):
        item = MemoryItemRecord(
            id="note", content="喜欢红茶", recorded_at="2026-12-01T00:00:00+00:00"
        )
        return [RecalledMemory(item=item, score=1.0)]

    monkeypatch.setattr(runtime.memory, "retrieve_cold", recall)
    monkeypatch.setattr(
        "companion_core.core.pipeline.enforce_tool_truthfulness",
        lambda text, results, mode: ("已校验文本", True),
    )
    with (
        TestClient(app) as client,
        client.websocket_connect(
            "/api/v1/ws/linwan/verified", headers={"Authorization": "Bearer tok-test"}
        ) as ws,
    ):
        ws.send_json({"type": "user_message", "content": "聊聊今天"})
        deltas = []
        while (event := ws.receive_json())["type"] != "turn_completed":
            if event["type"] == "bubble_delta":
                deltas.append(event["delta"])
        assert deltas == ["已校验文本"]
        notes = event["trace_summary"]["recalled_notes"]
        assert [note["content"] for note in notes] == (["喜欢红茶"] if scope == "admin" else [])
