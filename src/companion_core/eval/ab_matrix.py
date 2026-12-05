"""Controlled-variable A/B selection matrix for Phase 1 architecture decisions."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from companion_core.config import AppConfig
from companion_core.core.protocols import ModelRouter
from companion_core.eval.diagnostic_runner import DiagnosticRunResult, run_diagnostic_suite


class ABVariantSpec(BaseModel):
    """One controlled-variable configuration variant in the Phase 1 A/B matrix."""

    variant_id: str
    axis: Literal["memory_strategy", "recall_mode", "persona_note", "character_style"]
    description: str
    memory_strategy: Literal["r1_observational", "r2_hybrid"] = "r2_hybrid"
    recall_mode: Literal["auto_prefetch", "agentic_tool"] = "auto_prefetch"
    persona_note_enabled: bool = True
    character_strategy: Literal["raw_persona", "soul_plus_anchors", "skill_injected"] = (
        "soul_plus_anchors"
    )


class ABVariantResult(BaseModel):
    """Measured outcome of one variant across the 12-scenario diagnostic suite."""

    spec: ABVariantSpec
    diagnostic: DiagnosticRunResult


class ABMatrixResult(BaseModel):
    """Complete controlled-variable comparison matrix for Phase 1 selection."""

    mode: Literal["mock", "real"]
    variants: list[ABVariantResult] = Field(default_factory=list)


def default_phase1_ab_variants() -> list[ABVariantSpec]:
    """Build the canonical Phase 1 controlled-variable comparison matrix (docs/01 §5.7, docs/03)."""
    return [
        # Axis 1: R1 observational vs R2 hybrid
        ABVariantSpec(
            variant_id="mem_r1_observational",
            axis="memory_strategy",
            description="R1: 强热层持续观察流 + lookup_raw_turns 原文回查",
            memory_strategy="r1_observational",
            recall_mode="auto_prefetch",
            persona_note_enabled=True,
            character_strategy="soul_plus_anchors",
        ),
        ABVariantSpec(
            variant_id="mem_r2_hybrid",
            axis="memory_strategy",
            description="R2: 薄 MEMORY.md + 双时间混合检索(FTS5/Vec/1~2跳边) + MMR",
            memory_strategy="r2_hybrid",
            recall_mode="auto_prefetch",
            persona_note_enabled=True,
            character_strategy="soul_plus_anchors",
        ),
        # Axis 2: auto_prefetch vs agentic_tool
        ABVariantSpec(
            variant_id="recall_agentic_tool",
            axis="recall_mode",
            description="Agentic 按需工具查记忆 (memory_search / lookup_raw_turns)",
            memory_strategy="r2_hybrid",
            recall_mode="agentic_tool",
            persona_note_enabled=True,
            character_strategy="soul_plus_anchors",
        ),
        # Axis 3: pure objective vs objective + persona_note
        ABVariantSpec(
            variant_id="perspective_objective_only",
            axis="persona_note",
            description="纯客观事实单轨 (persona_note_enabled=false)",
            memory_strategy="r2_hybrid",
            recall_mode="auto_prefetch",
            persona_note_enabled=False,
            character_strategy="soul_plus_anchors",
        ),
        # Axis 4: Character & de-AI-tone organization (3 candidates)
        ABVariantSpec(
            variant_id="char_raw_persona",
            axis="character_style",
            description="基线：纯人设文本 (SOUL.md only，无风格锚点/去AI味规范)",
            memory_strategy="r2_hybrid",
            recall_mode="auto_prefetch",
            persona_note_enabled=True,
            character_strategy="raw_persona",
        ),
        ABVariantSpec(
            variant_id="char_skill_injected",
            axis="character_style",
            description="Skill 挂载：精简 SOUL.md + voice_anchors.md + 去 AI 味互动 Skill",
            memory_strategy="r2_hybrid",
            recall_mode="auto_prefetch",
            persona_note_enabled=True,
            character_strategy="skill_injected",
        ),
    ]


async def run_ab_matrix(
    base_config: AppConfig,
    *,
    variants: list[ABVariantSpec] | None = None,
    scenarios_dir: str | Path = "eval/scenarios",
    mode: Literal["mock", "real"] = "mock",
    router_factory: Callable[[AppConfig], ModelRouter] | None = None,
) -> ABMatrixResult:
    """Run controlled-variable A/B comparison across all Phase 1 candidate variants."""
    chosen = variants or default_phase1_ab_variants()
    results: list[ABVariantResult] = []

    for spec in chosen:
        cfg = base_config.model_copy(deep=True)
        cfg.memory.strategy = spec.memory_strategy
        cfg.memory.recall_mode = spec.recall_mode
        cfg.memory.persona_note_enabled = spec.persona_note_enabled
        cfg.features.character_strategy = spec.character_strategy

        diag = await run_diagnostic_suite(
            cfg,
            scenarios_dir=scenarios_dir,
            router_factory=router_factory,
        )
        results.append(ABVariantResult(spec=spec, diagnostic=diag))

    return ABMatrixResult(mode=mode, variants=results)
