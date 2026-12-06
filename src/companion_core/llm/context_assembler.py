"""Prompt Cache 4-segment ContextBundle assembler (docs/01 section 5.6)."""

from __future__ import annotations

from collections.abc import Sequence

from companion_core.character.persona_engine import DE_AI_SKILL_BLOCK
from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.types import (
    ChatMessage,
    CoalescedTurn,
    CompanionState,
    ContextBundle,
    HotMemorySnapshot,
    InteractionMode,
    LoreEntry,
    RecalledMemory,
    TokenBudgetReport,
)
from companion_core.safety.memory_guard import wrap_memory_context

_MODE_GUIDELINES: dict[InteractionMode, str] = {
    InteractionMode.CHAT: (
        "[Framework Rules — Companion Chat Mode]\n"
        "- 以用户的经历与感受为中心，自然口语回复。\n"
        "- 禁止动作括号、旁白心理描写、三段式总结与未经请求的人生建议。\n"
        "- 绝不编造未执行成功的外部工具操作。"
    ),
    InteractionMode.RP: (
        "[Framework Rules — Roleplay Mode]\n"
        "- 当前处于角色扮演工作区，允许叙事与场景描写。\n"
        "- 严格遵守虚构工作区边界，不得将虚构剧情写入现实用户记忆，不得调用现实生活工具。"
    ),
    InteractionMode.WRITING: (
        "[Framework Rules — Creative Writing Mode]\n"
        "- 当前处于小说与长文创作工作区，聚焦大纲、设定集与正文协同创作。\n"
        "- 严格隔离虚构设定与现实记忆，禁用现实生活外部工具。"
    ),
}


def estimate_tokens(text: str) -> int:
    """Fast deterministic token estimator for mixed Chinese/English text."""
    if not text:
        return 0
    cjk_chars = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other_chars = len(text) - cjk_chars
    return max(1, int(cjk_chars * 1.15 + other_chars * 0.35))


class ContextAssembler:
    """Assembles ContextBundle strictly in static -> semi-static -> dynamic -> recent order."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    def assemble(
        self,
        *,
        turn: CoalescedTurn,
        hot: HotMemorySnapshot,
        state: CompanionState,
        recalled_memories: Sequence[RecalledMemory] = (),
        recent_messages: Sequence[ChatMessage] = (),
        constant_lore: Sequence[LoreEntry] = (),
        triggered_lore: Sequence[LoreEntry] = (),
        dynamic_hints: str = "",
    ) -> ContextBundle:
        """Build a 4-segment ContextBundle with guaranteed prefix cache byte stability."""
        # [Segment 1] Completely static prefix — NEVER includes timestamps, state, or cold recall.
        char_strategy = self.config.features.character_strategy
        static_parts: list[str] = []
        if char_strategy == "raw_persona" and turn.mode == InteractionMode.CHAT:
            static_parts.append(
                "[Framework Rules — Basic Companion Mode]\n"
                "- 扮演给定角色与用户对话，绝不编造未执行成功的外部工具操作。"
            )
            if hot.soul_md.strip():
                static_parts.append(hot.soul_md.strip())
        else:
            static_parts.append(_MODE_GUIDELINES[turn.mode])
            if hot.soul_md.strip():
                static_parts.append(hot.soul_md.strip())
            if hot.voice_anchors_md.strip() and turn.mode == InteractionMode.CHAT:
                static_parts.append(hot.voice_anchors_md.strip())
            if char_strategy == "skill_injected" and turn.mode == InteractionMode.CHAT:
                static_parts.append(DE_AI_SKILL_BLOCK)
            for skill_md in hot.custom_skills_md:
                if skill_md.strip():
                    static_parts.append(skill_md.strip())
        if self.config.features.character_lorebook and constant_lore:
            lore_text = "\n\n".join(
                f"[Constant Lore: {e.title or e.entry_id}]\n{e.content.strip()}"
                for e in constant_lore
                if e.content.strip()
            )
            if lore_text:
                static_parts.append(lore_text)
        static_prefix = "\n\n".join(static_parts)

        # [Segment 2] Semi-static hot tier — only changes on Flush/Dream/manual edit.
        semi_parts: list[str] = []
        if self.config.features.global_memory_shared and hot.user_global_md.strip():
            semi_parts.append(hot.user_global_md.strip())
        if hot.user_md.strip():
            semi_parts.append(hot.user_md.strip())
        if (
            turn.mode in (InteractionMode.WRITING, InteractionMode.RP)
            and hot.canon_sheet_md.strip()
        ):
            semi_parts.append(hot.canon_sheet_md.strip())
        elif self.config.memory.strategy == "r1_observational":
            if hot.observations_md.strip():
                semi_parts.append(hot.observations_md.strip())
            elif hot.memory_md.strip():
                semi_parts.append(hot.memory_md.strip())
        elif hot.memory_md.strip():
            semi_parts.append(hot.memory_md.strip())
        semi_static_hot = "\n\n".join(semi_parts)

        # [Segment 3] Dynamic per-turn injection — strictly placed AFTER segments 1 & 2.
        dynamic_parts: list[str] = []
        if self.config.features.temporal_awareness:
            elapsed_label = VirtualClock.format_elapsed_zh(turn.elapsed_since_last_sec)
            dynamic_parts.append(
                f"[Temporal Context]\n"
                f"- 当前时间: {turn.current_time.isoformat(timespec='seconds')}\n"
                f"- 距上次互动: {elapsed_label} ({int(turn.elapsed_since_last_sec)}s)"
            )

        state_lines = [
            "[Current State Snapshot]",
            f"- 情绪: {state.mood} (强度={state.mood_intensity:.2f})",
        ]
        if state.mood_evidence:
            state_lines.append(f"- 情绪依据: {state.mood_evidence}")
        if state.active_promises:
            promise_strs = [
                f"{p.description}" + (f" (截止: {p.due_at})" if p.due_at else "")
                for p in state.active_promises
                if p.status == "active"
            ]
            if promise_strs:
                state_lines.append("- 活跃承诺: " + "; ".join(promise_strs))
        if self.config.features.relationship_friction:
            state_lines.append(
                f"- 关系阶段: {state.relationship_stage} (信任={state.trust_level:.2f}, 阻力=开启)"
            )
            if state.open_conflicts:
                conflict_strs = [c.summary for c in state.open_conflicts if c.status != "resolved"]
                if conflict_strs:
                    state_lines.append("- 未解决冲突: " + "; ".join(conflict_strs))
        dynamic_parts.append("\n".join(state_lines))

        # Apply token budget trimming to cold memories if needed
        max_budget = self.config.memory.max_context_tokens
        static_tokens = estimate_tokens(static_prefix)
        semi_tokens = estimate_tokens(semi_static_hot)

        kept_recalled = list(recalled_memories)
        trimmed_cold = 0
        mem_block = wrap_memory_context(
            kept_recalled,
            include_persona_note=self.config.memory.persona_note_enabled,
        )
        while kept_recalled and (
            static_tokens + semi_tokens + estimate_tokens(mem_block) > int(max_budget * 0.75)
        ):
            kept_recalled.pop()
            trimmed_cold += 1
            mem_block = wrap_memory_context(
                kept_recalled,
                include_persona_note=self.config.memory.persona_note_enabled,
            )

        if mem_block:
            dynamic_parts.append(mem_block)

        if self.config.features.character_lorebook and triggered_lore:
            trig_text = "\n\n".join(
                f"[Triggered Lore: {e.title or e.entry_id} (depth={e.depth})]\n{e.content.strip()}"
                for e in triggered_lore
                if e.content.strip()
            )
            if trig_text:
                dynamic_parts.append(trig_text)

        if dynamic_hints.strip():
            dynamic_parts.append(dynamic_hints.strip())

        dynamic_inject = "\n\n".join(dynamic_parts)
        dynamic_tokens = estimate_tokens(dynamic_inject)

        # [Segment 4] Recent sliding window + current coalesced user turn
        window: list[ChatMessage] = list(recent_messages)
        current_user_msg = ChatMessage(
            role="user",
            content=turn.merged_content,
            turn_id=turn.turn_id,
            created_at=turn.current_time,
        )
        window.append(current_user_msg)

        remaining_budget = max(256, max_budget - static_tokens - semi_tokens - dynamic_tokens)
        trimmed_recent = 0
        while (
            len(window) > 1
            and sum(estimate_tokens(m.content) for m in window) > remaining_budget
        ):
            window.pop(0)
            trimmed_recent += 1

        recent_tokens = sum(estimate_tokens(m.content) for m in window)
        total_tokens = static_tokens + semi_tokens + dynamic_tokens + recent_tokens

        return ContextBundle(
            static_prefix=static_prefix,
            semi_static_hot=semi_static_hot,
            dynamic_inject=dynamic_inject,
            recent_window=window,
            token_report=TokenBudgetReport(
                static_prefix_tokens=static_tokens,
                semi_static_hot_tokens=semi_tokens,
                dynamic_inject_tokens=dynamic_tokens,
                recent_window_tokens=recent_tokens,
                total_tokens=total_tokens,
                max_budget_tokens=max_budget,
                trimmed_recent_messages=trimmed_recent,
                trimmed_cold_memories=trimmed_cold,
            ),
        )
