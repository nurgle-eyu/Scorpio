"""Path sandbox validation preventing directory traversal outside companion roots."""

from __future__ import annotations

import re
from pathlib import Path

_VALID_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")


class SandboxViolationError(ValueError):
    """Raised when an identifier or file path attempts to escape its sandbox."""


def validate_identifier(value: str, *, label: str = "identifier") -> str:
    """Validate a companion_id or workspace_id against traversal and invalid characters."""
    cleaned = value.strip()
    if not cleaned or not _VALID_ID_PATTERN.match(cleaned):
        raise SandboxViolationError(
            f"Invalid {label}: {value!r}. Must match ^[a-zA-Z0-9][a-zA-Z0-9_-]{{0,63}}$"
        )
    return cleaned


def resolve_sandboxed_path(root: Path, *parts: str | Path) -> Path:
    """Resolve a path under `root` and raise SandboxViolationError if it escapes `root`."""
    resolved_root = root.resolve()
    candidate = resolved_root
    for part in parts:
        part_path = Path(part)
        if part_path.is_absolute():
            raise SandboxViolationError(
                f"Absolute path component is forbidden inside sandbox: {part!r}"
            )
        candidate = candidate / part_path

    resolved_candidate = candidate.resolve()
    try:
        resolved_candidate.relative_to(resolved_root)
    except ValueError as exc:
        raise SandboxViolationError(
            f"Path escapes sandbox root {resolved_root}: {resolved_candidate}"
        ) from exc

    return resolved_candidate
