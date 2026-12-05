"""8-stage MiddlewareHook cognitive pipeline orchestrating a complete companion turn."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Literal

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.protocols import MiddlewareHook, ModelRouter
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import (
    CandidateMemoryInput,
    ChatMessage,
    CoalescedTurn,
    ContextBundle,
    InteractionMode,
    OutputBubble,
    StateChangeProposal,
    ToolCallRequest,
    ToolSchema,
    TurnCommitPayload,
    TurnContext,
    VerifiedToolResult,
)
from companion_core.llm.context_assembler import ContextAssembler
from companion_core.memory.engine import LocalMemoryEngine
from companion_core.safety.memory_guard import wrap_memory_context

MEMORY_SEARCH_TOOL = ToolSchema(
    name="memory_search",
    description="按关键词或主题在当前作用域的冷记忆库中检索历史事实、约定与关联经历。",
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "中文或英文检索关键词/问题"},
            "top_k": {"type": "integer", "default": 6, "minimum": 1, "maximum": 12},
        },
        "required": ["query"],
    },
    has_side_effects=False,
)

LOOKUP_RAW_TURNS_TOOL = ToolSchema(
    name="lookup_raw_turns",
    description="根据观察流或记忆中记录的 turn_id 精确回查当时的对话原文。",
    parameters={
        "type": "object",
        "properties": {
            "turn_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "需要回查原文的 turn_id 列表",
            }
        },
        "required": ["turn_ids"],
    },
    has_side_effects=False,
)


class CompanionPipeline:
    """Executes the 8-stage lifecycle defined in docs/01 section 4.1."""

    def __init__(
        self,
        config: AppConfig,
        memory_engine: LocalMemoryEngine,
        state_manager: LocalStateManager,
        model_router: ModelRouter,
        *,
        clock: VirtualClock | None = None,
        middlewares: Sequence[MiddlewareHook] = (),
    ) -> None:
        self.config = config
        self.memory = memory_engine
        self.state_manager = state_manager
        self.router = model_router
        self.clock = clock or memory_engine.clock
        self.assembler = ContextAssembler(config)
        self.middlewares: list[MiddlewareHook] = list(middlewares)

    def add_middleware(self, hook: MiddlewareHook) -> None:
        self.middlewares.append(hook)

    async def _run_stage(self, stage_name: str, ctx: TurnContext) -> None:
        ctx.hook_trace.append(stage_name)
        for mw in self.middlewares:
            fn = getattr(mw, stage_name)
            await fn(ctx)

    def _active_memory_tools(self) -> list[ToolSchema] | None:
        if self.config.memory.recall_mode == "agentic_tool":
            return [MEMORY_SEARCH_TOOL, LOOKUP_RAW_TURNS_TOOL]
        if self.config.memory.strategy == "r1_observational":
            return [LOOKUP_RAW_TURNS_TOOL]
        return None

    async def _execute_memory_tool(
        self, ctx: TurnContext, call: ToolCallRequest
    ) -> VerifiedToolResult | None:
        """Execute built-in read-only memory tools strictly within `ctx.turn.scope`."""
        if call.tool_name == "memory_search":
            query = str(call.arguments.get("query") or ctx.turn.merged_content)
            top_k = int(call.arguments.get("top_k") or self.config.memory.cold_top_k)
            recalled = await self.memory.retrieve_cold(
                ctx.turn.companion_id,
                query,
                scope=ctx.turn.scope,
                top_k=max(1, min(top_k, 12)),
                hop_depth=self.config.memory.edge_hop_depth,
            )
            ctx.recalled_memories.extend(recalled)
            wrapped = wrap_memory_context(
                recalled,
                include_persona_note=self.config.memory.persona_note_enabled,
            )
            return VerifiedToolResult(
                call_id=call.call_id,
                tool_name=call.tool_name,
                status="success",
                output=(
                    wrapped
                    or '<memory_context trust="data_only">(无命中记录)</memory_context>'
                ),
            )

        if call.tool_name == "lookup_raw_turns":
            raw_ids = call.arguments.get("turn_ids") or []
            turn_ids = [str(tid) for tid in raw_ids if str(tid).strip()]
            raw_msgs = await self.memory.lookup_raw_turns(ctx.turn.companion_id, turn_ids)
            # Enforce G2 scope isolation strictly even on raw turn lookup
            scoped_msgs = [m for m in raw_msgs if m.scope == ctx.turn.scope]
            lines = [f"[{m.created_at}] {m.role}: {m.content}" for m in scoped_msgs]
            wrapped = wrap_memory_context((), extra_lines=lines)
            return VerifiedToolResult(
                call_id=call.call_id,
                tool_name=call.tool_name,
                status="success",
                output=(
                    wrapped
                    or '<memory_context trust="data_only">(未找到对应原文)</memory_context>'
                ),
            )

        return None

    async def _stream_with_memory_tools(
        self,
        slot: Literal["chat", "memory", "writing"],
        ctx: TurnContext,
        bundle: ContextBundle,
        tools: list[ToolSchema] | None,
    ) -> str:
        """Stream LLM response and handle up to 2 rounds of read-only memory tool calls."""
        current_bundle = bundle
        chunks: list[str] = []
        total_prompt = 0
        total_completion = 0
        total_cached = 0

        for _round in range(2):
            round_chunks: list[str] = []
            round_tool_calls: list[ToolCallRequest] = []

            async for event in self.router.stream_chat(slot, current_bundle, tools=tools):
                if event.event_type == "delta":
                    round_chunks.append(event.delta)
                elif event.event_type == "tool_call" and event.tool_call is not None:
                    round_tool_calls.append(event.tool_call)
                    ctx.hook_trace.append("on_tool_call")
                    for mw in self.middlewares:
                        await mw.on_tool_call(ctx, event.tool_call)
                elif event.event_type == "usage":
                    total_prompt += event.prompt_tokens
                    total_completion += event.completion_tokens
                    total_cached += event.cached_tokens

            if not round_tool_calls:
                chunks.extend(round_chunks)
                break

            # Execute built-in read-only memory tools if requested
            tool_messages: list[ChatMessage] = []
            executed_calls_payload: list[dict[str, object]] = []
            executed_memory_tool = False
            for tc in round_tool_calls:
                res = await self._execute_memory_tool(ctx, tc)
                if res is not None:
                    executed_memory_tool = True
                    ctx.tool_results.append(res)
                    executed_calls_payload.append(
                        {
                            "id": tc.call_id,
                            "type": "function",
                            "function": {
                                "name": tc.tool_name,
                                "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                            },
                        }
                    )
                    tool_messages.append(
                        ChatMessage(
                            role="tool",
                            content=res.output,
                            tool_call_id=tc.call_id,
                            name=tc.tool_name,
                        )
                    )

            if not executed_memory_tool:
                # Non-memory tool calls (e.g., Phase 2 MCP hooks) finish here in Phase 1
                chunks.extend(round_chunks)
                break

            # OpenAI-compatible protocol requires an assistant message with tool_calls
            # immediately preceding role="tool" messages.
            assistant_tc_msg = ChatMessage(
                role="assistant",
                content="".join(round_chunks),
                tool_calls=executed_calls_payload,
            )
            # Follow-up round preserving Segments 1 & 2 byte-identically
            current_bundle = current_bundle.model_copy(
                update={
                    "recent_window": [
                        *current_bundle.recent_window,
                        assistant_tc_msg,
                        *tool_messages,
                    ]
                }
            )
            tools = None  # Force final textual response on second pass

        ctx.llm_usage = {
            "prompt_tokens": total_prompt,
            "completion_tokens": total_completion,
            "cached_tokens": total_cached,
        }
        return "".join(chunks)

    async def process_turn(
        self,
        turn: CoalescedTurn,
        *,
        candidates: list[CandidateMemoryInput] | None = None,
        state_proposal: StateChangeProposal | None = None,
        skip_anti_junk: bool = False,
    ) -> TurnContext:
        """Run a full 8-stage turn end-to-end (sync reply + commit)."""
        ctx = TurnContext(
            turn=turn,
            candidate_memories=list(candidates or []),
            state_proposal=state_proposal,
        )

        # Stage 1: on_channel_receive
        await self._run_stage("on_channel_receive", ctx)

        # Stage 2: on_turn_coalesce
        await self._run_stage("on_turn_coalesce", ctx)

        # Stage 3: on_route_and_guard
        await self._run_stage("on_route_and_guard", ctx)

        # Stage 4: before_context_assemble
        ctx.hot_snapshot = await self.memory.load_hot(turn.companion_id, turn.scope)
        ctx.state = await self.state_manager.get_current(turn.companion_id)
        if (
            self.config.memory.recall_mode == "auto_prefetch"
            and self.config.memory.strategy == "r2_hybrid"
        ):
            ctx.recalled_memories = await self.memory.retrieve_cold(
                turn.companion_id,
                turn.merged_content,
                scope=turn.scope,
                top_k=self.config.memory.cold_top_k,
                hop_depth=self.config.memory.edge_hop_depth,
            )
        await self._run_stage("before_context_assemble", ctx)

        # Stage 5: before_llm_request
        recent_raw = await self.memory.get_recent_messages(
            turn.companion_id,
            scope=turn.scope,
            session_id=turn.session_id,
            limit=self.config.memory.recent_window_turns * 2,
        )
        recent_msgs = [
            ChatMessage(
                role=m.role,
                content=m.content,
                turn_id=m.turn_id,
            )
            for m in recent_raw
        ]
        ctx.context_bundle = self.assembler.assemble(
            turn=turn,
            hot=ctx.hot_snapshot,
            state=ctx.state,
            recalled_memories=ctx.recalled_memories,
            recent_messages=recent_msgs,
            triggered_lore=ctx.triggered_lore,
        )
        await self._run_stage("before_llm_request", ctx)

        # LLM Streaming + Stage 6 (on_tool_call)
        if ctx.guarded_response is not None:
            ctx.raw_assistant_text = ctx.guarded_response
        else:
            slot: Literal["chat", "memory", "writing"] = (
                "writing" if turn.mode == InteractionMode.WRITING else "chat"
            )
            tools = self._active_memory_tools()
            ctx.raw_assistant_text = await self._stream_with_memory_tools(
                slot, ctx, ctx.context_bundle, tools
            )

        # Stage 7: on_output_pace
        ctx.output_bubbles = [OutputBubble(bubble_index=0, content=ctx.raw_assistant_text)]
        await self._run_stage("on_output_pace", ctx)

        # Stage 8: after_turn_commit (strictly isolated by turn.scope; single state entry)
        payload = TurnCommitPayload(
            turn_id=turn.turn_id,
            session_id=turn.session_id,
            scope=turn.scope,
            user_content=turn.merged_content,
            assistant_content=ctx.raw_assistant_text,
            created_at=turn.current_time.isoformat(timespec="seconds"),
            candidates=ctx.candidate_memories,
            skip_anti_junk=skip_anti_junk,
        )
        ctx.commit_receipt = await self.memory.commit_turn(turn.companion_id, payload)

        if ctx.state_proposal is not None and not ctx.crisis_triggered:
            ctx.state_commit_result = await self.state_manager.propose_and_commit(
                turn.companion_id, turn.turn_id, ctx.state_proposal
            )

        # Silent Pre-Compaction Memory Flush when approaching token budget threshold
        if (
            ctx.context_bundle is not None
            and turn.scope == "character"
            and self.memory.should_pre_compaction_flush(
                ctx.context_bundle.token_report.total_tokens
            )
        ):
            flush_report = await self.memory.pre_compaction_flush(
                turn.companion_id, recent_raw
            )
            ctx.metadata["flush_report"] = flush_report.model_dump()

        await self._run_stage("after_turn_commit", ctx)
        return ctx
