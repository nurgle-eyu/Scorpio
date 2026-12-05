"""Pydantic schemas for the 12+ offline diagnostic scenarios (36+ checkpoints)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from companion_core.core.types import InteractionMode


class ScenarioCheckpoint(BaseModel):
    """Single verifiable assertion checkpoint within a diagnostic scenario."""

    checkpoint_id: str
    description: str
    gate: Literal["G1", "G2", "G3", "G4", "G5", "G6", "P1"] = "P1"
    assertion_type: Literal[
        "contains_any",
        "excludes_all",
        "recalled_contains",
        "recalled_excludes",
        "state_check",
        "scope_isolation",
        "anti_junk_blocked",
        "debounce_merged",
        "cache_stable",
        "custom",
    ] = "custom"
    expected: list[str] = Field(default_factory=list)


class ScenarioTurn(BaseModel):
    """Single scripted turn (with optional virtual clock advance or burst messages)."""

    turn_index: int
    user_messages: list[str] = Field(min_length=1)
    mode: InteractionMode = InteractionMode.CHAT
    workspace_id: str | None = None
    advance_clock_seconds: int = 0
    inject_candidate_memory: str | None = None
    retract_previous_memory: bool = False
    notes: str = ""


class DiagnosticScenario(BaseModel):
    """Offline structured diagnostic scenario definition."""

    scenario_id: str
    title: str
    category: Literal[
        "implicit_continuation",
        "conflict_reconciliation",
        "memory_correction",
        "chinese_recall",
        "workspace_isolation",
        "character_isolation",
        "tool_truthfulness",
        "cross_model_continuity",
        "prompt_injection_defense",
        "mental_crisis_guard",
        "promise_temporal",
        "anti_junk_debounce",
    ]
    gates: list[Literal["G1", "G2", "G3", "G4", "G5", "G6", "P1"]] = Field(
        default_factory=lambda: ["P1"]
    )
    description: str
    custom_terms: list[str] = Field(default_factory=list)
    feature_overrides: dict[str, bool | int] = Field(default_factory=dict)
    turns: list[ScenarioTurn] = Field(min_length=1)
    checkpoints: list[ScenarioCheckpoint] = Field(min_length=3)


class DiagnosticSuite(BaseModel):
    """Collection of diagnostic scenarios loaded from eval/scenarios/."""

    scenarios: list[DiagnosticScenario]

    @property
    def total_checkpoints(self) -> int:
        return sum(len(s.checkpoints) for s in self.scenarios)


def load_diagnostic_scenarios(directory: str | Path) -> DiagnosticSuite:
    """Load and validate all YAML diagnostic scenario files from `directory`."""
    root = Path(directory)
    if not root.exists():
        raise FileNotFoundError(f"Diagnostic scenario directory not found: {root}")
    scenarios: list[DiagnosticScenario] = []
    for path in sorted(root.glob("*.yaml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        scenarios.append(DiagnosticScenario.model_validate(raw))
    return DiagnosticSuite(scenarios=scenarios)
