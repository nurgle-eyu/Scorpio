"""MVU (Modular Variable Update) schema validation, patching, and directive extraction.

All MVU state mutations are strictly scoped to `workspace:<id>` (never `character`)
and MUST be committed exclusively through `LocalStateManager.propose_and_commit()`.
"""

from __future__ import annotations

import json
import re
from typing import Any

from companion_core.core.types import VarPatch
from companion_core.safety.sandbox import SandboxViolationError, validate_identifier

_VAR_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,63}$")
_MVU_TAG_RE = re.compile(r"<mvu_update\b[^>]*>([\s\S]*?)</mvu_update>", re.IGNORECASE)
_MAX_VARS_PER_SCOPE = 128
_MAX_STRING_LENGTH = 2000
_MAX_ARRAY_ITEMS = 64


class MVUValidationError(ValueError):
    """Raised when an MVU scope, schema, or variable patch fails validation."""


def validate_workspace_scope(scope: str) -> str:
    """Enforce G2 isolation: MVU variables may ONLY live in `workspace:<valid_id>`."""
    if not isinstance(scope, str) or not scope.startswith("workspace:"):
        raise MVUValidationError(
            f"MVU variables require an isolated 'workspace:<id>' scope (got {scope!r})."
        )
    ws_id = scope.split(":", 1)[1]
    try:
        valid_ws = validate_identifier(ws_id, label="workspace_id")
    except SandboxViolationError as exc:
        raise MVUValidationError(str(exc)) from exc
    return f"workspace:{valid_ws}"


def validate_var_name(name: str) -> str:
    """Validate an MVU variable identifier (blocks dunders & invalid characters)."""
    if not isinstance(name, str) or not _VAR_NAME_RE.match(name):
        raise MVUValidationError(
            f"Invalid MVU variable name {name!r}: must match ^[a-zA-Z][a-zA-Z0-9_]{{0,63}}$."
        )
    return name


def normalize_var_schema(raw_schema: dict[str, Any]) -> dict[str, Any]:
    """Normalize either a JSON Schema object (`{type:'object', properties:{...}}`) or a flat map."""
    if not isinstance(raw_schema, dict):
        raise MVUValidationError("MVU var schema must be a JSON object.")

    if raw_schema.get("type") == "object" and isinstance(raw_schema.get("properties"), dict):
        props_in = raw_schema["properties"]
        additional = bool(raw_schema.get("additionalProperties", True))
    else:
        props_in = raw_schema
        additional = True

    if len(props_in) > _MAX_VARS_PER_SCOPE:
        raise MVUValidationError(
            f"MVU schema defines {len(props_in)} variables, exceeding cap {_MAX_VARS_PER_SCOPE}."
        )

    normalized_props: dict[str, dict[str, Any]] = {}
    for key, spec in props_in.items():
        if key in ("type", "properties", "additionalProperties", "required", "$schema", "title"):
            continue
        valid_key = validate_var_name(str(key))
        if not isinstance(spec, dict):
            raise MVUValidationError(f"Schema entry for '{valid_key}' must be an object.")
        field_type = str(spec.get("type") or "string")
        if field_type not in ("integer", "number", "string", "boolean", "array", "object"):
            raise MVUValidationError(
                f"Unsupported MVU field type {field_type!r} for '{valid_key}'."
            )
        cleaned: dict[str, Any] = {"type": field_type}
        for opt in (
            "minimum",
            "maximum",
            "minLength",
            "maxLength",
            "enum",
            "maxItems",
            "default",
            "label",
            "description",
        ):
            if opt in spec and spec[opt] is not None:
                cleaned[opt] = spec[opt]
        normalized_props[valid_key] = cleaned

    return {
        "type": "object",
        "properties": normalized_props,
        "additionalProperties": additional,
    }


def extract_initial_vars_from_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Build default initial values for every variable in a normalized schema that has `default`."""
    norm = normalize_var_schema(schema)
    initial: dict[str, Any] = {}
    for name, spec in norm["properties"].items():
        if "default" in spec:
            initial[name] = validate_var_value(name, spec["default"], spec)
    return initial


def resolve_effective_workspace_vars(
    workspace_vars: dict[str, dict[str, Any]],
    var_schemas: dict[str, dict[str, Any]],
    scope: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return `(effective_vars, effective_schema)` for a workspace scope without mutating state."""
    raw_schema = var_schemas.get(scope) or var_schemas.get("default")
    norm_schema = (
        normalize_var_schema(raw_schema)
        if raw_schema
        else {"type": "object", "properties": {}, "additionalProperties": True}
    )
    effective = extract_initial_vars_from_schema(norm_schema) if raw_schema else {}
    stored = workspace_vars.get(scope)
    if isinstance(stored, dict):
        effective.update(stored)
    return effective, norm_schema


def validate_var_value(
    name: str,
    value: Any,
    field_schema: dict[str, Any] | None,
    *,
    clamp_bounds: bool = False,
) -> Any:
    """Validate (and optionally clamp) a variable value against its JSON Schema field definition."""
    if field_schema is None:
        # Unschematized variable: still enforce basic JSON-serializable primitive/size safety
        if isinstance(value, str) and len(value) > _MAX_STRING_LENGTH:
            raise MVUValidationError(
                f"Variable '{name}' string exceeds {_MAX_STRING_LENGTH} characters."
            )
        if isinstance(value, list) and len(value) > _MAX_ARRAY_ITEMS:
            raise MVUValidationError(
                f"Variable '{name}' array exceeds {_MAX_ARRAY_ITEMS} items."
            )
        return value

    expected = field_schema.get("type", "string")
    if expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise MVUValidationError(
                f"Variable '{name}' expects integer, got {type(value).__name__}."
            )
        lo = field_schema.get("minimum")
        hi = field_schema.get("maximum")
        if lo is not None and value < lo:
            if clamp_bounds:
                value = int(lo)
            else:
                raise MVUValidationError(f"Variable '{name}' value {value} below minimum {lo}.")
        if hi is not None and value > hi:
            if clamp_bounds:
                value = int(hi)
            else:
                raise MVUValidationError(f"Variable '{name}' value {value} exceeds maximum {hi}.")
    elif expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise MVUValidationError(
                f"Variable '{name}' expects number, got {type(value).__name__}."
            )
        value = float(value)
        lo = field_schema.get("minimum")
        hi = field_schema.get("maximum")
        if lo is not None and value < lo:
            if clamp_bounds:
                value = float(lo)
            else:
                raise MVUValidationError(f"Variable '{name}' value {value} below minimum {lo}.")
        if hi is not None and value > hi:
            if clamp_bounds:
                value = float(hi)
            else:
                raise MVUValidationError(f"Variable '{name}' value {value} exceeds maximum {hi}.")
    elif expected == "boolean":
        if not isinstance(value, bool):
            raise MVUValidationError(
                f"Variable '{name}' expects boolean, got {type(value).__name__}."
            )
    elif expected == "string":
        if not isinstance(value, str):
            raise MVUValidationError(
                f"Variable '{name}' expects string, got {type(value).__name__}."
            )
        min_len = field_schema.get("minLength")
        max_len = min(int(field_schema.get("maxLength", _MAX_STRING_LENGTH)), _MAX_STRING_LENGTH)
        if min_len is not None and len(value) < int(min_len):
            raise MVUValidationError(
                f"Variable '{name}' length {len(value)} shorter than minLength {min_len}."
            )
        if len(value) > max_len:
            raise MVUValidationError(
                f"Variable '{name}' length {len(value)} exceeds maxLength {max_len}."
            )
    elif expected == "array":
        if not isinstance(value, list):
            raise MVUValidationError(
                f"Variable '{name}' expects array, got {type(value).__name__}."
            )
        max_items = min(int(field_schema.get("maxItems", _MAX_ARRAY_ITEMS)), _MAX_ARRAY_ITEMS)
        if len(value) > max_items:
            raise MVUValidationError(
                f"Variable '{name}' array length {len(value)} exceeds maxItems {max_items}."
            )
    elif expected == "object" and not isinstance(value, dict):
        raise MVUValidationError(f"Variable '{name}' expects object, got {type(value).__name__}.")

    enum_vals = field_schema.get("enum")
    if isinstance(enum_vals, list) and enum_vals and value not in enum_vals:
        raise MVUValidationError(
            f"Variable '{name}' value {value!r} not in allowed enum {enum_vals!r}."
        )
    return value


def apply_var_patches(
    workspace_vars: dict[str, dict[str, Any]],
    var_schemas: dict[str, dict[str, Any]],
    patches: list[VarPatch],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Apply MVU variable patches atomically to a deep copy of `workspace_vars`."""
    next_vars: dict[str, dict[str, Any]] = {
        scope: dict(values) for scope, values in workspace_vars.items()
    }
    notes: list[str] = []

    for patch in patches:
        valid_scope = validate_workspace_scope(patch.scope)
        valid_name = validate_var_name(patch.path)
        scope_map = next_vars.setdefault(valid_scope, {})

        raw_schema = var_schemas.get(valid_scope) or var_schemas.get("default")
        norm_schema = normalize_var_schema(raw_schema) if raw_schema else None
        props = norm_schema["properties"] if norm_schema else {}
        field_schema = props.get(valid_name)

        if (
            norm_schema is not None
            and field_schema is None
            and not norm_schema.get("additionalProperties", True)
            and patch.op != "delete"
        ):
            raise MVUValidationError(
                f"Unknown MVU variable '{valid_name}' disallowed by schema for {valid_scope}."
            )

        if patch.op == "delete":
            scope_map.pop(valid_name, None)
            notes.append(f"{valid_scope}.{valid_name} deleted")
            continue

        if valid_name not in scope_map and len(scope_map) >= _MAX_VARS_PER_SCOPE:
            raise MVUValidationError(
                f"Scope '{valid_scope}' reached variable count cap ({_MAX_VARS_PER_SCOPE})."
            )

        current_val = scope_map.get(
            valid_name,
            field_schema.get("default") if field_schema else None,
        )

        if patch.op == "set":
            candidate = patch.value
        elif patch.op in ("inc", "dec"):
            if isinstance(patch.value, bool) or not isinstance(patch.value, (int, float)):
                raise MVUValidationError(
                    f"Op '{patch.op}' on '{valid_name}' requires numeric delta."
                )
            base = current_val if isinstance(current_val, (int, float)) and not isinstance(
                current_val, bool
            ) else 0
            delta = patch.value if patch.op == "inc" else -patch.value
            candidate = base + delta
            if field_schema and field_schema.get("type") == "integer":
                candidate = int(round(candidate))
        elif patch.op == "append":
            base_list = list(current_val) if isinstance(current_val, list) else []
            if patch.value not in base_list:
                base_list.append(patch.value)
            candidate = base_list
        elif patch.op == "remove":
            base_list = list(current_val) if isinstance(current_val, list) else []
            candidate = [item for item in base_list if item != patch.value]
        else:  # pragma: no cover - guarded by Literal
            raise MVUValidationError(f"Unsupported MVU op: {patch.op!r}")

        validated = validate_var_value(
            valid_name,
            candidate,
            field_schema,
            clamp_bounds=patch.clamp_bounds,
        )
        scope_map[valid_name] = validated
        notes.append(f"{valid_scope}.{valid_name}={validated!r}")

    return next_vars, notes


def extract_mvu_patches_from_reply(text: str, scope: str) -> list[VarPatch]:
    """Extract `<mvu_update>{...}</mvu_update>` patches emitted by LLM in RP mode."""
    if not text or not scope.startswith("workspace:"):
        return []
    patches: list[VarPatch] = []
    for match in _MVU_TAG_RE.finditer(text):
        raw_json = match.group(1).strip()
        if not raw_json:
            continue
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            for key, spec in parsed.items():
                if not isinstance(key, str) or not _VAR_NAME_RE.match(key):
                    continue
                if isinstance(spec, dict) and "op" in spec:
                    op = str(spec.get("op", "set"))
                    if op not in ("set", "inc", "dec", "append", "remove", "delete"):
                        continue
                    patches.append(
                        VarPatch(
                            scope=scope,
                            path=key,
                            op=op,  # type: ignore[arg-type]
                            value=spec.get("value"),
                            clamp_bounds=bool(spec.get("clamp_bounds", op in ("inc", "dec"))),
                        )
                    )
                else:
                    patches.append(
                        VarPatch(
                            scope=scope,
                            path=key,
                            op="set",
                            value=spec,
                            clamp_bounds=True,
                        )
                    )
        elif isinstance(parsed, list):
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                path = str(item.get("path") or item.get("var") or "").strip()
                op = str(item.get("op") or "set")
                if not _VAR_NAME_RE.match(path):
                    continue
                if op not in ("set", "inc", "dec", "append", "remove", "delete"):
                    continue
                patches.append(
                    VarPatch(
                        scope=scope,
                        path=path,
                        op=op,  # type: ignore[arg-type]
                        value=item.get("value"),
                        clamp_bounds=bool(item.get("clamp_bounds", op in ("inc", "dec"))),
                    )
                )
    return patches
