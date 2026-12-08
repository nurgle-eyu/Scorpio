"""Companion Core CLI entry point (init, rebuild-index, dream, eval)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Literal

import typer

from companion_core.character.bundle_io import export_companion_to_file
from companion_core.character.card_importer import CardImportError, import_character_card
from companion_core.character.lorebook import (
    LorebookEngine,
    LorebookValidationError,
    parse_lorebook_entries,
)
from companion_core.config import AppConfig, load_config
from companion_core.eval.ab_matrix import run_ab_matrix
from companion_core.eval.blind_export import export_blind_eval_pack
from companion_core.eval.budget import RealEvalBudget
from companion_core.eval.diagnostic_runner import run_diagnostic_suite
from companion_core.eval.reporting import (
    EvalRunArtifact,
    generate_run_id,
    load_eval_run,
    render_eval_report_markdown,
    save_eval_run,
)
from companion_core.eval.user_simulator import run_longrun_suite
from companion_core.llm.router import (
    HeterogeneousModelRouter,
    check_real_model_credentials,
)
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine
from companion_core.server.app import create_app
from companion_core.server.auth import validate_bind_host

app = typer.Typer(
    name="companion",
    help="Companion Core — local-first cognitive & memory core CLI.",
    no_args_is_help=True,
)
eval_app = typer.Typer(
    name="eval",
    help="Run diagnostic, controlled A/B selection, and long-run evaluation suites.",
    no_args_is_help=True,
)
app.add_typer(eval_app, name="eval")


@app.command("init")
def init_companion(
    name: str = typer.Argument(..., help="Companion identifier (e.g. luna)."),
    display_name: str | None = typer.Option(
        None, "--display-name", help="Human-readable display name for SOUL.md."
    ),
    from_card: Path | None = typer.Option(
        None, "--from-card", help="Optional CCv2/CCv3 (.png/.json/.charx) card to import."
    ),
    from_template: str | None = typer.Option(
        None,
        "--from-template",
        help="Optional example template name (e.g. daily_companion or novel_partner).",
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
    """Initialize a new Portable Soul Bundle directory, from template, or from a CCv2/CCv3 card."""
    cfg = load_config(config_path)
    if data_dir is not None:
        cfg.data_dir = data_dir

    bundle = SoulBundleManager(
        cfg.data_dir,
        cfg.global_dir,
        memory_md_max_lines=cfg.memory.memory_md_max_lines,
        global_memory_shared=cfg.features.global_memory_shared,
    )
    if from_card is not None:
        if not from_card.exists():
            typer.echo(f"Card file not found: {from_card}", err=True)
            raise typer.Exit(code=1)
        try:
            res = import_character_card(
                bundle,
                from_card.read_bytes(),
                from_card.name,
                companion_id=name,
                limits=cfg.character.import_limits,
                overwrite=overwrite,
            )
        except CardImportError as exc:
            typer.echo(f"Card import failed: {exc}", err=True)
            raise typer.Exit(code=1) from None
        engine = LocalMemoryEngine(cfg, bundle_manager=bundle)
        engine.get_store(res.companion_id)
        typer.echo(
            f"Initialized companion '{res.companion_id}' from {from_card.name} "
            f"(spec={res.spec}, lore={res.lore_entries_count})"
        )
        return

    if from_template is not None:
        candidates = [
            cfg.data_dir / "examples" / from_template,
            Path(__file__).resolve().parents[2] / "companions" / "examples" / from_template,
            Path.cwd() / "companions" / "examples" / from_template,
        ]
        tpl_dir = next((c for c in candidates if (c / "SOUL.md").is_file()), None)
        if tpl_dir is None:
            typer.echo(f"Example template not found: {from_template}", err=True)
            raise typer.Exit(code=1)
        try:
            root = bundle.init_from_template(name, tpl_dir, overwrite=overwrite)
        except (FileExistsError, FileNotFoundError, ValueError) as exc:
            typer.echo(f"Template init failed: {exc}", err=True)
            raise typer.Exit(code=1) from None
        engine = LocalMemoryEngine(cfg, bundle_manager=bundle)
        engine.get_store(name)
        typer.echo(f"Initialized companion '{name}' from template '{from_template}' at {root}")
        return

    root = bundle.init_companion(name, display_name=display_name, overwrite=overwrite)
    engine = LocalMemoryEngine(cfg, bundle_manager=bundle)
    engine.get_store(name)
    typer.echo(f"Initialized companion '{name}' at {root}")


@app.command("import")
def import_card_cli(
    card_path: Path = typer.Argument(..., help="Path to CCv2/CCv3 .png, .json, or .charx card."),
    companion_id: str | None = typer.Option(
        None, "--id", help="Target companion identifier (derived from card name if omitted)."
    ),
    lorebook: Path | None = typer.Option(
        None, "--lorebook", help="Optional standalone Lorebook JSON file to attach."
    ),
    config_path: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml."
    ),
    data_dir: Path | None = typer.Option(
        None, "--data-dir", help="Override companions data directory."
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Overwrite an existing companion directory atomically."
    ),
) -> None:
    """Import a CCv2/CCv3 character card (.png / .json / .charx) with strict security checks."""
    if not card_path.exists():
        typer.echo(f"File not found: {card_path}", err=True)
        raise typer.Exit(code=1)
    cfg = load_config(config_path)
    if data_dir is not None:
        cfg.data_dir = data_dir

    bundle = SoulBundleManager(
        cfg.data_dir,
        cfg.global_dir,
        memory_md_max_lines=cfg.memory.memory_md_max_lines,
        global_memory_shared=cfg.features.global_memory_shared,
    )
    try:
        res = import_character_card(
            bundle,
            card_path.read_bytes(),
            card_path.name,
            companion_id=companion_id,
            limits=cfg.character.import_limits,
            overwrite=overwrite,
        )
    except CardImportError as exc:
        typer.echo(f"Import rejected: {exc}", err=True)
        raise typer.Exit(code=1) from None

    if lorebook is not None:
        import json

        if not lorebook.exists():
            typer.echo(f"Lorebook file not found: {lorebook}", err=True)
            raise typer.Exit(code=1)
        try:
            raw_lb = json.loads(lorebook.read_text(encoding="utf-8"))
            entries = parse_lorebook_entries(
                raw_lb, max_entries=cfg.character.import_limits.max_lore_entries
            )
            LorebookEngine(
                bundle, max_entries=cfg.character.import_limits.max_lore_entries
            ).save_entries(res.companion_id, entries)
            res.lore_entries_count = len(entries)
        except (ValueError, LorebookValidationError) as exc:
            typer.echo(f"Lorebook import rejected: {exc}", err=True)
            raise typer.Exit(code=1) from None

    engine = LocalMemoryEngine(cfg, bundle_manager=bundle)
    engine.get_store(res.companion_id)
    typer.echo(
        f"Imported companion '{res.companion_id}' (name={res.name}, spec={res.spec}, "
        f"lore={res.lore_entries_count}, avatar={res.has_avatar})"
    )


@app.command("export")
def export_companion_cli(
    name: str = typer.Argument(..., help="Companion identifier to export."),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Destination .zip archive path."
    ),
    strip_memory: bool = typer.Option(
        False,
        "--strip-memory",
        help="Strip USER.md, memory journals/archives, workspace, state, and debug traces.",
    ),
    config_path: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml."
    ),
    data_dir: Path | None = typer.Option(
        None, "--data-dir", help="Override companions data directory."
    ),
) -> None:
    """Export a companion's Portable Soul Bundle as a ZIP archive."""
    cfg = load_config(config_path)
    if data_dir is not None:
        cfg.data_dir = data_dir
    bundle = SoulBundleManager(
        cfg.data_dir,
        cfg.global_dir,
        memory_md_max_lines=cfg.memory.memory_md_max_lines,
        global_memory_shared=cfg.features.global_memory_shared,
    )
    suffix = "template" if strip_memory else "bundle"
    dest = output or Path(f"{name}_{suffix}.zip")
    try:
        saved = export_companion_to_file(
            bundle, name, dest, strip_personal_memory=strip_memory
        )
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Export failed: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"Exported companion '{name}' (strip_memory={strip_memory}) -> {saved}")


@app.command("serve")
def serve_cli(
    host: str | None = typer.Option(
        None, "--host", help="Bind address (defaults to loopback 127.0.0.1)."
    ),
    port: int | None = typer.Option(None, "--port", help="Listening TCP port."),
    allow_non_loopback: bool = typer.Option(
        False,
        "--allow-non-loopback",
        help="Explicitly allow binding to non-loopback network interfaces.",
    ),
    config_path: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml."
    ),
    data_dir: Path | None = typer.Option(
        None, "--data-dir", help="Override companions data directory."
    ),
) -> None:
    """Start the FastAPI server (OpenAI-compatible + WebSocket + Management/Debug REST API)."""
    import uvicorn

    cfg = load_config(config_path)
    if data_dir is not None:
        cfg.data_dir = data_dir
    if host is not None:
        cfg.server.host = host
    if port is not None:
        cfg.server.port = port
    if allow_non_loopback:
        cfg.server.allow_non_loopback = True

    try:
        bind_host = validate_bind_host(
            cfg.server.host, allow_non_loopback=cfg.server.allow_non_loopback
        )
    except ValueError as exc:
        typer.echo(f"Server startup blocked: {exc}", err=True)
        raise typer.Exit(code=1) from None

    fastapi_app = create_app(cfg, config_path=config_path or Path("config.yaml"))
    if fastapi_app.state.web_dir is not None:
        typer.echo(f"Web Debug Console available at: http://{bind_host}:{cfg.server.port}/")
    if fastapi_app.state.auth_registry.ephemeral_owner_token is not None:
        typer.echo(
            "No COMPANION_SERVER_TOKEN configured; generated an ephemeral owner token for this "
            "session. Set COMPANION_SERVER_TOKEN in .env for persistent auth."
        )
    uvicorn.run(fastapi_app, host=bind_host, port=cfg.server.port)


@app.command("desktop")
def desktop_cli(
    config_path: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml."
    ),
    data_dir: Path | None = typer.Option(
        None, "--data-dir", help="Override companions data directory."
    ),
    width: int = typer.Option(1240, "--width", help="Initial desktop window width."),
    height: int = typer.Option(820, "--height", help="Initial desktop window height."),
    devtools: bool = typer.Option(
        False, "--devtools", help="Enable WebView developer tools for debugging."
    ),
) -> None:
    """Launch the native Windows/macOS/Linux desktop window (pywebview + Edge WebView2)."""
    from companion_core.desktop.launcher import launch_desktop_app

    try:
        launch_desktop_app(
            config_path=config_path,
            data_dir=data_dir,
            width=width,
            height=height,
            debug_devtools=devtools,
        )
    except RuntimeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from None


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


@app.command("dream")
def dream_companion(
    name: str = typer.Argument(..., help="Companion identifier to run Auto Dream on."),
    config_path: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml."
    ),
    data_dir: Path | None = typer.Option(
        None, "--data-dir", help="Override companions data directory."
    ),
) -> None:
    """Manually trigger 4-step offline Auto Dream consolidation."""
    cfg = load_config(config_path)
    if data_dir is not None:
        cfg.data_dir = data_dir

    router = HeterogeneousModelRouter(cfg.models, max_cost_usd=cfg.eval.max_cost_usd)
    engine = LocalMemoryEngine(cfg, model_router=router)
    report = asyncio.run(engine.run_auto_dream(name, trigger="manual_cli"))
    typer.echo(
        f"Auto Dream '{name}' [{report.status}]: "
        f"conflicts={report.conflicts_resolved}, "
        f"merged={report.merged_count}, "
        f"dates={report.normalized_dates_count}, "
        f"decayed={report.decayed_count}, "
        f"memory_md_lines={report.memory_md_lines}"
    )


@eval_app.command("check-credentials")
def eval_check_credentials(
    config_path: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml."
    ),
) -> None:
    """Check whether real LLM credentials are configured without exposing secret values."""
    cfg = load_config(config_path)
    report = check_real_model_credentials(cfg)
    typer.echo(report.model_dump_json(indent=2))
    if not report.ready_for_real_eval:
        raise typer.Exit(code=2)


@eval_app.command("run")
def eval_run(
    suite: str = typer.Option(
        "diag", "--suite", "-s", help="Evaluation suite: diag | ab | longrun."
    ),
    config_path: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml."
    ),
    mode: str = typer.Option(
        "mock", "--mode", "-m", help="Execution mode: mock (offline) | real (live LLM APIs)."
    ),
    turns: int = typer.Option(
        50, "--turns", help="Turns per simulated persona for longrun suite (50~100)."
    ),
    max_cost_usd: float | None = typer.Option(
        None, "--max-cost-usd", help="Hard cost cap in USD for real API evaluation."
    ),
    scenarios_dir: Path = typer.Option(
        Path("eval/scenarios"), "--scenarios-dir", help="Directory containing diagnostic YAMLs."
    ),
    output_dir: Path | None = typer.Option(
        None, "--output-dir", help="Directory to store evaluation run artifacts."
    ),
) -> None:
    """Run diagnostic (12 scenarios), controlled A/B matrix, or 4-persona longrun suite."""
    if suite not in ("diag", "ab", "longrun"):
        typer.echo(f"Unsupported suite '{suite}'. Choose from: diag, ab, longrun.", err=True)
        raise typer.Exit(code=1)
    if mode not in ("mock", "real"):
        typer.echo(f"Unsupported mode '{mode}'. Choose from: mock, real.", err=True)
        raise typer.Exit(code=1)

    cfg = load_config(config_path)
    if max_cost_usd is not None:
        cfg.eval.max_cost_usd = max_cost_usd
    runs_root = output_dir or cfg.eval.output_dir

    typed_suite: Literal["diag", "ab", "longrun"] = suite  # type: ignore[assignment]
    typed_mode: Literal["mock", "real"] = mode  # type: ignore[assignment]
    run_id = generate_run_id(typed_suite, typed_mode)

    router_factory = None
    if mode == "real":
        cred = check_real_model_credentials(cfg)
        if not cred.ready_for_real_eval:
            typer.echo(
                f"Real evaluation blocked ({cred.reason}). "
                f"Configure required env vars: {', '.join(cred.missing_env_vars)}",
                err=True,
            )
            raise typer.Exit(code=2)

        run_dir = Path(runs_root) / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        try:
            shared_budget = RealEvalBudget(run_dir)
        except ValueError as exc:
            typer.echo(f"Real evaluation opt-in/budget gate blocked: {exc}", err=True)
            raise typer.Exit(code=2) from None

        def _real_factory(run_cfg: AppConfig) -> HeterogeneousModelRouter:
            return HeterogeneousModelRouter(
                run_cfg.models,
                max_cost_usd=run_cfg.eval.max_cost_usd,
                real_budget=shared_budget,
            )

        router_factory = _real_factory

    artifact = EvalRunArtifact(run_id=run_id, suite=typed_suite, mode=typed_mode)
    if typed_suite == "diag":
        artifact.diagnostic = asyncio.run(
            run_diagnostic_suite(
                cfg,
                scenarios_dir=scenarios_dir,
                router_factory=router_factory,
            )
        )
    elif typed_suite == "ab":
        artifact.ab_matrix = asyncio.run(
            run_ab_matrix(
                cfg,
                scenarios_dir=scenarios_dir,
                mode=typed_mode,
                router_factory=router_factory,
            )
        )
    else:
        artifact.longrun = asyncio.run(
            run_longrun_suite(
                cfg,
                turns_per_persona=turns,
                router_factory=router_factory,
            )
        )

    saved_path = save_eval_run(artifact, runs_root)
    typer.echo(f"Completed eval run '{run_id}' -> {saved_path}")


@eval_app.command("report")
def eval_report(
    run_id: str = typer.Argument(..., help="Run ID returned by `companion eval run`."),
    runs_dir: Path = typer.Option(
        Path("eval/runs"), "--runs-dir", help="Directory containing evaluation run folders."
    ),
    blind_export: bool = typer.Option(
        False, "--blind-export", help="Also export anonymous side-by-side blind evaluation pack."
    ),
    left_variant: str = typer.Option(
        "char_raw_persona", "--left-variant", help="Baseline variant ID for blind export."
    ),
    right_variant: str = typer.Option(
        "mem_r2_hybrid", "--right-variant", help="Candidate variant ID for blind export."
    ),
) -> None:
    """Render Markdown comparison report and optional anonymous blind evaluation pack."""
    artifact = load_eval_run(run_id, runs_dir)
    md = render_eval_report_markdown(artifact)
    run_root = Path(runs_dir) / run_id
    report_path = run_root / "report.md"
    report_path.write_text(md, encoding="utf-8")
    typer.echo(f"Generated report -> {report_path}")

    if blind_export:
        if artifact.ab_matrix is None:
            typer.echo(
                "Blind export requires an 'ab' suite run artifact.",
                err=True,
            )
            raise typer.Exit(code=1)
        pack = export_blind_eval_pack(
            artifact.ab_matrix,
            run_root / "blind",
            run_id=run_id,
            left_variant_id=left_variant,
            right_variant_id=right_variant,
        )
        typer.echo(
            f"Exported blind eval pack ({pack.item_count} items) -> {pack.markdown_path} "
            f"(key: {pack.key_path})"
        )


def main() -> None:
    app()


if __name__ == "__main__":
    main()
