"""Neutral SillyTavern Completion Preset JSON importer.

Supports:
  1. General structured ST Completion Presets (`prompts[]` + `prompt_order[]`, roles,
     enabled toggles, sampling parameters, assistant prefill entries).
  2. High-modularity multi-toggle ST Presets (categorized toggles, style switches,
     priority rules, exact `injection_position=1` + `injection_depth` depth insertion).

Enforces structural, byte-size, and safety bounds ONLY — zero keyword content censorship.
"""

from __future__ import annotations

import json
import re
import zlib
from typing import Any

from companion_core.presets.schema import (
    ModeName,
    PlacementKind,
    PresetBundle,
    PresetEntry,
    PresetRole,
    PresetSamplingParams,
)
from companion_core.safety.sandbox import SandboxViolationError, validate_identifier

MAX_PRESET_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_PRESET_ENTRIES = 250
MAX_ENTRY_CONTENT_CHARS = 120_000

_SLUG_INVALID_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_SCRIPT_TAG_RE = re.compile(r"<\s*script\b", re.IGNORECASE)

# Standard ST placeholder markers that represent dynamic slots rather than prompt text
_ST_MARKER_IDS = frozenset(
    {
        "worldInfoBefore",
        "worldInfoAfter",
        "charDescription",
        "charPersonality",
        "scenario",
        "personaDescription",
        "dialogueExamples",
        "chatHistory",
    }
)


class PresetImportError(ValueError):
    """Raised when an imported preset fails JSON, structural, or size validation."""


def _derive_preset_id(name: str, fallback: str = "st_preset") -> str:
    slug = _SLUG_INVALID_RE.sub("_", name.strip()).strip("_-").lower()
    if slug and slug[0].isalnum():
        return slug[:64]
    digest = zlib.crc32(name.encode("utf-8")) & 0xFFFFFFFF
    return f"{fallback}_{digest:08x}"[:64]


def _coerce_role(raw_role: Any) -> PresetRole:
    val = str(raw_role or "system").strip().lower()
    if val in ("system", "user", "assistant"):
        return val  # type: ignore[return-value]
    return "system"


def _coerce_float(raw: Any, *, lo: float, hi: float) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return max(lo, min(hi, val))


def _coerce_int(raw: Any, *, lo: int, hi: int) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None
    return max(lo, min(hi, val))


def _extract_order_list(raw_order: Any) -> list[dict[str, Any]]:
    """Extract ordered identifier/enabled pairs from ST `prompt_order`."""
    if not isinstance(raw_order, list) or not raw_order:
        return []

    # Format A: [{"character_id": 100001, "order": [{"identifier": ..., "enabled": ...}]}]
    if all(isinstance(item, dict) and "order" in item for item in raw_order):
        chosen: dict[str, Any] | None = None
        for bucket in raw_order:
            if bucket.get("character_id") == 100001 and isinstance(bucket.get("order"), list):
                chosen = bucket
                break
        if chosen is None:
            # Prefer the last non-empty bucket (ST appends active character order last)
            for bucket in reversed(raw_order):
                if isinstance(bucket.get("order"), list) and bucket["order"]:
                    chosen = bucket
                    break
        if chosen is not None and isinstance(chosen.get("order"), list):
            return [x for x in chosen["order"] if isinstance(x, dict)]
        return []

    # Format B: [{"identifier": "...", "enabled": true}, ...]
    return [x for x in raw_order if isinstance(x, dict) and x.get("identifier")]


def _infer_category(entry_id: str, name: str, raw_entry: dict[str, Any]) -> str:
    explicit = str(raw_entry.get("category") or "").strip()
    if explicit:
        return explicit[:48]
    low = f"{entry_id} {name}".lower()
    if any(k in low for k in ("style", "文风", "润色", "prose", "tone")):
        return "style"
    if any(k in low for k in ("cot", "think", "思考", "推演")):
        return "reasoning"
    if any(k in low for k in ("mvu", "state", "status", "状态", "变量")):
        return "state"
    if any(k in low for k in ("priority", "rule", "优先级", "协议", "约束", "system", "main")):
        return "core"
    return "module"


def parse_st_preset_bytes(
    payload: bytes,
    *,
    filename: str = "preset.json",
    preset_id: str | None = None,
    name_override: str | None = None,
    mode_scope: list[ModeName] | None = None,
) -> PresetBundle:
    """Parse raw UTF-8 JSON bytes of a SillyTavern Completion Preset or native PresetBundle."""
    if not payload:
        raise PresetImportError("Empty preset payload.")
    if len(payload) > MAX_PRESET_BYTES:
        raise PresetImportError(
            f"Preset payload size ({len(payload)} bytes) exceeds {MAX_PRESET_BYTES} byte limit."
        )
    try:
        raw = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PresetImportError(f"Invalid preset JSON: {exc}") from exc

    if not isinstance(raw, dict):
        raise PresetImportError("Preset JSON root must be an object.")

    return parse_st_preset_dict(
        raw,
        filename=filename,
        preset_id=preset_id,
        name_override=name_override,
        mode_scope=mode_scope,
    )


def parse_st_preset_dict(
    raw: dict[str, Any],
    *,
    filename: str = "preset.json",
    preset_id: str | None = None,
    name_override: str | None = None,
    mode_scope: list[ModeName] | None = None,
) -> PresetBundle:
    """Parse a decoded dict into a validated `PresetBundle`.

    Handles both native Companion Core `PresetBundle` JSON (`entries[]`) and
    SillyTavern Completion Preset JSON (`prompts[]` + optional `prompt_order[]`).
    """
    if not isinstance(raw, dict):
        raise PresetImportError("Preset JSON root must be an object.")

    # Fast-path: native Companion Core PresetBundle JSON
    if isinstance(raw.get("entries"), list) and "prompts" not in raw:
        if len(raw["entries"]) > MAX_PRESET_ENTRIES:
            raise PresetImportError(f"Preset exceeds max entry cap ({MAX_PRESET_ENTRIES}).")
        data = dict(raw)
        if name_override:
            data["name"] = name_override.strip()
        base_name = str(data.get("name") or filename.rsplit(".", 1)[0] or "custom_preset").strip()
        raw_id = preset_id or str(data.get("preset_id") or "") or _derive_preset_id(base_name)
        try:
            valid_id = validate_identifier(raw_id, label="preset_id")
        except SandboxViolationError as exc:
            raise PresetImportError(str(exc)) from exc
        data["preset_id"] = valid_id
        data["name"] = base_name
        if data.get("source") not in ("builtin", "st_import", "custom"):
            data["source"] = "custom"
        for entry in data["entries"]:
            if isinstance(entry, dict):
                content = str(entry.get("content") or "")
                if len(content) > MAX_ENTRY_CONTENT_CHARS:
                    raise PresetImportError("Preset entry content exceeds max length.")
                if _SCRIPT_TAG_RE.search(content):
                    raise PresetImportError("Unsafe <script> tag rejected in preset entry.")
        return PresetBundle.model_validate(data)

    raw_prompts = raw.get("prompts")
    if not isinstance(raw_prompts, list):
        raise PresetImportError(
            "Unrecognized preset format: expected 'prompts' (ST Completion Preset) or 'entries'."
        )
    if len(raw_prompts) > MAX_PRESET_ENTRIES:
        raise PresetImportError(
            f"Preset contains {len(raw_prompts)} prompts, exceeding limit {MAX_PRESET_ENTRIES}."
        )

    inferred_name = (
        name_override
        or str(raw.get("name") or "").strip()
        or str(raw.get("preset_name") or "").strip()
        or filename.rsplit(".", 1)[0].strip()
        or "Imported ST Preset"
    )
    raw_id = preset_id or _derive_preset_id(inferred_name)
    try:
        valid_id = validate_identifier(raw_id, label="preset_id")
    except SandboxViolationError as exc:
        raise PresetImportError(str(exc)) from exc

    # Index prompts by identifier
    prompts_by_id: dict[str, dict[str, Any]] = {}
    fallback_order: list[str] = []
    for idx, item in enumerate(raw_prompts):
        if not isinstance(item, dict):
            continue
        ident = str(item.get("identifier") or item.get("id") or f"entry_{idx}").strip()
        if not ident:
            ident = f"entry_{idx}"
        prompts_by_id[ident] = item
        fallback_order.append(ident)

    order_spec = _extract_order_list(raw.get("prompt_order"))
    ordered_pairs: list[tuple[str, bool | None]] = []
    seen_ids: set[str] = set()
    for o in order_spec:
        ident = str(o.get("identifier") or "").strip()
        if not ident or ident not in prompts_by_id or ident in seen_ids:
            continue
        enabled_override = o.get("enabled") if isinstance(o.get("enabled"), bool) else None
        ordered_pairs.append((ident, enabled_override))
        seen_ids.add(ident)

    # Append any prompts not referenced in prompt_order (preserving their own enabled flag)
    for ident in fallback_order:
        if ident not in seen_ids:
            ordered_pairs.append((ident, None))
            seen_ids.add(ident)

    scopes: list[ModeName] = list(mode_scope) if mode_scope else ["chat", "rp", "writing"]
    entries: list[PresetEntry] = []
    has_assistant_prefill = False

    for seq_idx, (ident, enabled_override) in enumerate(ordered_pairs):
        item = prompts_by_id[ident]
        name = str(item.get("name") or ident).strip() or ident
        content = str(item.get("content") or "")
        if len(content) > MAX_ENTRY_CONTENT_CHARS:
            raise PresetImportError(
                f"Preset entry '{ident}' content exceeds {MAX_ENTRY_CONTENT_CHARS} chars."
            )
        if _SCRIPT_TAG_RE.search(content):
            raise PresetImportError(f"Unsafe <script> tag rejected in preset entry '{ident}'.")

        is_marker = bool(item.get("marker", False)) or (
            ident in _ST_MARKER_IDS and not content.strip()
        )
        role = _coerce_role(item.get("role"))
        raw_enabled = item.get("enabled")
        if enabled_override is not None:
            enabled = enabled_override
        elif isinstance(raw_enabled, bool):
            enabled = raw_enabled
        else:
            enabled = True

        inj_pos = item.get("injection_position")
        inj_depth = _coerce_int(item.get("injection_depth"), lo=0, hi=50)
        inj_order = _coerce_int(item.get("injection_order"), lo=0, hi=10000)

        placement: PlacementKind
        depth = 0
        order = seq_idx * 10
        if inj_pos == 1 or str(inj_pos).lower() in ("1", "in_chat", "depth", "depth_message"):
            placement = "depth_message"
            depth = inj_depth if inj_depth is not None else 0
            order = inj_order if inj_order is not None else seq_idx * 10
        elif str(item.get("placement") or "").lower() == "dynamic_inject":
            placement = "dynamic_inject"
        elif role == "assistant" and not is_marker and content.strip():
            # Trailing/standalone assistant prefill in ST presets belongs at depth=0
            placement = "depth_message"
            depth = inj_depth if inj_depth is not None else 0
            order = inj_order if inj_order is not None else 900 + seq_idx
            has_assistant_prefill = True
        else:
            placement = "static_prefix"

        if placement == "depth_message" and role == "assistant" and depth == 0 and enabled:
            has_assistant_prefill = True

        entries.append(
            PresetEntry(
                entry_id=ident,
                name=name,
                role=role,
                placement=placement,
                depth=depth,
                order=order,
                enabled=enabled,
                mode_scope=list(scopes),
                content=content,
                category=_infer_category(ident, name, item),
                is_marker=is_marker,
            )
        )

    sampling = PresetSamplingParams(
        temperature=_coerce_float(raw.get("temperature"), lo=0.0, hi=2.0),
        top_p=_coerce_float(raw.get("top_p"), lo=0.0, hi=1.0),
        top_k=_coerce_int(raw.get("top_k"), lo=0, hi=500),
        max_tokens=_coerce_int(
            raw.get("openai_max_tokens") or raw.get("max_tokens"), lo=64, hi=65536
        ),
        frequency_penalty=_coerce_float(raw.get("frequency_penalty"), lo=-2.0, hi=2.0),
        presence_penalty=_coerce_float(raw.get("presence_penalty"), lo=-2.0, hi=2.0),
        repetition_penalty=_coerce_float(raw.get("repetition_penalty"), lo=0.0, hi=3.0),
    )

    return PresetBundle(
        preset_id=valid_id,
        name=inferred_name,
        description=str(raw.get("description") or f"Imported from {filename}").strip(),
        source="st_import",
        default_for_mode=None,
        take_over_framework=True,
        merge_assistant_prefill=True,
        strip_cot_tags=True,
        sampling=sampling,
        entries=entries,
        metadata={
            "source_filename": filename,
            "has_assistant_prefill": has_assistant_prefill,
            "imported_entries_total": len(entries),
        },
    )
