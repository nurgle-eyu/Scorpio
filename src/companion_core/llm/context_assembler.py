"""Prompt Cache 4-segment ContextBundle assembler with Preset & Prefix Diff support."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from typing import Literal

from companion_core.character.persona_engine import DE_AI_SKILL_BLOCK
from companion_core.config import AppConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.mvu import resolve_effective_workspace_vars
from companion_core.core.types import (
    ChatMessage,
    CoalescedTurn,
    CompanionState,
    ContextBundle,
    DepthInjection,
    HotMemorySnapshot,
    InteractionMode,
    LoreEntry,
    PrefixDiffEntry,
    PrefixDiffReport,
    PrefixItemDigest,
    RecalledMemory,
    TokenBudgetReport,
)
from companion_core.presets.compiler import PresetCompiler
from companion_core.presets.schema import PresetBundle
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

_SOUL_HEADER_RE = re.compile(r"^#\s*SOUL\s*[—–-]\s*(.+)$", re.MULTILINE)
_NAME_LINE_RE = re.compile(r"[-*]\s*(?:名字|称呼|姓名)[：:]\s*([^\n，。,；;（）()]+)")


def estimate_tokens(text: str) -> int:
    """Fast deterministic token estimator for mixed Chinese/English text."""
    if not text:
        return 0
    cjk_chars = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other_chars = len(text) - cjk_chars
    return max(1, int(cjk_chars * 1.15 + other_chars * 0.35))


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _extract_char_name(soul_md: str, fallback: str) -> str:
    m = _NAME_LINE_RE.search(soul_md)
    if m and m.group(1).strip():
        return m.group(1).strip()
    h = _SOUL_HEADER_RE.search(soul_md)
    if h and h.group(1).strip():
        return h.group(1).strip()
    return fallback


def _extract_user_name(user_md: str, fallback: str = "用户") -> str:
    m = _NAME_LINE_RE.search(user_md)
    if m and m.group(1).strip():
        return m.group(1).strip()
    return fallback


def compute_prefix_diff(
    prev_digests: Sequence[PrefixItemDigest],
    curr_digests: Sequence[PrefixItemDigest],
    *,
    compared_to_turn_id: str | None = None,
) -> PrefixDiffReport:
    """Compute exact item-level diff for Segment 1 and Segment 2 across consecutive turns."""
    def index_items(
        items: Sequence[PrefixItemDigest],
    ) -> dict[tuple[str, str, int], PrefixItemDigest]:
        # Imported cards can repeat an entry ID. Match each occurrence independently.
        indexed = {}
        occurrences: dict[tuple[str, str], int] = {}
        for item in items:
            key = (item.segment, item.item_id)
            ordinal = occurrences.get(key, 0)
            indexed[(*key, ordinal)] = item
            occurrences[key] = ordinal + 1
        return indexed

    previous_items = index_items(prev_digests)
    current_items = index_items(curr_digests)
    changed: list[PrefixDiffEntry] = []
    for key, d in previous_items.items():
        curr = current_items.get(key)
        if curr is None:
            changed.append(
                PrefixDiffEntry(
                    segment=d.segment,
                    item_id=d.item_id,
                    label=d.label,
                    change_type="removed",
                    prev_sha256=d.sha256,
                    curr_sha256=None,
                    prev_len=d.length,
                    curr_len=0,
                )
            )
        elif curr.sha256 != d.sha256:
            changed.append(
                PrefixDiffEntry(
                    segment=d.segment,
                    item_id=d.item_id,
                    label=curr.label,
                    change_type="modified",
                    prev_sha256=d.sha256,
                    curr_sha256=curr.sha256,
                    prev_len=d.length,
                    curr_len=curr.length,
                )
            )

    for key, d in current_items.items():
        if key not in previous_items:
            changed.append(
                PrefixDiffEntry(
                    segment=d.segment,
                    item_id=d.item_id,
                    label=d.label,
                    change_type="added",
                    prev_sha256=None,
                    curr_sha256=d.sha256,
                    prev_len=0,
                    curr_len=d.length,
                )
            )

    for segment in ("static_prefix", "semi_static_hot"):
        previous = [key for key in previous_items if key[0] == segment and key in current_items]
        common = [key for key in current_items if key[0] == segment and key in previous_items]
        for old_key, new_key in zip(previous, common, strict=True):
            if old_key != new_key:
                old = previous_items[old_key]
                moved = current_items[old_key]
                changed.append(
                    PrefixDiffEntry(
                        segment=old.segment,
                        item_id=old.item_id,
                        label=moved.label,
                        change_type="moved",
                        prev_sha256=old.sha256,
                        curr_sha256=moved.sha256,
                        prev_len=old.length,
                        curr_len=moved.length,
                    )
                )

    seg1_stable = not any(c.segment == "static_prefix" for c in changed)
    seg2_stable = not any(c.segment == "semi_static_hot" for c in changed)
    return PrefixDiffReport(
        compared_to_turn_id=compared_to_turn_id,
        segment1_stable=seg1_stable,
        segment2_stable=seg2_stable,
        stable=seg1_stable and seg2_stable,
        changed_items=changed,
    )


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
        preset: PresetBundle | None = None,
        char_name: str | None = None,
        user_name: str | None = None,
    ) -> ContextBundle:
        """Build a 4-segment ContextBundle with guaranteed prefix cache byte stability."""
        digests: list[PrefixItemDigest] = []
        static_parts: list[str] = []
        semi_parts: list[str] = []

        def _add_prefix_part(
            segment: Literal["static_prefix", "semi_static_hot"],
            item_id: str,
            label: str,
            text: str,
        ) -> None:
            cleaned = text.strip()
            if not cleaned:
                return
            if segment == "static_prefix":
                static_parts.append(cleaned)
            else:
                semi_parts.append(cleaned)
            digests.append(
                PrefixItemDigest(
                    segment=segment,
                    item_id=item_id,
                    label=label,
                    sha256=_sha256_text(cleaned),
                    length=len(cleaned),
                )
            )

        compiled_preset = None
        if preset is not None:
            resolved_char = char_name or _extract_char_name(hot.soul_md, turn.companion_id)
            resolved_user = user_name or _extract_user_name(hot.user_md, "用户")
            compiled_preset = PresetCompiler.compile(
                preset,
                mode=turn.mode,
                char_name=resolved_char,
                user_name=resolved_user,
                current_time=turn.current_time,
            )

        # [Segment 1] Completely static prefix — NEVER includes timestamps, state, or cold recall.
        char_strategy = self.config.features.character_strategy
        use_custom_takeover = (
            compiled_preset is not None
            and compiled_preset.take_over_framework
            and compiled_preset.source != "builtin"
        )
        use_builtin_preset = (
            compiled_preset is not None
            and compiled_preset.take_over_framework
            and compiled_preset.source == "builtin"
            and not (char_strategy == "raw_persona" and turn.mode == InteractionMode.CHAT)
        )

        if use_custom_takeover and compiled_preset is not None:
            # Imported/custom preset takes over framework rules cleanly (no legacy _MODE_GUIDELINES)
            for blk in compiled_preset.static_blocks:
                _add_prefix_part(
                    "static_prefix",
                    f"preset:{compiled_preset.preset_id}:{blk.entry_id}",
                    f"Preset: {blk.name}",
                    blk.content,
                )
            if hot.soul_md.strip():
                _add_prefix_part("static_prefix", "soul_md", "SOUL.md", hot.soul_md)
            for idx, skill_md in enumerate(hot.custom_skills_md):
                if skill_md.strip():
                    _add_prefix_part(
                        "static_prefix",
                        f"custom_skill:{idx}",
                        f"Custom Skill #{idx + 1}",
                        skill_md,
                    )
        elif use_builtin_preset and compiled_preset is not None:
            for blk in compiled_preset.static_blocks:
                _add_prefix_part(
                    "static_prefix",
                    f"preset:{compiled_preset.preset_id}:{blk.entry_id}",
                    f"Preset: {blk.name}",
                    blk.content,
                )
            if hot.soul_md.strip():
                _add_prefix_part("static_prefix", "soul_md", "SOUL.md", hot.soul_md)
            if hot.voice_anchors_md.strip() and turn.mode == InteractionMode.CHAT:
                _add_prefix_part(
                    "static_prefix",
                    "voice_anchors_md",
                    "skills/voice_anchors.md",
                    hot.voice_anchors_md,
                )
            if char_strategy == "skill_injected" and turn.mode == InteractionMode.CHAT:
                _add_prefix_part(
                    "static_prefix",
                    "de_ai_skill_block",
                    "De-AI Skill Block",
                    DE_AI_SKILL_BLOCK,
                )
            for idx, skill_md in enumerate(hot.custom_skills_md):
                if skill_md.strip():
                    _add_prefix_part(
                        "static_prefix",
                        f"custom_skill:{idx}",
                        f"Custom Skill #{idx + 1}",
                        skill_md,
                    )
        elif char_strategy == "raw_persona" and turn.mode == InteractionMode.CHAT:
            _add_prefix_part(
                "static_prefix",
                "framework_rules:raw_persona",
                "Framework Rules (raw_persona)",
                "[Framework Rules — Basic Companion Mode]\n"
                "- 扮演给定角色与用户对话，绝不编造未执行成功的外部工具操作。",
            )
            if hot.soul_md.strip():
                _add_prefix_part("static_prefix", "soul_md", "SOUL.md", hot.soul_md)
        else:
            _add_prefix_part(
                "static_prefix",
                f"framework_rules:{turn.mode.value}",
                f"Framework Rules ({turn.mode.value})",
                _MODE_GUIDELINES[turn.mode],
            )
            if compiled_preset is not None:
                for blk in compiled_preset.static_blocks:
                    _add_prefix_part(
                        "static_prefix",
                        f"preset:{compiled_preset.preset_id}:{blk.entry_id}",
                        f"Preset: {blk.name}",
                        blk.content,
                    )
            if hot.soul_md.strip():
                _add_prefix_part("static_prefix", "soul_md", "SOUL.md", hot.soul_md)
            if hot.voice_anchors_md.strip() and turn.mode == InteractionMode.CHAT:
                _add_prefix_part(
                    "static_prefix",
                    "voice_anchors_md",
                    "skills/voice_anchors.md",
                    hot.voice_anchors_md,
                )
            if char_strategy == "skill_injected" and turn.mode == InteractionMode.CHAT:
                _add_prefix_part(
                    "static_prefix",
                    "de_ai_skill_block",
                    "De-AI Skill Block",
                    DE_AI_SKILL_BLOCK,
                )
            for idx, skill_md in enumerate(hot.custom_skills_md):
                if skill_md.strip():
                    _add_prefix_part(
                        "static_prefix",
                        f"custom_skill:{idx}",
                        f"Custom Skill #{idx + 1}",
                        skill_md,
                    )

        if self.config.features.character_lorebook and constant_lore:
            for e in constant_lore:
                if e.content.strip():
                    _add_prefix_part(
                        "static_prefix",
                        f"constant_lore:{e.entry_id}",
                        f"Constant Lore: {e.title or e.entry_id}",
                        f"[Constant Lore: {e.title or e.entry_id}]\n{e.content.strip()}",
                    )
        static_prefix = "\n\n".join(static_parts)

        # [Segment 2] Semi-static hot tier — only changes on Flush/Dream/manual edit.
        if self.config.features.global_memory_shared and hot.user_global_md.strip():
            _add_prefix_part(
                "semi_static_hot", "user_global_md", "USER_GLOBAL.md", hot.user_global_md
            )
        if hot.user_md.strip():
            _add_prefix_part("semi_static_hot", "user_md", "USER.md", hot.user_md)
        if (
            turn.mode in (InteractionMode.WRITING, InteractionMode.RP)
            and hot.canon_sheet_md.strip()
        ):
            _add_prefix_part(
                "semi_static_hot", "canon_sheet_md", "canon_sheet.md", hot.canon_sheet_md
            )
        elif self.config.memory.strategy == "r1_observational":
            if hot.observations_md.strip():
                _add_prefix_part(
                    "semi_static_hot", "observations_md", "observations.md", hot.observations_md
                )
            elif hot.memory_md.strip():
                _add_prefix_part("semi_static_hot", "memory_md", "MEMORY.md", hot.memory_md)
        elif hot.memory_md.strip():
            _add_prefix_part("semi_static_hot", "memory_md", "MEMORY.md", hot.memory_md)
        semi_static_hot = "\n\n".join(semi_parts)

        # [Segment 3] Dynamic per-turn injection — strictly placed AFTER segments 1 & 2.
        dynamic_parts: list[str] = []
        if compiled_preset is not None:
            for blk in compiled_preset.dynamic_blocks:
                dynamic_parts.append(blk.content)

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

        # MVU workspace variables strictly in Segment 3 (NEVER Segment 1 or Segment 2)
        if turn.scope.startswith("workspace:") and turn.mode in (
            InteractionMode.RP,
            InteractionMode.WRITING,
        ):
            eff_vars, _ = resolve_effective_workspace_vars(
                state.workspace_vars, state.var_schemas, turn.scope
            )
            if eff_vars:
                var_lines = [f"[Workspace MVU Variables ({turn.scope})]"]
                for k in sorted(eff_vars.keys()):
                    var_lines.append(f"- {k}: {eff_vars[k]!r}")
                dynamic_parts.append("\n".join(var_lines))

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

        lore_depth_injections: list[DepthInjection] = []
        if self.config.features.character_lorebook and triggered_lore:
            seg3_lore_blocks: list[str] = []
            for e in triggered_lore:
                body = e.content.strip()
                if not body:
                    continue
                label = e.title or e.entry_id
                if e.depth > 0 or e.position == "at_depth":
                    lore_depth_injections.append(
                        DepthInjection(
                            entry_id=f"lore:{e.entry_id}",
                            name=label,
                            role=e.role,
                            depth=e.depth,
                            order=e.insertion_order,
                            content=f"[Triggered Lore: {label}]\n{body}",
                        )
                    )
                else:
                    seg3_lore_blocks.append(f"[Triggered Lore: {label} (depth={e.depth})]\n{body}")
            if seg3_lore_blocks:
                dynamic_parts.append("\n\n".join(seg3_lore_blocks))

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

        depth_injections: list[DepthInjection] = [
            *(compiled_preset.depth_injections if compiled_preset is not None else []),
            *lore_depth_injections,
        ]
        depth_tokens = sum(estimate_tokens(d.content) for d in depth_injections)
        recent_tokens = sum(estimate_tokens(m.content) for m in window) + depth_tokens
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
            depth_injections=depth_injections,
            sampling_overrides=(
                dict(compiled_preset.sampling_overrides) if compiled_preset is not None else {}
            ),
            merge_assistant_prefill=(
                compiled_preset.merge_assistant_prefill if compiled_preset is not None else True
            ),
            prefix_digests=digests,
            active_preset_id=(compiled_preset.preset_id if compiled_preset is not None else None),
        )
