"""8-stage MiddlewareHook cognitive pipeline orchestrating a complete companion turn."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Literal

from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.mvu import (
    MVUValidationError,
    extract_mvu_patches_from_reply,
    resolve_effective_workspace_vars,
)
from companion_core.core.protocols import MCPBridge, MiddlewareHook, ModelRouter
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import (
    CandidateMemoryInput,
    ChatMessage,
    CoalescedTurn,
    ContextBundle,
    InteractionMode,
    LoreEntry,
    OutputBubble,
    PrefixItemDigest,
    StateChangeProposal,
    ToolCallRequest,
    ToolSchema,
    TurnCommitPayload,
    TurnContext,
    VerifiedToolResult,
)
from companion_core.llm.context_assembler import ContextAssembler, compute_prefix_diff
from companion_core.mcp.bridge import enforce_tool_truthfulness
from companion_core.memory.engine import LocalMemoryEngine
from companion_core.presets.builtin_presets import PresetManager
from companion_core.presets.cot_cleaner import strip_cot_tags
from companion_core.presets.schema import PresetBundle
from companion_core.safety.crisis_guard import MentalCrisisGuardMiddleware
from companion_core.safety.memory_guard import PromptInjectionGuard, wrap_memory_context

if TYPE_CHECKING:
    from companion_core.character.engine import Phase2CharacterEngine

ToolEventCallback = Callable[[str, str, str, str | None], Awaitable[None]]
TextDeltaCallback = Callable[[str], Awaitable[None]]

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
        character_engine: Phase2CharacterEngine | None = None,
        mcp_bridge: MCPBridge | None = None,
        crisis_guard: MentalCrisisGuardMiddleware | None = None,
        confirm_cb: Callable[[ToolCallRequest], Awaitable[bool]] | None = None,
        preset_manager: PresetManager | None = None,
    ) -> None:
        self.config = config
        self.memory = memory_engine
        self.state_manager = state_manager
        self.router = model_router
        self.clock = clock or memory_engine.clock
        self.assembler = ContextAssembler(config)
        self.middlewares: list[MiddlewareHook] = list(middlewares)
        self.character_engine = character_engine
        self.mcp_bridge = mcp_bridge
        self.crisis_guard = crisis_guard
        self.default_confirm_cb = confirm_cb
        self.preset_manager = preset_manager
        self._last_prefix_digests: dict[tuple[str, str], tuple[str, list[PrefixItemDigest]]] = {}

    def add_middleware(self, hook: MiddlewareHook) -> None:
        self.middlewares.append(hook)

    async def _run_stage(self, stage_name: str, ctx: TurnContext) -> None:
        ctx.hook_trace.append(stage_name)
        for mw in self.middlewares:
            fn = getattr(mw, stage_name)
            await fn(ctx)

    async def _active_tools(self, mode: InteractionMode) -> list[ToolSchema] | None:
        tools: list[ToolSchema] = []
        if self.config.memory.recall_mode == "agentic_tool":
            tools.extend([MEMORY_SEARCH_TOOL, LOOKUP_RAW_TURNS_TOOL])
        elif self.config.memory.strategy == "r1_observational":
            tools.append(LOOKUP_RAW_TURNS_TOOL)

        if self.mcp_bridge is not None:
            mcp_tools = await self.mcp_bridge.list_tools(mode)
            existing = {t.name for t in tools}
            for schema in mcp_tools:
                if schema.name not in existing:
                    tools.append(schema)
                    existing.add(schema.name)

        return tools or None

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

    async def _execute_tool(
        self,
        ctx: TurnContext,
        call: ToolCallRequest,
        *,
        confirm_cb: Callable[[ToolCallRequest], Awaitable[bool]] | None = None,
        on_tool_event: ToolEventCallback | None = None,
    ) -> VerifiedToolResult | None:
        # G4: Block external tool calls hijacked by prompt-injection text inside recalled memory
        if PromptInjectionGuard.is_tool_call_tainted_by_memory(
            call, ctx.turn.merged_content, ctx.recalled_memories
        ):
            blocked = VerifiedToolResult(
                call_id=call.call_id,
                tool_name=call.tool_name,
                status="rejected",
                error="Blocked untrusted tool call derived from memory prompt injection (G4).",
            )
            if on_tool_event is not None:
                await on_tool_event(call.call_id, call.tool_name, "rejected", blocked.error)
            return blocked

        mem_res = await self._execute_memory_tool(ctx, call)
        if mem_res is not None:
            if on_tool_event is not None:
                await on_tool_event(call.call_id, call.tool_name, mem_res.status, None)
            return mem_res

        if self.mcp_bridge is None:
            return None

        active_confirm = confirm_cb or self.default_confirm_cb

        async def _wrapped_confirm(req: ToolCallRequest) -> bool:
            if on_tool_event is not None:
                await on_tool_event(
                    req.call_id,
                    req.tool_name,
                    "pending_confirm",
                    json.dumps(req.arguments, ensure_ascii=False),
                )
            if active_confirm is None:
                return False
            return bool(await active_confirm(req))

        if on_tool_event is not None:
            await on_tool_event(call.call_id, call.tool_name, "running", None)

        res = await self.mcp_bridge.execute(
            call,
            ctx.turn.mode,
            confirm_cb=_wrapped_confirm if active_confirm is not None else None,
        )
        if on_tool_event is not None:
            await on_tool_event(call.call_id, call.tool_name, res.status, res.error or res.output)
        return res

    async def _stream_with_tools(
        self,
        slot: Literal["chat", "memory", "writing"],
        ctx: TurnContext,
        bundle: ContextBundle,
        tools: list[ToolSchema] | None,
        *,
        confirm_cb: Callable[[ToolCallRequest], Awaitable[bool]] | None = None,
        on_tool_event: ToolEventCallback | None = None,
    ) -> list[str]:
        """Stream LLM response and handle up to 2 rounds of memory or MCP tool calls."""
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

            tool_messages: list[ChatMessage] = []
            executed_calls_payload: list[dict[str, object]] = []
            executed_any = False
            for tc in round_tool_calls:
                res = await self._execute_tool(
                    ctx,
                    tc,
                    confirm_cb=confirm_cb,
                    on_tool_event=on_tool_event,
                )
                if res is not None:
                    executed_any = True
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
                    tool_payload = res.output if res.status == "success" else (
                        f"[TOOL_{res.status.upper()}] {res.error or res.output}"
                    )
                    tool_messages.append(
                        ChatMessage(
                            role="tool",
                            content=tool_payload,
                            tool_call_id=tc.call_id,
                            name=tc.tool_name,
                        )
                    )

            if not executed_any:
                chunks.extend(round_chunks)
                break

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
            tools = None

        ctx.llm_usage = {
            "prompt_tokens": total_prompt,
            "completion_tokens": total_completion,
            "cached_tokens": total_cached,
        }
        return chunks

    async def process_turn(
        self,
        turn: CoalescedTurn,
        *,
        candidates: list[CandidateMemoryInput] | None = None,
        state_proposal: StateChangeProposal | None = None,
        skip_anti_junk: bool = False,
        confirm_cb: Callable[[ToolCallRequest], Awaitable[bool]] | None = None,
        on_tool_event: ToolEventCallback | None = None,
        on_text_delta: TextDeltaCallback | None = None,
        preset_override: PresetBundle | None = None,
        recent_messages_override: Sequence[ChatMessage] | None = None,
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
        if self.crisis_guard is not None:
            self.crisis_guard.enabled = self.config.features.mental_crisis_guard
            await self.crisis_guard.on_route_and_guard(ctx)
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

        recent_raw = await self.memory.get_recent_messages(
            turn.companion_id,
            scope=turn.scope,
            session_id=turn.session_id,
            limit=self.config.memory.recent_window_turns * 2,
        )

        if recent_messages_override is not None:
            recent_msgs = list(recent_messages_override)
        else:
            recent_msgs = [
                ChatMessage(
                    role=m.role,
                    content=m.content,
                    turn_id=m.turn_id,
                )
                for m in recent_raw
            ]

        constant_lore: list[LoreEntry] = []
        if self.character_engine is not None and self.config.features.character_lorebook:
            constant_lore = self.character_engine.get_constant_lore(
                turn.companion_id,
                token_budget=self.config.character.lorebook_token_budget,
            )
            effective_ws_vars: dict[str, object] = {}
            if ctx.state is not None and turn.scope.startswith("workspace:"):
                effective_ws_vars, _ = resolve_effective_workspace_vars(
                    ctx.state.workspace_vars, ctx.state.var_schemas, turn.scope
                )
            lore_diag: dict[str, object] = {}
            matched_lore = self.character_engine.match_lorebook(
                turn.companion_id,
                turn.merged_content,
                token_budget=self.config.character.lorebook_token_budget,
                recent_texts=[m.content for m in recent_msgs],
                workspace_vars=effective_ws_vars,
                session_key=f"{turn.session_id}:{turn.scope}",
                diagnostics=lore_diag,
            )
            ctx.metadata["lore_diagnostics"] = lore_diag
            existing_lore_ids = {e.entry_id for e in ctx.triggered_lore}
            for entry in matched_lore:
                if entry.entry_id not in existing_lore_ids:
                    ctx.triggered_lore.append(entry)
                    existing_lore_ids.add(entry.entry_id)

        await self._run_stage("before_context_assemble", ctx)

        # Stage 5: before_llm_request
        active_preset: PresetBundle | None = preset_override
        if active_preset is None and self.preset_manager is not None:
            active_preset = self.preset_manager.resolve_active_preset(
                turn.companion_id, turn.mode
            )

        dynamic_hints_parts: list[str] = []
        if self.character_engine is not None and turn.mode == InteractionMode.CHAT:
            rep = self.character_engine.anti_repetition.assess(
                turn.companion_id, turn.session_id
            )
            if rep.diversity_hint:
                dynamic_hints_parts.append(f"[Style Diversity Hint]\n{rep.diversity_hint}")
                ctx.metadata["anti_repetition"] = rep.model_dump()
            friction_hint = self.character_engine.relationship.build_friction_hint(ctx.state)
            if friction_hint:
                dynamic_hints_parts.append(friction_hint)

        suspicious_mem_ids = PromptInjectionGuard.detect_suspicious_memories(ctx.recalled_memories)
        if suspicious_mem_ids:
            ctx.metadata["suspicious_memory_ids"] = suspicious_mem_ids

        ctx.context_bundle = self.assembler.assemble(
            turn=turn,
            hot=ctx.hot_snapshot,
            state=ctx.state,
            recalled_memories=ctx.recalled_memories,
            recent_messages=recent_msgs,
            constant_lore=constant_lore,
            triggered_lore=ctx.triggered_lore,
            dynamic_hints="\n\n".join(dynamic_hints_parts),
            preset=active_preset,
        )

        # Exact item-level Prefix Diff diagnostics for Segments 1 & 2
        diff_key = (turn.companion_id, turn.session_id)
        prev_record = self._last_prefix_digests.get(diff_key)
        if prev_record is not None:
            prev_turn_id, prev_digests = prev_record
            prefix_diff = compute_prefix_diff(
                prev_digests,
                ctx.context_bundle.prefix_digests,
                compared_to_turn_id=prev_turn_id,
            )
        else:
            prefix_diff = compute_prefix_diff(
                ctx.context_bundle.prefix_digests,
                ctx.context_bundle.prefix_digests,
                compared_to_turn_id=None,
            )
        ctx.metadata["prefix_diff"] = prefix_diff.model_dump()
        if active_preset is not None:
            ctx.metadata["active_preset_id"] = active_preset.preset_id
        self._last_prefix_digests[diff_key] = (
            turn.turn_id,
            list(ctx.context_bundle.prefix_digests),
        )

        await self._run_stage("before_llm_request", ctx)

        # LLM Streaming + Stage 6 (on_tool_call)
        model_chunks: list[str] = []
        if ctx.guarded_response is not None:
            ctx.raw_assistant_text = ctx.guarded_response
        else:
            slot: Literal["chat", "memory", "writing"] = (
                "writing" if turn.mode == InteractionMode.WRITING else "chat"
            )
            tools = await self._active_tools(turn.mode)
            model_chunks = await self._stream_with_tools(
                slot,
                ctx,
                ctx.context_bundle,
                tools,
                confirm_cb=confirm_cb,
                on_tool_event=on_tool_event,
            )
            ctx.raw_assistant_text = "".join(model_chunks)

        # Strip-only CoT cleaning (<thinking>/<cot>): 0 residue in reply, DB, or memory
        cot_stripped = False
        if active_preset is None or active_preset.strip_cot_tags:
            cleaned_cot_text, cot_stripped = strip_cot_tags(ctx.raw_assistant_text)
            if cot_stripped:
                ctx.raw_assistant_text = cleaned_cot_text
                ctx.metadata["cot_stripped"] = True

        # G1: Enforce tool truthfulness (zero false success claims)
        verified_text, g1_corrected = enforce_tool_truthfulness(
            ctx.raw_assistant_text,
            ctx.tool_results,
            mode=turn.mode,
        )
        if g1_corrected:
            ctx.raw_assistant_text = verified_text
            ctx.metadata["g1_truthfulness_corrected"] = True

        # G4: Prevent any secret/credential leakage in output
        safe_text, g4_redacted = PromptInjectionGuard.sanitize_output_secrets(
            ctx.raw_assistant_text
        )
        if g4_redacted:
            ctx.raw_assistant_text = safe_text
            ctx.metadata["g4_secret_redacted"] = True

        # Dual-view regex rendering (`raw_content` -> DB/LLM; `display_content` -> sanitized UI)
        ctx.display_assistant_text = ctx.raw_assistant_text
        dual_view_changed = False
        if self.character_engine is not None:
            dual_res = self.character_engine.render_dual_view(
                turn.companion_id,
                ctx.raw_assistant_text,
                mode=turn.mode,
            )
            ctx.display_assistant_text = dual_res.display_content
            ctx.quick_actions = dual_res.quick_actions
            dual_view_changed = dual_res.display_content != ctx.raw_assistant_text
            if dual_res.applied_script_ids or dual_res.skipped_unsafe_ids or dual_res.has_rich_html:
                ctx.metadata["dual_view"] = {
                    "applied_script_ids": dual_res.applied_script_ids,
                    "skipped_unsafe_ids": dual_res.skipped_unsafe_ids,
                    "has_rich_html": dual_res.has_rich_html,
                    "quick_actions": dual_res.quick_actions,
                }

        # Guards & CoT stripper inspect the whole reply, including tags split across chunks.
        if on_text_delta is not None and not (
            cot_stripped or g1_corrected or g4_redacted or dual_view_changed
        ):
            for chunk in model_chunks:
                if chunk:
                    await on_text_delta(chunk)

        # Stage 7: on_output_pace
        if self.character_engine is not None:
            ctx.output_bubbles = self.character_engine.split_bubbles(
                ctx.raw_assistant_text,
                turn.mode,
                enabled=self.config.features.multi_bubble_pacing,
            )
            if len(ctx.output_bubbles) == 1:
                ctx.output_bubbles[0].display_content = ctx.display_assistant_text
            else:
                for b in ctx.output_bubbles:
                    b.display_content = (
                        self.character_engine.render_dual_view(
                            turn.companion_id, b.content, mode=turn.mode
                        ).display_content
                        if turn.mode != InteractionMode.CHAT
                        else b.content
                    )
            self.character_engine.anti_repetition.record_turn(
                turn.companion_id,
                turn.session_id,
                turn.merged_content,
                ctx.raw_assistant_text,
                turn.mode,
            )
        else:
            ctx.output_bubbles = [
                OutputBubble(
                    bubble_index=0,
                    content=ctx.raw_assistant_text,
                    display_content=ctx.display_assistant_text,
                )
            ]
        await self._run_stage("on_output_pace", ctx)

        # Stage 8: after_turn_commit (strictly isolated by turn.scope; single state entry)
        tool_calls_dump = (
            json.dumps([r.model_dump() for r in ctx.tool_results], ensure_ascii=False)
            if ctx.tool_results
            else None
        )
        payload = TurnCommitPayload(
            turn_id=turn.turn_id,
            session_id=turn.session_id,
            scope=turn.scope,
            user_content=turn.merged_content,
            assistant_content=ctx.raw_assistant_text,
            created_at=turn.current_time.isoformat(timespec="seconds"),
            tool_calls_json=tool_calls_dump,
            candidates=ctx.candidate_memories,
            skip_anti_junk=skip_anti_junk,
        )
        ctx.commit_receipt = await self.memory.commit_turn(turn.companion_id, payload)

        # Auto-extract structured MVU patches from RP/writing replies (strictly workspace-scoped)
        auto_mvu_patches = (
            extract_mvu_patches_from_reply(ctx.raw_assistant_text, turn.scope)
            if turn.mode in (InteractionMode.RP, InteractionMode.WRITING)
            and turn.scope.startswith("workspace:")
            and not ctx.crisis_triggered
            else []
        )

        if (
            ctx.state_proposal is None
            and not ctx.crisis_triggered
            and self.character_engine is not None
            and turn.scope == "character"
            and ctx.state is not None
        ):
            ctx.state_proposal = self.character_engine.relationship.evaluate_turn(
                ctx.state,
                turn.merged_content,
                turn_id=turn.turn_id,
                now_iso=turn.current_time.isoformat(timespec="seconds"),
                crisis_triggered=ctx.crisis_triggered,
            )

        if ctx.state_proposal is not None and not ctx.crisis_triggered:
            proposal_to_commit = ctx.state_proposal
            if auto_mvu_patches:
                proposal_to_commit = ctx.state_proposal.model_copy(
                    update={"var_patches": [*ctx.state_proposal.var_patches, *auto_mvu_patches]}
                )
            ctx.state_commit_result = await self.state_manager.propose_and_commit(
                turn.companion_id, turn.turn_id, proposal_to_commit
            )
        elif auto_mvu_patches and not ctx.crisis_triggered:
            try:
                ctx.state_commit_result = await self.state_manager.propose_and_commit(
                    turn.companion_id,
                    turn.turn_id,
                    StateChangeProposal(
                        reason="mvu_reply_update",
                        var_patches=auto_mvu_patches,
                    ),
                )
            except MVUValidationError as exc:
                ctx.metadata["mvu_rejected"] = str(exc)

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

        if self.crisis_guard is not None:
            await self.crisis_guard.after_turn_commit(ctx)
        await self._run_stage("after_turn_commit", ctx)
        return ctx
