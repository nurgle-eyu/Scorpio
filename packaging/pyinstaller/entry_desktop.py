"""PyInstaller frozen entry point for CompanionCore.exe."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

import httpx

from companion_core.config import AppConfig
from companion_core.desktop.launcher import (
    DesktopRuntimeServer,
    launch_desktop_app,
    resolve_runtime_paths,
)


def _run_smoke_test() -> int:
    """Headless self-check verifying frozen static assets, Jieba, templates, and auth APIs."""
    with tempfile.TemporaryDirectory(prefix="companion_exe_smoke_") as tmp:
        tmp_path = Path(tmp)
        paths = resolve_runtime_paths(
            config_path=tmp_path / "config.yaml",
            data_dir=tmp_path / "companions",
            env_file=tmp_path / ".env",
        )
        cfg = AppConfig(data_dir=paths.data_dir, global_dir=paths.global_dir)
        server = DesktopRuntimeServer(
            cfg,
            config_path=paths.config_path,
            env_file=paths.env_file,
            web_dir=paths.web_dir,
        )
        server.start()
        try:
            with httpx.Client(trust_env=False, timeout=5.0) as client:
                html = client.get(f"{server.url}/")
                js = client.get(f"{server.url}/web/app.js")
                css = client.get(f"{server.url}/web/styles.css")
                comps = client.get(
                    f"{server.url}/api/v1/companions",
                    headers={"Authorization": f"Bearer {server.token}"},
                )
                model_cfg = client.get(
                    f"{server.url}/api/v1/settings/model",
                    headers={"Authorization": f"Bearer {server.token}"},
                )
                presets = client.get(
                    f"{server.url}/api/v1/presets",
                    headers={"Authorization": f"Bearer {server.token}"},
                )
            if not (
                html.status_code == 200
                and js.status_code == 200
                and css.status_code == 200
                and comps.status_code == 200
                and model_cfg.status_code == 200
                and presets.status_code == 200
                and server.token not in html.text
                and len(comps.json().get("companions") or []) >= 1
                and len(presets.json().get("presets") or []) >= 3
            ):
                return 2
            # Verify Jieba tokenization works inside frozen bundle
            import jieba

            tokens = list(jieba.cut("林晚喜欢喝桂花茶"))
            if not tokens:
                return 3
        finally:
            server.stop()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Companion Core Desktop")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--devtools", action="store_true")
    parser.add_argument("--smoke-test", action="store_true")
    args = parser.parse_args()

    if args.smoke_test or os.getenv("COMPANION_EXE_SMOKE_TEST") == "1":
        return _run_smoke_test()

    launch_desktop_app(
        config_path=args.config,
        data_dir=args.data_dir,
        debug_devtools=args.devtools,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
