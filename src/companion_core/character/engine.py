"""Full Phase 2 CharacterEngine implementing the CharacterEngine Protocol."""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from typing import Any

from companion_core.character.anti_repetition import AntiRepetitionMonitor
from companion_core.character.card_importer import import_character_card
from companion_core.character.lorebook import LorebookEngine
from companion_core.character.pacing import split_multi_bubbles
from companion_core.character.persona_engine import Phase1CharacterEngine
from companion_core.character.regex_pipeline import DualViewResult, RegexPipeline
from companion_core.character.relationship import RelationshipEvolutionEngine
from companion_core.config import AppConfig
from companion_core.core.types import (
    CharacterImportResult,
    CompanionState,
    InteractionMode,
    LoreEntry,
    OutputBubble,
    PersonaBlocks,
)
from companion_core.memory.bundle import SoulBundleManager


class Phase2CharacterEngine:
    """Complete Character & Expression Engine (CCv2/CCv3, Lorebook, friction, pacing, anti-rep)."""

    def __init__(
        self,
        config: AppConfig,
        bundle_manager: SoulBundleManager,
    ) -> None:
        self.config = config
        self.bundle = bundle_manager
        self._persona = Phase1CharacterEngine(
            bundle_manager,
            strategy=config.features.character_strategy,
        )
        self.lorebook = LorebookEngine(
            bundle_manager,
            max_entries=config.character.import_limits.max_lore_entries,
            scan_depth=config.character.lorebook_scan_depth,
        )
        self.regex = RegexPipeline(bundle_manager)
        self.relationship = RelationshipEvolutionEngine(
            friction_enabled=config.features.relationship_friction,
        )
        self.anti_repetition = AntiRepetitionMonitor(
            window_size=config.character.anti_repetition_window,
        )

    def sync_config(self, config: AppConfig) -> None:
        """Refresh orthogonal toggle settings dynamically (e.g. via PATCH /config)."""
        self.config = config
        self._persona.strategy = config.features.character_strategy
        self.relationship.friction_enabled = config.features.relationship_friction
        self.lorebook.scan_depth = config.character.lorebook_scan_depth
        self.lorebook.max_entries = config.character.import_limits.max_lore_entries

    def import_card(
        self,
        payload: bytes,
        filename: str,
        *,
        companion_id: str | None = None,
        overwrite: bool = False,
    ) -> CharacterImportResult:
        return import_character_card(
            self.bundle,
            payload,
            filename,
            companion_id=companion_id,
            limits=self.config.character.import_limits,
            overwrite=overwrite,
        )

    def get_constant_lore(
        self, companion_id: str, token_budget: int | None = None
    ) -> list[LoreEntry]:
        if not self.config.features.character_lorebook:
            return []
        budget = (
            token_budget
            if token_budget is not None
            else self.config.character.lorebook_token_budget
        )
        return self.lorebook.get_constant_entries(companion_id, token_budget=budget)

    def match_lorebook(
        self,
        companion_id: str,
        text: str,
        token_budget: int,
        *,
        recent_texts: Sequence[str] = (),
        workspace_vars: Mapping[str, Any] | None = None,
        session_key: str | None = None,
        turn_index: int | None = None,
        max_recursion_depth: int = 3,
        rng: random.Random | None = None,
        diagnostics: dict[str, Any] | None = None,
    ) -> list[LoreEntry]:
        if not self.config.features.character_lorebook:
            return []
        return self.lorebook.match(
            companion_id,
            text,
            token_budget,
            recent_texts=recent_texts,
            workspace_vars=workspace_vars,
            session_key=session_key,
            turn_index=turn_index,
            max_recursion_depth=max_recursion_depth,
            rng=rng,
            diagnostics=diagnostics,
        )

    def render_dual_view(
        self,
        companion_id: str,
        raw_content: str,
        *,
        mode: InteractionMode = InteractionMode.RP,
        depth: int = 0,
        is_edit: bool = False,
    ) -> DualViewResult:
        return self.regex.render_dual_view(
            companion_id,
            raw_content,
            mode=mode,
            depth=depth,
            is_edit=is_edit,
        )

    def build_persona_blocks(
        self,
        companion_id: str,
        mode: InteractionMode,
        state: CompanionState,
        anti_rep_hint: str | None = None,
    ) -> PersonaBlocks:
        self._persona.strategy = self.config.features.character_strategy
        base = self._persona.build_persona_blocks(
            companion_id,
            mode,
            state,
            anti_rep_hint=anti_rep_hint,
        )
        dynamic_parts: list[str] = []
        if base.dynamic_hints:
            dynamic_parts.append(base.dynamic_hints)
        if mode == InteractionMode.CHAT:
            friction_hint = self.relationship.build_friction_hint(state)
            if friction_hint:
                dynamic_parts.append(friction_hint)
        return PersonaBlocks(
            static_persona=base.static_persona,
            dynamic_hints="\n\n".join(dynamic_parts),
        )

    def split_bubbles(
        self, text: str, mode: InteractionMode, enabled: bool
    ) -> list[OutputBubble]:
        return split_multi_bubbles(text, mode, enabled=enabled)
