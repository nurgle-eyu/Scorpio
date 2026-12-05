"""Six core kernel Protocol contracts defined in docs/02 section 2.2."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Literal, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

from companion_core.core.types import (
    CharacterImportResult,
    ChatMessage,
    CommitReceipt,
    CompanionState,
    ContextBundle,
    DreamReport,
    FlushReport,
    HotMemorySnapshot,
    InteractionMode,
    LLMStreamEvent,
    LoreEntry,
    OutputBubble,
    PersonaBlocks,
    RawMessage,
    RebuildReport,
    RecalledMemory,
    StateChangeProposal,
    StateCommitResult,
    ToolCallRequest,
    ToolSchema,
    TurnCommitPayload,
    TurnContext,
    VerifiedToolResult,
)

T = TypeVar("T", bound=BaseModel)


@runtime_checkable
class MemoryBackend(Protocol):
    """Unified three-tier memory engine protocol."""

    async def load_hot(self, companion_id: str, scope: str) -> HotMemorySnapshot: ...

    async def retrieve_cold(
        self,
        companion_id: str,
        query: str,
        scope: str,
        top_k: int = 6,
        hop_depth: int = 1,
    ) -> list[RecalledMemory]: ...

    async def lookup_raw_turns(
        self, companion_id: str, turn_ids: list[str]
    ) -> list[RawMessage]: ...

    async def commit_turn(
        self, companion_id: str, record: TurnCommitPayload
    ) -> CommitReceipt: ...

    async def retract(self, companion_id: str, memory_id: str, reason: str) -> bool: ...

    async def pre_compaction_flush(
        self, companion_id: str, messages: list[RawMessage]
    ) -> FlushReport: ...

    async def run_auto_dream(self, companion_id: str, trigger: str) -> DreamReport: ...

    async def rebuild_index(self, companion_id: str) -> RebuildReport: ...


@runtime_checkable
class StateManager(Protocol):
    """Single Write Entry for emotional, promise, and relationship state."""

    async def get_current(self, companion_id: str) -> CompanionState: ...

    async def propose_and_commit(
        self, companion_id: str, turn_id: str, proposal: StateChangeProposal
    ) -> StateCommitResult: ...

    async def rollback(self, companion_id: str, version: int) -> CompanionState: ...


@runtime_checkable
class CharacterEngine(Protocol):
    """Character representation and expression protocol."""

    def import_card(self, payload: bytes, filename: str) -> CharacterImportResult: ...

    def match_lorebook(
        self, companion_id: str, text: str, token_budget: int
    ) -> list[LoreEntry]: ...

    def build_persona_blocks(
        self,
        companion_id: str,
        mode: InteractionMode,
        state: CompanionState,
        anti_rep_hint: str | None,
    ) -> PersonaBlocks: ...

    def split_bubbles(
        self, text: str, mode: InteractionMode, enabled: bool
    ) -> list[OutputBubble]: ...


@runtime_checkable
class ModelRouter(Protocol):
    """Heterogeneous slot-based LLM router protocol."""

    def stream_chat(
        self,
        slot: Literal["chat", "memory", "writing"],
        bundle: ContextBundle,
        tools: list[ToolSchema] | None = None,
    ) -> AsyncIterator[LLMStreamEvent]: ...

    async def complete_json(
        self,
        slot: Literal["chat", "memory", "writing"],
        messages: list[ChatMessage],
        schema: type[T],
    ) -> T: ...

    async def embed(self, texts: list[str]) -> list[list[float]] | None: ...


@runtime_checkable
class MCPBridge(Protocol):
    """Standard MCP tool bridge protocol."""

    async def list_tools(self, mode: InteractionMode) -> list[ToolSchema]: ...

    async def execute(
        self,
        call: ToolCallRequest,
        mode: InteractionMode,
        confirm_cb: Callable[[ToolCallRequest], Awaitable[bool]] | None = None,
    ) -> VerifiedToolResult: ...


@runtime_checkable
class MiddlewareHook(Protocol):
    """8-stage standard lifecycle middleware hook."""

    async def on_channel_receive(self, ctx: TurnContext) -> None: ...

    async def on_turn_coalesce(self, ctx: TurnContext) -> None: ...

    async def on_route_and_guard(self, ctx: TurnContext) -> None: ...

    async def before_context_assemble(self, ctx: TurnContext) -> None: ...

    async def before_llm_request(self, ctx: TurnContext) -> None: ...

    async def on_tool_call(self, ctx: TurnContext, call: ToolCallRequest) -> None: ...

    async def on_output_pace(self, ctx: TurnContext) -> None: ...

    async def after_turn_commit(self, ctx: TurnContext) -> None: ...


class BaseMiddleware:
    """No-op base class for implementing individual MiddlewareHook stages."""

    async def on_channel_receive(self, ctx: TurnContext) -> None:
        return None

    async def on_turn_coalesce(self, ctx: TurnContext) -> None:
        return None

    async def on_route_and_guard(self, ctx: TurnContext) -> None:
        return None

    async def before_context_assemble(self, ctx: TurnContext) -> None:
        return None

    async def before_llm_request(self, ctx: TurnContext) -> None:
        return None

    async def on_tool_call(self, ctx: TurnContext, call: ToolCallRequest) -> None:
        return None

    async def on_output_pace(self, ctx: TurnContext) -> None:
        return None

    async def after_turn_commit(self, ctx: TurnContext) -> None:
        return None
