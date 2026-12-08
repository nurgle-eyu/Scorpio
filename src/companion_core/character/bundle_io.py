"""Portable Soul Bundle export (with --strip-memory sanitization)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from companion_core.core.types import CompanionState
from companion_core.memory.bundle import (
    _DEFAULT_MEMORY_MD,
    _DEFAULT_USER_MD,
    SoulBundleManager,
)

_ALWAYS_EXCLUDED_SUFFIXES = (".sqlite", ".sqlite-wal", ".sqlite-shm", ".tmp")
_ALWAYS_EXCLUDED_NAMES = {"index.sqlite", "index.sqlite-wal", "index.sqlite-shm", "traces.jsonl"}


def export_companion_bundle(
    bundle: SoulBundleManager,
    companion_id: str,
    *,
    strip_personal_memory: bool = True,
) -> bytes:
    """Export a companion's Portable Soul Bundle as a ZIP byte payload.

    When `strip_personal_memory=True`, personal `USER.md`, `memory/` (MEMORY.md, journals,
    archives, observations, traces), `workspace/`, `state.json`, and `index.sqlite` are
    completely stripped or replaced with clean blank templates.
    """
    root = bundle.companion_root(companion_id)
    if not root.exists() or not (root / "SOUL.md").exists():
        raise FileNotFoundError(f"Companion '{companion_id}' not found at {root}")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if strip_personal_memory:
            # Export only clean persona template assets
            for rel_name in ("SOUL.md", "character.json", "avatar.png", "lorebook.json"):
                candidate = root / rel_name
                if candidate.is_file():
                    zf.write(candidate, arcname=f"{companion_id}/{rel_name}")

            assets_dir = root / "assets"
            if assets_dir.is_dir():
                for asset_name in ("avatar.png", "avatar.jpg", "avatar.webp", "avatar.json"):
                    asset_file = assets_dir / asset_name
                    if asset_file.is_file() and not asset_file.is_symlink():
                        zf.write(asset_file, arcname=f"{companion_id}/assets/{asset_name}")

            skills_dir = root / "skills"
            if skills_dir.is_dir():
                for skill_file in sorted(skills_dir.rglob("*")):
                    if skill_file.is_file() and not skill_file.is_symlink():
                        rel = skill_file.relative_to(root).as_posix()
                        zf.write(skill_file, arcname=f"{companion_id}/{rel}")

            # Clean sanitized templates (zero personal data / zero traces)
            zf.writestr(f"{companion_id}/USER.md", _DEFAULT_USER_MD)
            zf.writestr(f"{companion_id}/memory/MEMORY.md", _DEFAULT_MEMORY_MD)
            zf.writestr(
                f"{companion_id}/state.json",
                CompanionState().model_dump_json(indent=2) + "\n",
            )
        else:
            for item in sorted(root.rglob("*")):
                if not item.is_file() or item.is_symlink():
                    continue
                if item.name in _ALWAYS_EXCLUDED_NAMES or item.name.endswith(
                    _ALWAYS_EXCLUDED_SUFFIXES
                ):
                    continue
                rel = item.relative_to(root).as_posix()
                if rel.startswith("traces/") or "/traces/" in rel:
                    continue
                zf.write(item, arcname=f"{companion_id}/{rel}")

    return buf.getvalue()


def export_companion_to_file(
    bundle: SoulBundleManager,
    companion_id: str,
    output_path: Path,
    *,
    strip_personal_memory: bool = True,
) -> Path:
    """Write an exported Portable Soul Bundle ZIP archive to `output_path`."""
    payload = export_companion_bundle(
        bundle, companion_id, strip_personal_memory=strip_personal_memory
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(payload)
    return output_path
