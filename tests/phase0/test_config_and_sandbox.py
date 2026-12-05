"""Tests for Config schema, env overrides, path sandbox, Soul Bundle, watcher, and CLI."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from typer.testing import CliRunner

from companion_core.cli import app as cli_app
from companion_core.config import AppConfig, load_config
from companion_core.memory.bundle import SoulBundleManager, SoulBundleWatcher
from companion_core.safety.sandbox import (
    SandboxViolationError,
    resolve_sandboxed_path,
    validate_identifier,
)


def test_load_config_example_and_env_overrides(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo_example = Path(__file__).resolve().parents[2] / "config.example.yaml"
    assert repo_example.exists()

    monkeypatch.setenv("COMPANION_DATA_DIR", str(tmp_path / "custom_companions"))
    monkeypatch.setenv("COMPANION_CHAT_API_KEY", "sk-secret-do-not-leak")
    monkeypatch.setenv("COMPANION_RELATIONSHIP_FRICTION", "true")

    cfg = load_config(repo_example, load_env=False)
    assert cfg.data_dir == tmp_path / "custom_companions"
    assert cfg.features.relationship_friction is True
    assert cfg.models.chat.resolve_api_key() == "sk-secret-do-not-leak"

    # API key must never appear in dumped config dictionary or JSON
    dumped = cfg.model_dump_json()
    assert "sk-secret-do-not-leak" not in dumped


def test_path_sandbox_blocks_traversal_and_invalid_ids(tmp_path: Path) -> None:
    root = tmp_path / "companions"
    root.mkdir()

    assert validate_identifier("luna_01") == "luna_01"
    with pytest.raises(SandboxViolationError):
        validate_identifier("../etc")
    with pytest.raises(SandboxViolationError):
        validate_identifier("luna/evil")
    with pytest.raises(SandboxViolationError):
        resolve_sandboxed_path(root, "..", "outside.txt")
    with pytest.raises(SandboxViolationError):
        resolve_sandboxed_path(root, Path("C:/Windows/System32"))

    safe = resolve_sandboxed_path(root, "luna", "memory", "MEMORY.md")
    assert safe.is_relative_to(root.resolve())


def test_memory_md_hard_line_cap(bundle_manager: SoulBundleManager) -> None:
    oversized = "\n".join(f"- 记忆条目 {i}" for i in range(260))
    bundle_manager.write_memory_md("luna", oversized)
    saved = bundle_manager.read_memory_md("luna")
    assert len(saved.splitlines()) <= 180


async def test_soul_bundle_watcher_debounces_manual_edits(
    bundle_manager: SoulBundleManager,
) -> None:
    changed_batches: list[list[Path]] = []
    done_event = asyncio.Event()

    async def on_change(paths: list[Path]) -> None:
        changed_batches.append(paths)
        done_event.set()

    watcher = SoulBundleWatcher(
        bundle_manager,
        "luna",
        on_change,
        debounce_ms=150,
        poll_interval_ms=40,
    )
    await watcher.start()
    try:
        await asyncio.sleep(0.06)
        bundle_manager.write_user("luna", "# USER\n- 称呼：阿星\n")
        await asyncio.sleep(0.05)
        bundle_manager.write_memory_md("luna", "# MEMORY\n- 喜欢喝冰美式\n")
        await asyncio.wait_for(done_event.wait(), timeout=2.0)
    finally:
        await watcher.stop()

    assert len(changed_batches) >= 1
    changed_names = {p.name for p in changed_batches[0]}
    assert {"USER.md", "MEMORY.md"}.issubset(changed_names)


def test_cli_init_and_rebuild_index(tmp_path: Path) -> None:
    runner = CliRunner()
    data_dir = tmp_path / "companions"

    res_init = runner.invoke(
        cli_app,
        ["init", "sora", "--display-name", "Sora", "--data-dir", str(data_dir)],
    )
    assert res_init.exit_code == 0, res_init.output
    assert (data_dir / "sora" / "SOUL.md").exists()
    assert (data_dir / "sora" / "USER.md").exists()
    assert (data_dir / "sora" / "memory" / "MEMORY.md").exists()
    assert (data_dir / "sora" / "index.sqlite").exists()

    # Delete SQLite index and verify CLI rebuild-index succeeds
    (data_dir / "sora" / "index.sqlite").unlink()
    res_rebuild = runner.invoke(
        cli_app,
        ["rebuild-index", "sora", "--data-dir", str(data_dir)],
    )
    assert res_rebuild.exit_code == 0, res_rebuild.output
    assert (data_dir / "sora" / "index.sqlite").exists()
    assert "Rebuilt index for 'sora'" in res_rebuild.output
    # Ensure AppConfig default construction still valid
    assert AppConfig().memory.memory_md_max_lines == 180
