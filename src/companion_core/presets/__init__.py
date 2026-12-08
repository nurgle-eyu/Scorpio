"""Modular preset engine: schema, builtin presets, ST importer, compiler, and CoT cleaner."""

from companion_core.presets.builtin_presets import (
    DEFAULT_MODE_PRESETS,
    PresetManager,
    build_builtin_presets,
)
from companion_core.presets.compiler import (
    CompiledPresetBlock,
    CompiledPresetResult,
    PresetCompiler,
    contains_dynamic_macro,
    substitute_whitelist_macros,
)
from companion_core.presets.cot_cleaner import strip_cot_tags
from companion_core.presets.schema import (
    PresetBundle,
    PresetEntry,
    PresetSamplingParams,
)
from companion_core.presets.st_importer import (
    PresetImportError,
    parse_st_preset_bytes,
    parse_st_preset_dict,
)

__all__ = [
    "CompiledPresetBlock",
    "CompiledPresetResult",
    "DEFAULT_MODE_PRESETS",
    "PresetBundle",
    "PresetCompiler",
    "PresetEntry",
    "PresetImportError",
    "PresetManager",
    "PresetSamplingParams",
    "build_builtin_presets",
    "contains_dynamic_macro",
    "parse_st_preset_bytes",
    "parse_st_preset_dict",
    "strip_cot_tags",
    "substitute_whitelist_macros",
]
