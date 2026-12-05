"""Offline MockModelRouter for Phase 0 zero-API-cost closed-loop verification."""

from __future__ import annotations

import hashlib
import math
from collections.abc import AsyncIterator, Callable
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

from companion_core.core.types import (
    ChatMessage,
    ContextBundle,
    LLMStreamEvent,
    ToolSchema,
)

T = TypeVar("T", bound=BaseModel)


class MockCallRecord(BaseModel):
    """Recorded invocation captured by MockModelRouter for test assertions."""

    slot: Literal["chat", "memory", "writing"]
    bundle: ContextBundle | None = None
    messages: list[ChatMessage] = []
    tools: list[ToolSchema] = []
    response_text: str = ""


class MockModelRouter:
    """Deterministic offline ModelRouter implementation (zero network calls)."""

    def __init__(
        self,
        *,
        scripted_responses: list[str] | None = None,
        response_fn: (
            Callable[[Literal["chat", "memory", "writing"], ContextBundle], str] | None
        ) = None,
        json_responses: list[dict[str, Any]] | None = None,
        enable_mock_embeddings: bool = False,
        embedding_dim: int = 16,
    ) -> None:
        self._scripted = list(scripted_responses or [])
        self._response_fn = response_fn
        self._json_responses = list(json_responses or [])
        self.enable_mock_embeddings = enable_mock_embeddings
        self.embedding_dim = embedding_dim
        self.call_history: list[MockCallRecord] = []

    def _build_reply(
        self, slot: Literal["chat", "memory", "writing"], bundle: ContextBundle
    ) -> str:
        if self._scripted:
            return self._scripted.pop(0)
        if self._response_fn is not None:
            return self._response_fn(slot, bundle)
        last_user = bundle.recent_window[-1].content if bundle.recent_window else ""
        return f"[mock:{slot}] 收到啦：{last_user}"

    async def stream_chat(
        self,
        slot: Literal["chat", "memory", "writing"],
        bundle: ContextBundle,
        tools: list[ToolSchema] | None = None,
    ) -> AsyncIterator[LLMStreamEvent]:
        reply = self._build_reply(slot, bundle)
        self.call_history.append(
            MockCallRecord(
                slot=slot,
                bundle=bundle,
                tools=list(tools or []),
                response_text=reply,
            )
        )
        chunk_size = 12
        for i in range(0, len(reply), chunk_size):
            yield LLMStreamEvent(event_type="delta", delta=reply[i : i + chunk_size])

        cached = (
            bundle.token_report.static_prefix_tokens
            + bundle.token_report.semi_static_hot_tokens
        )
        yield LLMStreamEvent(
            event_type="usage",
            prompt_tokens=bundle.token_report.total_tokens,
            completion_tokens=max(1, len(reply) // 2),
            cached_tokens=cached,
        )
        yield LLMStreamEvent(event_type="done", finish_reason="stop")

    async def complete_json(
        self,
        slot: Literal["chat", "memory", "writing"],
        messages: list[ChatMessage],
        schema: type[T],
    ) -> T:
        payload = self._json_responses.pop(0) if self._json_responses else {}
        self.call_history.append(
            MockCallRecord(slot=slot, messages=list(messages), response_text=str(payload))
        )
        return schema.model_validate(payload)

    async def embed(self, texts: list[str]) -> list[list[float]] | None:
        if not self.enable_mock_embeddings:
            return None
        vectors: list[list[float]] = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            raw = [
                ((digest[i % len(digest)] / 255.0) * 2.0 - 1.0)
                for i in range(self.embedding_dim)
            ]
            norm = math.sqrt(sum(x * x for x in raw)) or 1.0
            vectors.append([x / norm for x in raw])
        return vectors
