"""Phase 3 tests: Sanitized example templates, CLI quickstart, and live `companion serve`."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from companion_core.character.engine import Phase2CharacterEngine
from companion_core.character.lorebook import parse_lorebook_entries
from companion_core.cli import app as cli_app
from companion_core.config import AppConfig
from companion_core.core.pipeline import CompanionPipeline
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import CoalescedTurn, InteractionMode
from companion_core.llm.mock_router import MockModelRouter
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = REPO_ROOT / "companions" / "examples"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_example_templates_are_complete_and_sanitized() -> None:
    """Verify both open-source companion templates exist, pass schema checks, and hold no PII/DB."""
    for tpl_name in ("daily_companion", "novel_partner"):
        tpl_dir = EXAMPLES_DIR / tpl_name
        assert tpl_dir.is_dir(), f"Missing template directory: {tpl_dir}"

        # Required Portable Soul Bundle files
        for rel in (
            "SOUL.md",
            "USER.md",
            "skills/voice_anchors.md",
            "memory/MEMORY.md",
            "character.json",
            "state.json",
        ):
            p = tpl_dir / rel
            assert p.is_file() and p.read_text(encoding="utf-8").strip(), f"Empty/missing {p}"

        # MEMORY.md strictly within 180-line cap
        mem_lines = (tpl_dir / "memory" / "MEMORY.md").read_text(encoding="utf-8").splitlines()
        assert len(mem_lines) <= 180

        # Valid CCv3 JSON
        card = json.loads((tpl_dir / "character.json").read_text(encoding="utf-8"))
        assert card["spec"] == "chara_card_v3"
        assert card["data"]["name"]

        # Zero personal runtime DBs, traces, archives, or API keys
        for item in tpl_dir.rglob("*"):
            assert not item.name.endswith((".sqlite", ".sqlite3", ".db", ".log"))
            assert item.name != "traces.jsonl"
            assert "archive" not in item.parts
            if item.is_file():
                body = item.read_text(encoding="utf-8")
                assert "sk-" not in body
                assert "Bearer " not in body

    # novel_partner ships with valid Lorebook & isolated demo workspace
    lb_path = EXAMPLES_DIR / "novel_partner" / "lorebook.json"
    lb_raw = json.loads(lb_path.read_text(encoding="utf-8"))
    entries = parse_lorebook_entries(lb_raw)
    assert len(entries) >= 3
    assert any(e.constant for e in entries)
    canon = EXAMPLES_DIR / "novel_partner" / "workspace" / "demo_story" / "canon_sheet.md"
    assert canon.is_file()


@pytest.mark.asyncio
async def test_cli_init_from_templates_and_runtime_isolation(tmp_path: Path) -> None:
    """Instantiate both templates via CLI and verify Lorebook trigger + workspace isolation."""
    runner = CliRunner()
    data_dir = tmp_path / "companions"

    res1 = runner.invoke(
        cli_app,
        ["init", "linwan", "--from-template", "daily_companion", "--data-dir", str(data_dir)],
    )
    assert res1.exit_code == 0, res1.output

    res2 = runner.invoke(
        cli_app,
        ["init", "shenyan", "--from-template", "novel_partner", "--data-dir", str(data_dir)],
    )
    assert res2.exit_code == 0, res2.output

    cfg = AppConfig(data_dir=data_dir, global_dir=tmp_path / "global")
    bundle = SoulBundleManager(cfg.data_dir, cfg.global_dir)
    router = MockModelRouter()
    memory = LocalMemoryEngine(cfg, bundle_manager=bundle, model_router=router)
    state_mgr = LocalStateManager(cfg, memory, bundle_manager=bundle)
    char_eng = Phase2CharacterEngine(cfg, bundle)
    pipeline = CompanionPipeline(
        cfg, memory, state_mgr, router, character_engine=char_eng
    )

    # Run writing turn in novel_partner's isolated demo_story workspace triggering Lorebook
    now = memory.clock.now("shenyan")
    ws_ctx = await pipeline.process_turn(
        CoalescedTurn(
            turn_id="t_novel_1",
            companion_id="shenyan",
            session_id="s1",
            scope="workspace:demo_story",
            mode=InteractionMode.WRITING,
            merged_content="帮我续写陆寻去旧钟楼查失踪卷宗的段落",
            raw_msg_ids=["m1"],
            current_time=now,
            elapsed_since_last_sec=0.0,
        )
    )
    assert ws_ctx.context_bundle is not None
    assert "陆寻" in ws_ctx.context_bundle.semi_static_hot
    assert any("钟楼" in e.title or "钟楼" in e.content for e in ws_ctx.triggered_lore)

    # Reality USER.md and MEMORY.md must remain zero-polluted (G2)
    assert "陆寻" not in bundle.read_user("shenyan")
    assert "陆寻" not in bundle.read_memory_md("shenyan")


def test_clean_env_companion_serve_out_of_box(tmp_path: Path) -> None:
    """Simulate clean-env 3-minute quickstart: init template -> `companion serve` -> HTTP."""
    t0 = time.monotonic()
    port = _find_free_port()
    token = "quickstart-test-token-123"
    data_dir = tmp_path / "companions"
    global_dir = tmp_path / "global"
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        f"""data_dir: "{data_dir.as_posix()}"
global_dir: "{global_dir.as_posix()}"
models:
  chat:
    provider: "mock"
  memory:
    provider: "mock"
  writing:
    provider: "mock"
  embedding:
    enabled: false
server:
  host: "127.0.0.1"
  port: {port}
  allow_non_loopback: false
""",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["COMPANION_SERVER_TOKEN"] = token

    init_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "companion_core.cli",
            "init",
            "linwan",
            "--from-template",
            "daily_companion",
            "--config",
            str(cfg_path),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert init_proc.returncode == 0, init_proc.stderr + init_proc.stdout

    serve_proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "companion_core.cli",
            "serve",
            "--config",
            str(cfg_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        base_url = f"http://127.0.0.1:{port}"
        ready = False
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            try:
                r = httpx.get(f"{base_url}/healthz", timeout=0.5)
                if r.status_code == 200:
                    ready = True
                    break
            except Exception:
                time.sleep(0.1)
        assert ready, "companion serve did not become ready within 25s"
        elapsed = time.monotonic() - t0
        assert elapsed < 180.0, f"Out-of-box startup exceeded 3 minutes: {elapsed:.1f}s"

        # Static Web Debug Console reachable
        home = httpx.get(f"{base_url}/", timeout=5.0)
        assert home.status_code == 200
        assert "Companion Core" in home.text

        # Unauthenticated API rejected, authenticated API + OpenAI endpoint reachable
        assert httpx.get(f"{base_url}/api/v1/companions", timeout=5.0).status_code == 401
        auth_headers = {"Authorization": f"Bearer {token}"}

        comps = httpx.get(f"{base_url}/api/v1/companions", headers=auth_headers, timeout=5.0)
        assert comps.status_code == 200
        assert any(c["companion_id"] == "linwan" for c in comps.json()["companions"])

        models = httpx.get(f"{base_url}/v1/models", headers=auth_headers, timeout=5.0)
        assert models.status_code == 200
        assert any(m["id"] == "companion:linwan" for m in models.json()["data"])
    finally:
        serve_proc.terminate()
        try:
            serve_proc.wait(timeout=8.0)
        except subprocess.TimeoutExpired:
            serve_proc.kill()
            serve_proc.wait(timeout=5.0)
