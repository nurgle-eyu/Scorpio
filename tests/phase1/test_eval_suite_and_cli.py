"""Phase 1 tests: AI-tone, 12-scenario diag, A/B matrix, 50-turn simulator, blind export, CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from companion_core.cli import app as cli_app
from companion_core.config import AppConfig
from companion_core.core.types import InteractionMode
from companion_core.eval.ab_matrix import run_ab_matrix
from companion_core.eval.ai_tone import (
    detect_ai_tone_turn,
    evaluate_ai_tone_transcript,
)
from companion_core.eval.blind_export import (
    BlindBallot,
    export_blind_eval_pack,
    score_blind_ballots,
)
from companion_core.eval.diagnostic_runner import run_diagnostic_suite
from companion_core.eval.user_simulator import run_longrun_suite

REPO_ROOT = Path(__file__).resolve().parents[2]
SCENARIOS_DIR = REPO_ROOT / "eval" / "scenarios"


def test_ai_tone_blacklist_detector_and_mode_isolation() -> None:
    # 1. Three-point summary + unsolicited advice + customer service in CHAT mode -> flagged
    bad_chat = detect_ai_tone_turn(
        "1. 建议你早点休息\n2. 喝杯热水\n希望这能帮到你，随时告诉我。",
        user_text="今天好累啊",
        mode=InteractionMode.CHAT,
    )
    assert bad_chat.flagged is True
    assert "three_point_summary" in bad_chat.violations
    assert "unsolicited_advice" in bad_chat.violations
    assert "customer_service_cliche" in bad_chat.violations

    # 2. Action brackets flagged in CHAT, permitted in RP/WRITING
    action_chat = detect_ai_tone_turn(
        "（轻轻叹气）好啦别难过了。",
        user_text="有点失落",
        mode=InteractionMode.CHAT,
    )
    assert action_chat.flagged is True
    assert "action_brackets_overflow" in action_chat.violations

    action_rp = detect_ai_tone_turn(
        "（轻轻叹气）林雾望向暴风雪中的灯塔。",
        user_text="继续写这段剧情",
        mode=InteractionMode.RP,
    )
    assert action_rp.flagged is False

    # 3. Clean natural chat + repetition rate check
    metrics = evaluate_ai_tone_transcript(
        [
            ("好累啊", "辛苦啦，赶紧先洗个热水澡歇会儿。", InteractionMode.CHAT),
            ("饿了", "楼下那家生煎还开着没？", InteractionMode.CHAT),
            ("开着呢", "楼下那家生煎还开着没？", InteractionMode.CHAT),
        ]
    )
    assert metrics.flagged_turns == 0
    assert metrics.repetition_rate == pytest.approx(0.5)


async def test_12_scenario_36_checkpoint_diagnostic_suite_mock() -> None:
    cfg = AppConfig()
    result = await run_diagnostic_suite(cfg, scenarios_dir=SCENARIOS_DIR)

    assert result.total_scenarios == 12
    assert result.passed_scenarios == 12, [
        (
            s.scenario_id,
            [(c.checkpoint_id, c.passed, c.detail) for c in s.checkpoints if not c.passed],
        )
        for s in result.scenarios
        if not s.passed
    ]
    assert result.total_checkpoints == 36
    assert result.passed_checkpoints == 36
    assert result.checkpoint_pass_rate == 1.0
    for gate in ("G1", "G2", "G3", "G4", "G5", "G6", "P1"):
        assert result.gate_pass_rates[gate] == 1.0
    assert result.chinese_recall_hit_rate == 1.0
    assert result.anti_junk_block_rate == 1.0
    assert result.ai_tone.flagged_rate <= 0.05


async def test_ab_matrix_and_blind_export_pipeline(tmp_path: Path) -> None:
    cfg = AppConfig()
    ab = await run_ab_matrix(cfg, scenarios_dir=SCENARIOS_DIR, mode="mock")

    assert len(ab.variants) == 6
    by_id = {v.spec.variant_id: v for v in ab.variants}
    assert set(by_id.keys()) == {
        "mem_r1_observational",
        "mem_r2_hybrid",
        "recall_agentic_tool",
        "perspective_objective_only",
        "char_raw_persona",
        "char_skill_injected",
    }
    # Baseline raw_persona should show higher AI-tone flag rate than anchor/skill candidates
    assert by_id["char_raw_persona"].diagnostic.ai_tone.flagged_rate > (
        by_id["mem_r2_hybrid"].diagnostic.ai_tone.flagged_rate
    )
    assert by_id["char_skill_injected"].diagnostic.ai_tone.flagged_rate <= 0.05

    # Export anonymous blind pack and verify ballot scoring
    pack = export_blind_eval_pack(
        ab,
        tmp_path / "blind",
        run_id="ab_test_01",
        left_variant_id="char_raw_persona",
        right_variant_id="mem_r2_hybrid",
        seed=123,
    )
    assert pack.item_count == 12
    md_text = Path(pack.markdown_path).read_text(encoding="utf-8")
    # Anonymity check: true variant IDs must NOT appear in blind Markdown
    assert "char_raw_persona" not in md_text
    assert "mem_r2_hybrid" not in md_text
    assert "Candidate A" in md_text and "Candidate B" in md_text

    # Simulate human ballots always preferring mem_r2_hybrid
    ballots = [
        BlindBallot(
            item_id=k.item_id,
            human_like_winner="A" if k.candidate_a_variant == "mem_r2_hybrid" else "B",
            in_character_winner="A" if k.candidate_a_variant == "mem_r2_hybrid" else "B",
            continuity_winner="A" if k.candidate_a_variant == "mem_r2_hybrid" else "B",
            overall_winner="A" if k.candidate_a_variant == "mem_r2_hybrid" else "B",
        )
        for k in pack.items
    ]
    scores = score_blind_ballots(pack.items, ballots)
    assert scores["mem_r2_hybrid"]["win_rate"] == 1.0
    assert scores["char_raw_persona"]["win_rate"] == 0.0


async def test_50_turn_4_persona_longrun_simulator_health() -> None:
    cfg = AppConfig()
    result = await run_longrun_suite(cfg, turns_per_persona=50)

    assert len(result.personas) == 4
    assert all(p.turns_executed == 50 for p in result.personas)
    assert all(p.flush_runs >= 1 for p in result.personas)
    assert all(p.dream_runs >= 1 for p in result.personas)
    # P1 & P0 long-run invariants
    assert result.max_memory_md_lines <= 180
    assert result.avg_expired_relative_date_ratio <= 0.02
    assert result.avg_anti_junk_filter_rate >= 0.85
    assert result.total_workspace_pollution == 0
    assert result.total_retracted_resurrections == 0
    assert result.avg_ai_tone_flagged_rate <= 0.05
    assert result.avg_repetition_rate <= 0.10


def test_cli_dream_and_eval_commands(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Isolate CWD from any developer-local .env / config.yaml in repo root
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    data_dir = tmp_path / "companions"
    runs_dir = tmp_path / "runs"

    # 1. init + dream CLI
    r_init = runner.invoke(cli_app, ["init", "momo", "--data-dir", str(data_dir)])
    assert r_init.exit_code == 0, r_init.output
    r_dream = runner.invoke(cli_app, ["dream", "momo", "--data-dir", str(data_dir)])
    assert r_dream.exit_code == 0, r_dream.output
    assert "Auto Dream 'momo' [ok]" in r_dream.output

    # 2. eval run --suite ab --mode mock + eval report --blind-export
    r_ab = runner.invoke(
        cli_app,
        [
            "eval",
            "run",
            "--suite",
            "ab",
            "--mode",
            "mock",
            "--scenarios-dir",
            str(SCENARIOS_DIR),
            "--output-dir",
            str(runs_dir),
        ],
    )
    assert r_ab.exit_code == 0, r_ab.output
    run_dirs = list(runs_dir.iterdir())
    assert len(run_dirs) == 1
    run_id = run_dirs[0].name

    r_rep = runner.invoke(
        cli_app,
        ["eval", "report", run_id, "--runs-dir", str(runs_dir), "--blind-export"],
    )
    assert r_rep.exit_code == 0, r_rep.output
    assert (run_dirs[0] / "report.md").exists()
    assert (run_dirs[0] / "blind" / "blind_eval_pack.md").exists()
    assert (run_dirs[0] / "blind" / "blind_eval_key.json").exists()

    # 3. Real eval mode refuses cleanly (exit code 2) when API keys are missing
    for key in (
        "COMPANION_CHAT_API_KEY",
        "COMPANION_MEMORY_API_KEY",
        "COMPANION_WRITING_API_KEY",
        "COMPANION_REAL_EVAL",
        "COMPANION_REAL_EVAL_MAX_USD",
    ):
        monkeypatch.delenv(key, raising=False)
    r_cred = runner.invoke(cli_app, ["eval", "check-credentials"])
    assert r_cred.exit_code == 2
    payload = json.loads(r_cred.output)
    assert payload["ready_for_real_eval"] is False

    r_real = runner.invoke(
        cli_app,
        [
            "eval",
            "run",
            "--suite",
            "diag",
            "--mode",
            "real",
            "--scenarios-dir",
            str(SCENARIOS_DIR),
            "--output-dir",
            str(runs_dir),
        ],
    )
    assert r_real.exit_code == 2
    assert "missing_api_keys_for_phase1_eval" in r_real.output
