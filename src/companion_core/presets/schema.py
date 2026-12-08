"""Modular preset schemas for Companion Core v0.3."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

PlacementKind = Literal["static_prefix", "dynamic_inject", "depth_message"]
PresetRole = Literal["system", "user", "assistant"]
ModeName = Literal["chat", "rp", "writing"]


class PresetSamplingParams(BaseModel):
    """Optional sampling parameter overrides imported from or configured in a preset."""

    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, ge=0.0, le=1.0)
    top_k: int | None = Field(default=None, ge=0, le=500)
    max_tokens: int | None = Field(default=None, ge=64, le=65536)
    frequency_penalty: float | None = Field(default=None, ge=-2.0, le=2.0)
    presence_penalty: float | None = Field(default=None, ge=-2.0, le=2.0)
    repetition_penalty: float | None = Field(default=None, ge=0.0, le=3.0)

    def to_override_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.model_dump().items() if v is not None}


class PresetEntry(BaseModel):
    """Single modular prompt entry inside a PresetBundle."""

    entry_id: str
    name: str
    role: PresetRole = "system"
    placement: PlacementKind = "static_prefix"
    depth: int = Field(default=0, ge=0, le=50)
    order: int = 100
    enabled: bool = True
    mode_scope: list[ModeName] = Field(default_factory=lambda: ["chat", "rp", "writing"])
    content: str = ""
    category: str = "general"
    is_marker: bool = False


class PresetBundle(BaseModel):
    """Complete modular prompt preset (builtin, custom, or imported from SillyTavern)."""

    preset_id: str
    name: str
    description: str = ""
    source: Literal["builtin", "st_import", "custom"] = "custom"
    default_for_mode: ModeName | None = None
    take_over_framework: bool = True
    merge_assistant_prefill: bool = True
    strip_cot_tags: bool = True
    sampling: PresetSamplingParams = Field(default_factory=PresetSamplingParams)
    entries: list[PresetEntry] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    def get_entry(self, entry_id: str) -> PresetEntry | None:
        for entry in self.entries:
            if entry.entry_id == entry_id:
                return entry
        return None
