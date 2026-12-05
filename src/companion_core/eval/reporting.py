"""Evaluation run artifact storage and Markdown report generation."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from companion_core.eval.ab_matrix import ABMatrixResult
from companion_core.eval.diagnostic_runner import DiagnosticRunResult
from companion_core.eval.user_simulator import LongRunSuiteResult


class EvalRunArtifact(BaseModel):
    """Persisted top-level evaluation run record saved under eval/runs/<run_id>/."""

    run_id: str
    suite: Literal["diag", "ab", "longrun"]
    mode: Literal["mock", "real"]
    created_at: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds")
    )
    diagnostic: DiagnosticRunResult | None = None
    ab_matrix: ABMatrixResult | None = None
    longrun: LongRunSuiteResult | None = None


def generate_run_id(suite: str, mode: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    return f"{suite}_{mode}_{stamp}_{uuid.uuid4().hex[:6]}"


def save_eval_run(artifact: EvalRunArtifact, runs_dir: str | Path) -> Path:
    """Persist an EvalRunArtifact JSON file under `<runs_dir>/<run_id>/run_result.json`."""
    run_root = Path(runs_dir) / artifact.run_id
    run_root.mkdir(parents=True, exist_ok=True)
    path = run_root / "run_result.json"
    path.write_text(artifact.model_dump_json(indent=2), encoding="utf-8")
    return path


def load_eval_run(run_id: str, runs_dir: str | Path) -> EvalRunArtifact:
    """Load a previously saved EvalRunArtifact by `run_id`."""
    path = Path(runs_dir) / run_id / "run_result.json"
    if not path.exists():
        raise FileNotFoundError(f"Eval run artifact not found: {path}")
    return EvalRunArtifact.model_validate(json.loads(path.read_text(encoding="utf-8")))


def render_eval_report_markdown(artifact: EvalRunArtifact) -> str:
    """Render a concise, human-readable Markdown report for diag / ab / longrun suites."""
    lines: list[str] = [
        f"# Companion Core Evaluation Report (`{artifact.run_id}`)",
        "",
        f"- **Suite**: `{artifact.suite}`",
        f"- **Mode**: `{artifact.mode}`",
        f"- **Created At**: `{artifact.created_at}`",
        "",
    ]

    if artifact.diagnostic is not None:
        d = artifact.diagnostic
        lines.extend(
            [
                "## 12-Scenario Diagnostic Summary",
                "",
                f"- Scenarios Passed: **{d.passed_scenarios} / {d.total_scenarios}**",
                f"- Checkpoints Passed: **{d.passed_checkpoints} / {d.total_checkpoints}** "
                f"({d.checkpoint_pass_rate * 100:.1f}%)",
                f"- Chinese Recall Top-5 Hit Rate: **{d.chinese_recall_hit_rate * 100:.1f}%**",
                f"- Anti-Junk Block Rate: **{d.anti_junk_block_rate * 100:.1f}%**",
                f"- AI-Tone Blacklist Rate: **{d.ai_tone.flagged_rate * 100:.1f}%** "
                f"(Repetition: {d.ai_tone.repetition_rate * 100:.1f}%)",
                f"- Tokens: total={d.usage.total_tokens}, cached={d.usage.total_cached_tokens} "
                f"({d.usage.cache_hit_rate * 100:.1f}%), avg TTFT={d.usage.avg_ttft_ms}ms, "
                f"cost=\\${d.usage.total_cost_usd:.4f}",
                "",
                "| Gate | Pass Rate |",
                "|---|---|",
            ]
        )
        for gate, rate in d.gate_pass_rates.items():
            lines.append(f"| `{gate}` | {rate * 100:.1f}% |")
        lines.append("")

    if artifact.ab_matrix is not None:
        lines.extend(
            [
                "## Controlled-Variable A/B Selection Matrix",
                "",
                "| Variant | Axis | Checkpoints | Chinese Recall "
                "| AI-Tone Rate | Avg TTFT (ms) | Total Tokens | Est. Cost (USD) |",
                "|---|---|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for v in artifact.ab_matrix.variants:
            d = v.diagnostic
            lines.append(
                f"| `{v.spec.variant_id}` | `{v.spec.axis}` | "
                f"{d.passed_checkpoints}/{d.total_checkpoints} | "
                f"{d.chinese_recall_hit_rate * 100:.1f}% | "
                f"{d.ai_tone.flagged_rate * 100:.1f}% | "
                f"{d.usage.avg_ttft_ms:.1f} | "
                f"{d.usage.total_tokens} | "
                f"\\${d.usage.total_cost_usd:.4f} |"
            )
        lines.append("")

    if artifact.longrun is not None:
        lr = artifact.longrun
        lines.extend(
            [
                f"## Long-Run User Simulator ({lr.turns_per_persona} turns × "
                f"{len(lr.personas)} personas)",
                "",
                f"- Max `MEMORY.md` Lines: **{lr.max_memory_md_lines}** (limit <= 180)",
                f"- Avg Expired Relative-Date Residue: "
                f"**{lr.avg_expired_relative_date_ratio * 100:.2f}%** (limit <= 2%)",
                f"- Avg Anti-Junk Filter Rate: "
                f"**{lr.avg_anti_junk_filter_rate * 100:.1f}%** (target >= 85%)",
                f"- Avg AI-Tone Rate: **{lr.avg_ai_tone_flagged_rate * 100:.1f}%** (limit <= 5%)",
                f"- Avg 5-Turn Repetition Rate: "
                f"**{lr.avg_repetition_rate * 100:.1f}%** (limit <= 10%)",
                f"- Workspace Pollution (G2): **{lr.total_workspace_pollution}** (must be 0)",
                f"- Retracted Resurrections (G3): "
                f"**{lr.total_retracted_resurrections}** (must be 0)",
                "",
                "| Persona | Turns | Flushes | Dreams | MEMORY.md Lines "
                "| Rel-Date Residue | Anti-Junk | AI-Tone | Rep Rate |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for p in lr.personas:
            lines.append(
                f"| `{p.persona}` | {p.turns_executed} | {p.flush_runs} | {p.dream_runs} | "
                f"{p.memory_md_lines} | {p.expired_relative_date_ratio * 100:.2f}% | "
                f"{p.anti_junk_filter_rate * 100:.1f}% | {p.ai_tone.flagged_rate * 100:.1f}% | "
                f"{p.ai_tone.repetition_rate * 100:.1f}% |"
            )
        lines.append("")

    return "\n".join(lines)
