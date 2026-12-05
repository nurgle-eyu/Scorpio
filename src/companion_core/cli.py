"""Companion Core CLI entry point (Phase 0: init, rebuild-index)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import typer

from companion_core.config import load_config
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine

app = typer.Typer(
    name="companion",
    help="Companion Core — local-first cognitive & memory core CLI.",
    no_args_is_help=True,
)


@app.command("init")
def init_companion(
    name: str = typer.Argument(..., help="Companion identifier (e.g. luna)."),
    display_name: str | None = typer.Option(
        None, "--display-name", help="Human-readable display name for SOUL.md."
    ),
    config_path: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml."
    ),
    data_dir: Path | None = typer.Option(
        None, "--data-dir", help="Override companions data directory."
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Overwrite existing template files."
    ),
) -> None:
    """Initialize a new Portable Soul Bundle directory and empty SQLite index."""
    cfg = load_config(config_path)
    if data_dir is not None:
        cfg.data_dir = data_dir

    bundle = SoulBundleManager(
        cfg.data_dir,
        cfg.global_dir,
        memory_md_max_lines=cfg.memory.memory_md_max_lines,
        global_memory_shared=cfg.features.global_memory_shared,
    )
    root = bundle.init_companion(name, display_name=display_name, overwrite=overwrite)
    engine = LocalMemoryEngine(cfg, bundle_manager=bundle)
    engine.get_store(name)
    typer.echo(f"Initialized companion '{name}' at {root}")


@app.command("rebuild-index")
def rebuild_index(
    name: str = typer.Argument(..., help="Companion identifier to rebuild SQLite index for."),
    config_path: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml."
    ),
    data_dir: Path | None = typer.Option(
        None, "--data-dir", help="Override companions data directory."
    ),
) -> None:
    """Rebuild index.sqlite completely from Markdown truth files and Append-Only archives."""
    cfg = load_config(config_path)
    if data_dir is not None:
        cfg.data_dir = data_dir

    engine = LocalMemoryEngine(cfg)
    report = asyncio.run(engine.rebuild_index(name))
    typer.echo(
        f"Rebuilt index for '{name}': "
        f"raw={report.raw_messages_restored}, "
        f"memories={report.memory_items_restored}, "
        f"edges={report.memory_edges_restored}, "
        f"state_snapshots={report.state_snapshots_restored}, "
        f"md_facts={report.markdown_facts_indexed}"
    )


def main() -> None:
    app()


if __name__ == "__main__":
    main()
