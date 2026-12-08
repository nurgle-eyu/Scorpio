"""M3 tests: pywebview desktop runtime server, token bridge isolation, & CLI entry."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import httpx
from typer.testing import CliRunner

from companion_core.cli import app as cli_app
from companion_core.config import AppConfig
from companion_core.desktop.launcher import (
    DesktopBridge,
    DesktopRuntimeServer,
    launch_desktop_app,
    resolve_runtime_paths,
)


def test_desktop_runtime_server_boot_token_bridge_and_clean_shutdown(tmp_path: Path) -> None:
    cfg = AppConfig(
        data_dir=tmp_path / "companions",
        global_dir=tmp_path / "global",
    )
    server = DesktopRuntimeServer(
        cfg,
        config_path=tmp_path / "config.yaml",
        env_file=tmp_path / ".env",
    )
    bridge = DesktopBridge(server.token, server.url)
    server.start()
    try:
        # 1. Starter companion automatically seeded into empty data_dir
        assert (tmp_path / "companions" / "linwan" / "SOUL.md").is_file()

        # 2. Root HTML & JS NEVER leak the per-process desktop token
        html_resp = httpx.get(f"{server.url}/", timeout=5.0)
        assert html_resp.status_code == 200
        assert server.token not in html_resp.text

        js_resp = httpx.get(f"{server.url}/web/app.js", timeout=5.0)
        assert js_resp.status_code == 200
        assert server.token not in js_resp.text

        # 3. Unauthenticated API call remains fail-closed (401)
        unauth = httpx.get(f"{server.url}/api/v1/companions", timeout=5.0)
        assert unauth.status_code == 401

        # 4. Restricted JS bridge returns valid bootstrap token for desktop window
        bootstrap = bridge.get_bootstrap()
        assert bootstrap["mode"] == "desktop"
        assert bootstrap["token"] == server.token

        authed = httpx.get(
            f"{server.url}/api/v1/companions",
            headers={"Authorization": f"Bearer {bootstrap['token']}"},
            timeout=5.0,
        )
        assert authed.status_code == 200
        ids = [c["companion_id"] for c in authed.json()["companions"]]
        assert "linwan" in ids
    finally:
        server.stop()

    assert not server._thread.is_alive()


def test_launch_desktop_app_wires_webview_and_shuts_down(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}

    class _FakeWebview:
        @staticmethod
        def create_window(title: str, **kwargs: Any) -> None:
            captured["title"] = title
            captured["kwargs"] = kwargs
            # Probe live server while window is "open"
            bridge: DesktopBridge = kwargs["js_api"]
            boot = bridge.get_bootstrap()
            resp = httpx.get(
                f"{boot['apiBaseUrl']}/api/v1/settings/model",
                headers={"Authorization": f"Bearer {boot['token']}"},
                timeout=5.0,
            )
            captured["model_status"] = resp.status_code

        @staticmethod
        def start(**kwargs: Any) -> None:
            captured["started"] = True
            captured["start_kwargs"] = kwargs

    launch_desktop_app(
        config_path=tmp_path / "config.yaml",
        data_dir=tmp_path / "companions",
        env_file=tmp_path / ".env",
        webview_module=_FakeWebview,
    )
    assert captured["title"] == "Companion Core"
    assert captured["started"] is True
    assert captured["model_status"] == 200


def test_desktop_cli_help_and_runtime_paths(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("COMPANION_USER_HOME", str(tmp_path))
    paths = resolve_runtime_paths()
    assert paths.base_dir == tmp_path.resolve()
    assert paths.data_dir == (tmp_path / "companions").resolve()
    assert paths.config_path == (tmp_path / "config.yaml").resolve()

    runner = CliRunner()
    res = runner.invoke(cli_app, ["desktop", "--help"])
    assert res.exit_code == 0
    assert "pywebview" in res.output.lower()


def test_windowed_desktop_can_start_without_console_streams(tmp_path: Path, monkeypatch) -> None:
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    with monkeypatch.context() as no_console:
        no_console.setattr(sys, "stdout", None)
        no_console.setattr(sys, "stderr", None)
        server = DesktopRuntimeServer(
            cfg, config_path=tmp_path / "config.yaml", env_file=tmp_path / ".env"
        )
        server.start()
        try:
            health = httpx.get(f"{server.url}/healthz")
        finally:
            server.stop()
    assert health.status_code == 200
