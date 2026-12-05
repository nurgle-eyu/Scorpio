"""Phase 1 CharacterEngine with 3 controlled de-AI-tone organization candidates.

Note: Full CCv2/CCv3 PNG/JSON/.charx parsing and Lorebook engine belong to Phase 2;
Phase 1 focuses on controlled comparison of:
  1. raw_persona       — pure SOUL.md description only (baseline)
  2. soul_plus_anchors — concise SOUL.md + voice_anchors.md spoken few-shot anchors
  3. skill_injected    — concise SOUL.md + voice_anchors.md + modular interaction skill rules
"""

from __future__ import annotations

import re
from typing import Literal

from companion_core.core.types import (
    CharacterImportResult,
    CompanionState,
    HotMemorySnapshot,
    InteractionMode,
    LoreEntry,
    OutputBubble,
    PersonaBlocks,
)
from companion_core.memory.bundle import SoulBundleManager

DE_AI_SKILL_BLOCK = (
    "[Skill — Natural Companion Expression]\n"
    "- 先接住情绪再聊事情，绝不主动列 1/2/3 点建议或人生导师式总结。\n"
    "- 回复像微信/日常发消息一样简洁自然，控制在 1~3 句口语内，允许适度停顿与反问。\n"
    "- 禁止出现动作括号（如 *叹气*、（轻轻抱住））与客服套话（如“随时告诉我”“希望这能帮到你”）。\n"
    "- 记得住共同经历但不要生硬背诵记忆清单，自然带过即可。"
)

_RAW_MODE_GUIDELINE = (
    "[Framework Rules — Basic Companion Mode]\n"
    "- 扮演给定角色与用户对话，绝不编造未执行成功的外部工具操作。"
)

_PARAGRAPH_SPLIT_RE = re.compile(r"\n{2,}")


class Phase1CharacterEngine:
    """Implements CharacterEngine protocol for Phase 1 A/B de-AI-tone evaluation."""

    def __init__(
        self,
        bundle_manager: SoulBundleManager,
        *,
        strategy: Literal["raw_persona", "soul_plus_anchors", "skill_injected"] = (
            "soul_plus_anchors"
        ),
    ) -> None:
        self.bundle = bundle_manager
        self.strategy = strategy

    def import_card(self, payload: bytes, filename: str) -> CharacterImportResult:
        """Deferred to Phase 2 (CCv2/CCv3 PNG/JSON/.charx importer)."""
        raise NotImplementedError("CCv2/CCv3 card import is implemented in Phase 2.")

    def match_lorebook(
        self, companion_id: str, text: str, token_budget: int
    ) -> list[LoreEntry]:
        """Deferred to Phase 2 (Lorebook keyword/regex/budget trigger engine)."""
        return []

    def build_static_persona_from_hot(
        self,
        hot: HotMemorySnapshot,
        mode: InteractionMode,
        *,
        mode_guideline: str,
    ) -> str:
        """Build Segment 1 static persona text according to the active candidate strategy."""
        parts: list[str] = []
        if self.strategy == "raw_persona":
            parts.append(_RAW_MODE_GUIDELINE if mode == InteractionMode.CHAT else mode_guideline)
            if hot.soul_md.strip():
                parts.append(hot.soul_md.strip())
            return "\n\n".join(parts)

        # soul_plus_anchors & skill_injected both enforce mode-level prose isolation + anchors
        parts.append(mode_guideline)
        if hot.soul_md.strip():
            parts.append(hot.soul_md.strip())
        if hot.voice_anchors_md.strip() and mode == InteractionMode.CHAT:
            parts.append(hot.voice_anchors_md.strip())

        if self.strategy == "skill_injected":
            if mode == InteractionMode.CHAT:
                parts.append(DE_AI_SKILL_BLOCK)
            for skill_md in hot.custom_skills_md:
                if skill_md.strip():
                    parts.append(skill_md.strip())
        else:
            # soul_plus_anchors preserves any user-mounted custom skills
            for skill_md in hot.custom_skills_md:
                if skill_md.strip():
                    parts.append(skill_md.strip())

        return "\n\n".join(parts)

    def build_persona_blocks(
        self,
        companion_id: str,
        mode: InteractionMode,
        state: CompanionState,
        anti_rep_hint: str | None = None,
    ) -> PersonaBlocks:
        """Build static (Segment 1) and dynamic (Segment 3) persona blocks."""
        hot = self.bundle.load_hot_snapshot(companion_id, scope="character")
        static_persona = self.build_static_persona_from_hot(
            hot,
            mode,
            mode_guideline=_RAW_MODE_GUIDELINE,
        )
        dynamic_parts: list[str] = []
        if anti_rep_hint and anti_rep_hint.strip():
            dynamic_parts.append(f"[Style Diversity Hint]\n{anti_rep_hint.strip()}")
        if state.open_conflicts and mode == InteractionMode.CHAT:
            dynamic_parts.append(
                "[Emotional Continuity]\n当前存在尚未完全化解的隔阂，保持克制与真实情绪。"
            )
        return PersonaBlocks(
            static_persona=static_persona,
            dynamic_hints="\n\n".join(dynamic_parts),
        )

    def split_bubbles(
        self, text: str, mode: InteractionMode, enabled: bool
    ) -> list[OutputBubble]:
        """Basic multi-bubble split (full pacing heuristics expanded in Phase 2)."""
        cleaned = text.strip()
        if not cleaned:
            return [OutputBubble(bubble_index=0, content="")]
        if not enabled or mode != InteractionMode.CHAT:
            return [OutputBubble(bubble_index=0, content=cleaned)]
        segments = [seg.strip() for seg in _PARAGRAPH_SPLIT_RE.split(cleaned) if seg.strip()]
        if len(segments) <= 1:
            return [OutputBubble(bubble_index=0, content=cleaned)]
        return [
            OutputBubble(bubble_index=idx, content=seg, delay_ms=0 if idx == 0 else 450)
            for idx, seg in enumerate(segments)
        ]
