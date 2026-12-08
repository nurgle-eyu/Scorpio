"""Preset compiler with whitelist macro substitution and cache-safe dynamic demotion."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from companion_core.core.types import DepthInjection, InteractionMode
from companion_core.presets.schema import PresetBundle

# Dynamic temporal macros MUST NEVER enter Segment 1 (static_prefix)
_DYNAMIC_MACRO_RE = re.compile(
    r"\{\{\s*(date|time|isodate|isotime|weekday|idle_duration)\s*\}\}",
    re.IGNORECASE,
)

# Static identity macros safe for Segment 1 (stable across all turns)
_CHAR_MACRO_RE = re.compile(r"\{\{\s*char\s*\}\}", re.IGNORECASE)
_USER_MACRO_RE = re.compile(r"\{\{\s*user\s*\}\}", re.IGNORECASE)

_DATE_MACRO_RE = re.compile(r"\{\{\s*(?:date|isodate)\s*\}\}", re.IGNORECASE)
_TIME_MACRO_RE = re.compile(r"\{\{\s*(?:time|isotime)\s*\}\}", re.IGNORECASE)
_WEEKDAY_MACRO_RE = re.compile(r"\{\{\s*weekday\s*\}\}", re.IGNORECASE)

_WEEKDAYS_ZH = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


@dataclass
class CompiledPresetBlock:
    """Single compiled entry destined for static_prefix or dynamic_inject."""

    entry_id: str
    name: str
    role: str
    content: str
    demoted_from_static: bool = False


@dataclass
class CompiledPresetResult:
    """Output of compiling a PresetBundle for a specific turn and mode."""

    preset_id: str
    preset_name: str
    source: str
    take_over_framework: bool
    merge_assistant_prefill: bool
    strip_cot_tags: bool
    static_blocks: list[CompiledPresetBlock] = field(default_factory=list)
    dynamic_blocks: list[CompiledPresetBlock] = field(default_factory=list)
    depth_injections: list[DepthInjection] = field(default_factory=list)
    sampling_overrides: dict[str, Any] = field(default_factory=dict)
    auto_demoted_entry_ids: list[str] = field(default_factory=list)


def substitute_whitelist_macros(
    text: str,
    *,
    char_name: str,
    user_name: str,
    current_time: datetime | None = None,
    allow_dynamic: bool = True,
) -> str:
    """Apply strict whitelist macro substitution ({{char}}, {{user}}, {{date}}, {{time}})."""
    out = _CHAR_MACRO_RE.sub(char_name, text)
    out = _USER_MACRO_RE.sub(user_name, out)
    if allow_dynamic and current_time is not None:
        out = _DATE_MACRO_RE.sub(current_time.strftime("%Y-%m-%d"), out)
        out = _TIME_MACRO_RE.sub(current_time.strftime("%H:%M"), out)
        out = _WEEKDAY_MACRO_RE.sub(_WEEKDAYS_ZH[current_time.weekday()], out)
    return out


def contains_dynamic_macro(text: str) -> bool:
    """Return True if text contains any temporal/dynamic macro that would break prefix cache."""
    return bool(_DYNAMIC_MACRO_RE.search(text))


class PresetCompiler:
    """Compiles a PresetBundle into cache-safe static, dynamic, and depth-injected segments."""

    @staticmethod
    def compile(
        preset: PresetBundle,
        *,
        mode: InteractionMode,
        char_name: str,
        user_name: str,
        current_time: datetime,
    ) -> CompiledPresetResult:
        result = CompiledPresetResult(
            preset_id=preset.preset_id,
            preset_name=preset.name,
            source=preset.source,
            take_over_framework=preset.take_over_framework,
            merge_assistant_prefill=preset.merge_assistant_prefill,
            strip_cot_tags=preset.strip_cot_tags,
            sampling_overrides=preset.sampling.to_override_dict(),
        )

        # Sort relative entries deterministically by `order` ascending
        sorted_entries = sorted(
            enumerate(preset.entries),
            key=lambda pair: (pair[1].order, pair[0]),
        )

        for _idx, entry in sorted_entries:
            if not entry.enabled or entry.is_marker:
                continue
            if mode.value not in entry.mode_scope:
                continue
            raw_content = entry.content.strip()
            if not raw_content:
                continue

            has_dyn_macro = contains_dynamic_macro(raw_content)

            if entry.placement == "depth_message":
                rendered = substitute_whitelist_macros(
                    raw_content,
                    char_name=char_name,
                    user_name=user_name,
                    current_time=current_time,
                    allow_dynamic=True,
                )
                if rendered.strip():
                    result.depth_injections.append(
                        DepthInjection(
                            entry_id=entry.entry_id,
                            name=entry.name,
                            role=entry.role,
                            depth=entry.depth,
                            order=entry.order,
                            content=rendered.strip(),
                        )
                    )
            elif entry.placement == "dynamic_inject" or has_dyn_macro:
                # Auto-demote static_prefix entries containing {{date}}/{{time}} into Segment 3
                demoted = entry.placement == "static_prefix" and has_dyn_macro
                rendered = substitute_whitelist_macros(
                    raw_content,
                    char_name=char_name,
                    user_name=user_name,
                    current_time=current_time,
                    allow_dynamic=True,
                )
                if rendered.strip():
                    result.dynamic_blocks.append(
                        CompiledPresetBlock(
                            entry_id=entry.entry_id,
                            name=entry.name,
                            role=entry.role,
                            content=rendered.strip(),
                            demoted_from_static=demoted,
                        )
                    )
                    if demoted:
                        result.auto_demoted_entry_ids.append(entry.entry_id)
            else:
                # Strictly static Segment 1: only {{char}} and {{user}} substituted
                rendered = substitute_whitelist_macros(
                    raw_content,
                    char_name=char_name,
                    user_name=user_name,
                    current_time=None,
                    allow_dynamic=False,
                )
                if rendered.strip():
                    result.static_blocks.append(
                        CompiledPresetBlock(
                            entry_id=entry.entry_id,
                            name=entry.name,
                            role=entry.role,
                            content=rendered.strip(),
                            demoted_from_static=False,
                        )
                    )

        return result
