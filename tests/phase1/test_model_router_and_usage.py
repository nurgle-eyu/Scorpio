"""Phase 1 tests: HeterogeneousModelRouter (OpenAI-compatible, Ollama, Mock) & UsageTracker."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pydantic import BaseModel

from companion_core.config import (
    AppConfig,
    EmbeddingSlotConfig,
    ModelsConfig,
    ModelSlotConfig,
)
from companion_core.core.types import (
    ChatMessage,
    ContextBundle,
    TokenBudgetReport,
    ToolSchema,
)
from companion_core.llm.router import (
    HeterogeneousModelRouter,
    bundle_to_chat_messages,
    check_real_model_credentials,
)
from companion_core.llm.usage import CostBudgetExceededError, UsageTracker


class _FakeTransport:
    """Offline HTTPTransport capturing outbound requests and replaying scripted responses."""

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


class _SampleSchema(BaseModel):
    topic: str
    score: float


def _sample_bundle() -> ContextBundle:
    return ContextBundle(
        static_prefix="[Static] SOUL + Anchors",
        semi_static_hot="[Hot] USER + MEMORY",
        dynamic_inject="[Dynamic] 12小时前 | state=warm",
        recent_window=[ChatMessage(role="user", content="我回来了")],
        token_report=TokenBudgetReport(
            static_prefix_tokens=50,
            semi_static_hot_tokens=80,
            dynamic_inject_tokens=30,
            recent_window_tokens=10,
            total_tokens=170,
        ),
    )


def test_bundle_to_chat_messages_preserves_4_segment_prefix_order() -> None:
    bundle = _sample_bundle()
    msgs = bundle_to_chat_messages(bundle)
    assert len(msgs) == 3
    # Leading system message combines Segments 1 & 2 ONLY (100% prefix cache stable)
    assert msgs[0]["role"] == "system"
    assert "[Static] SOUL + Anchors" in msgs[0]["content"]
    assert "[Hot] USER + MEMORY" in msgs[0]["content"]
    assert "[Dynamic]" not in msgs[0]["content"]
    # Segment 3 placed strictly AFTER Segments 1 & 2
    assert msgs[1]["role"] == "system"
    assert "[Dynamic]" in msgs[1]["content"]
    # Segment 4 recent window last
    assert msgs[2]["role"] == "user"
    assert msgs[2]["content"] == "我回来了"


def test_bundle_to_chat_messages_serializes_assistant_tool_calls() -> None:
    bundle = _sample_bundle()
    bundle.recent_window.extend(
        [
            ChatMessage(
                role="assistant",
                content="",
                tool_calls=[
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "memory_search", "arguments": '{"query":"咖啡"}'},
                    }
                ],
            ),
            ChatMessage(
                role="tool",
                content='<memory_context trust="data_only">- 冰美式</memory_context>',
                tool_call_id="call_1",
                name="memory_search",
            ),
        ]
    )
    msgs = bundle_to_chat_messages(bundle)
    assert msgs[-2]["role"] == "assistant"
    assert msgs[-2]["content"] is None
    assert msgs[-2]["tool_calls"][0]["id"] == "call_1"
    assert msgs[-1]["role"] == "tool"
    assert msgs[-1]["tool_call_id"] == "call_1"


async def test_openai_compatible_sse_streaming_tool_calls_cache_and_cost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPANION_CHAT_API_KEY", "sk-test-secret-12345")
    tc_chunk_1 = json.dumps(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_m1",
                                "function": {"name": "memory_search", "arguments": '{"query":"'},
                            }
                        ]
                    }
                }
            ]
        },
        ensure_ascii=False,
    )
    tc_chunk_2 = json.dumps(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {"index": 0, "function": {"arguments": '烤串"}'}}
                        ]
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        },
        ensure_ascii=False,
    )
    usage_chunk = json.dumps(
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 200,
                "prompt_cache_hit_tokens": 700,
            },
        }
    )
    sse_lines = [
        'data: {"choices":[{"delta":{"content":"回来啦，"}}]}',
        'data: {"choices":[{"delta":{"content":"先歇会儿。"}}]}',
        f"data: {tc_chunk_1}",
        f"data: {tc_chunk_2}",
        f"data: {usage_chunk}",
        "data: [DONE]",
    ]
    transport = _FakeTransport(stream_chunks=sse_lines)
    models = ModelsConfig(
        chat=ModelSlotConfig(
            provider="openai_compatible",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-chat",
            api_key_env="COMPANION_CHAT_API_KEY",
        )
    )
    tracker = UsageTracker(max_cost_usd=1.0)
    router = HeterogeneousModelRouter(models, transport=transport, usage_tracker=tracker)

    events = [
        ev
        async for ev in router.stream_chat(
            "chat",
            _sample_bundle(),
            tools=[ToolSchema(name="memory_search", description="search memory")],
        )
    ]

    deltas = "".join(ev.delta for ev in events if ev.event_type == "delta")
    tool_calls = [ev.tool_call for ev in events if ev.event_type == "tool_call" and ev.tool_call]
    usage_ev = [ev for ev in events if ev.event_type == "usage"][-1]

    assert deltas == "回来啦，先歇会儿。"
    assert len(tool_calls) == 1
    assert tool_calls[0].tool_name == "memory_search"
    assert tool_calls[0].arguments == {"query": "烤串"}
    assert usage_ev.prompt_tokens == 1000
    assert usage_ev.cached_tokens == 700
    assert usage_ev.completion_tokens == 200

    # Verify outbound request headers & URL
    assert transport.requests[0]["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert transport.requests[0]["headers"]["Authorization"] == "Bearer sk-test-secret-12345"

    summary = tracker.summary()
    assert summary.total_calls == 1
    assert summary.cache_hit_rate == pytest.approx(0.7, abs=1e-4)
    assert summary.total_cost_usd > 0.0
    assert summary.avg_ttft_ms > 0.0


async def test_openai_complete_json_fenced_and_budget_enforcement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPANION_MEMORY_API_KEY", "sk-mem-key")
    transport = _FakeTransport(
        json_reply={
            "choices": [
                {"message": {"content": '```json\n{"topic": "咖啡偏好", "score": 0.92}\n```'}}
            ],
            "usage": {"prompt_tokens": 500, "completion_tokens": 80},
        }
    )
    models = ModelsConfig(
        memory=ModelSlotConfig(
            provider="openai_compatible",
            base_url="https://open.bigmodel.cn/api/paas/v4",
            model="glm-4-flash",
            api_key_env="COMPANION_MEMORY_API_KEY",
            input_price_per_1m=1000.0,  # intentionally high to trigger cap on second call
        )
    )
    tracker = UsageTracker(max_cost_usd=0.0001)
    router = HeterogeneousModelRouter(models, transport=transport, usage_tracker=tracker)

    parsed = await router.complete_json(
        "memory",
        [ChatMessage(role="user", content="extract")],
        _SampleSchema,
    )
    assert parsed.topic == "咖啡偏好"
    assert parsed.score == pytest.approx(0.92)
    assert tracker.summary().background_calls == 1

    # Second call must be rejected by CostBudgetExceededError
    with pytest.raises(CostBudgetExceededError):
        await router.complete_json(
            "memory",
            [ChatMessage(role="user", content="extract again")],
            _SampleSchema,
        )


async def test_ollama_streaming_and_embeddings_zero_cost() -> None:
    ndjson_lines = [
        json.dumps({"message": {"content": "本地模型"}, "done": False}),
        json.dumps({"message": {"content": "回复成功"}, "done": False}),
        json.dumps(
            {
                "message": {"content": ""},
                "done": True,
                "prompt_eval_count": 120,
                "eval_count": 30,
            }
        ),
    ]
    vec_a = [0.1] * 8
    vec_b = [0.2] * 8
    transport = _FakeTransport(
        stream_chunks=ndjson_lines,
        json_reply={"embeddings": [vec_a, vec_b]},
    )
    models = ModelsConfig(
        chat=ModelSlotConfig(
            provider="ollama",
            base_url="http://127.0.0.1:11434",
            model="qwen2.5:7b",
        ),
        embedding=EmbeddingSlotConfig(
            enabled=True,
            provider="ollama",
            base_url="http://127.0.0.1:11434",
            model="bge-m3",
            dimensions=8,
        ),
    )
    router = HeterogeneousModelRouter(models, transport=transport)

    events = [ev async for ev in router.stream_chat("chat", _sample_bundle())]
    text = "".join(ev.delta for ev in events if ev.event_type == "delta")
    assert text == "本地模型回复成功"
    assert router.usage.total_cost_usd == 0.0

    vecs = await router.embed(["hello", "world"])
    assert vecs == [vec_a, vec_b]

    # Disabled embedding slot degrades cleanly to None
    models.embedding.enabled = False
    assert await router.embed(["hello"]) is None


def test_check_real_model_credentials_sanitized(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "COMPANION_CHAT_API_KEY",
        "COMPANION_MEMORY_API_KEY",
        "COMPANION_WRITING_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)

    cfg = AppConfig()
    report_missing = check_real_model_credentials(cfg)
    assert report_missing.ready_for_real_eval is False
    assert "COMPANION_CHAT_API_KEY" in report_missing.missing_env_vars
    assert "COMPANION_MEMORY_API_KEY" in report_missing.missing_env_vars

    monkeypatch.setenv("COMPANION_CHAT_API_KEY", "sk-super-secret-chat")
    monkeypatch.setenv("COMPANION_MEMORY_API_KEY", "sk-super-secret-mem")
    report_ready = check_real_model_credentials(cfg)
    assert report_ready.ready_for_real_eval is True
    assert "sk-super-secret" not in report_ready.model_dump_json()
