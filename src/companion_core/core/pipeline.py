"""8-stage MiddlewareHook cognitive pipeline orchestrating a complete companion turn."""

from __future__ import annotations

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
    InteractionMode,
    OutputBubble,
    StateChangeProposal,
    TurnCommitPayload,
    TurnContext,
)
from companion_core.llm.context_assembler import ContextAssembler
from companion_core.memory.engine import LocalMemoryEngine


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
        if self.config.memory.recall_mode == "auto_prefetch":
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
            chunks: list[str] = []
            async for event in self.router.stream_chat(slot, ctx.context_bundle):
                if event.event_type == "delta":
                    chunks.append(event.delta)
                elif event.event_type == "tool_call" and event.tool_call is not None:
                    ctx.hook_trace.append("on_tool_call")
                    for mw in self.middlewares:
                        await mw.on_tool_call(ctx, event.tool_call)
            ctx.raw_assistant_text = "".join(chunks)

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

        await self._run_stage("after_turn_commit", ctx)
        return ctx
