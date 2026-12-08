"""pywebview native desktop shell: local loopback FastAPI + per-process token bridge."""

from __future__ import annotations

import os
import secrets
import socket
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import uvicorn

from companion_core.config import AppConfig, load_config
from companion_core.server.app import create_app, resolve_web_dir
from companion_core.server.auth import AuthPrincipal


@dataclass(frozen=True)
class DesktopRuntimePaths:
    """Resolved runtime directories supporting both source checkout and frozen .exe."""

    base_dir: Path
    data_dir: Path
    global_dir: Path
    config_path: Path
    env_file: Path
    web_dir: Path | None


def _is_dir_writable(path: Path) -> bool:
    """Verify whether the current user can create files inside a directory."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".companion_write_probe_{os.getpid()}_{secrets.token_hex(4)}"
        probe.write_text("", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _fallback_user_data_dir() -> Path:
    """Return a user-writable application data directory when exe dir is read-only."""
    local_app_data = os.getenv("LOCALAPPDATA", "").strip()
    if local_app_data:
        return (Path(local_app_data) / "CompanionCore").resolve()
    return (Path.home() / ".companion-core").resolve()


def resolve_runtime_paths(
    *,
    config_path: Path | None = None,
    data_dir: Path | None = None,
    env_file: Path | None = None,
    web_dir: Path | None = None,
) -> DesktopRuntimePaths:
    """Resolve user-writable portable storage paths cleanly in source or PyInstaller mode."""
    env_home = os.getenv("COMPANION_USER_HOME", "").strip()
    if env_home:
        base_dir = Path(env_home).expanduser().resolve()
    elif getattr(sys, "frozen", False):
        # Portable layout: keep user data beside CompanionCore.exe when writable;
        # fall back to %LOCALAPPDATA%/CompanionCore if installed under a read-only folder.
        exe_dir = Path(sys.executable).resolve().parent
        base_dir = exe_dir if _is_dir_writable(exe_dir) else _fallback_user_data_dir()
    else:
        base_dir = Path.cwd().resolve()

    resolved_config = (
        Path(config_path).expanduser().resolve()
        if config_path is not None
        else (base_dir / "config.yaml")
    )
    resolved_env = (
        Path(env_file).expanduser().resolve()
        if env_file is not None
        else (base_dir / ".env")
    )
    resolved_data = (
        Path(data_dir).expanduser().resolve()
        if data_dir is not None
        else (base_dir / "companions")
    )
    resolved_global = base_dir / "global"
    resolved_web = resolve_web_dir(web_dir)

    return DesktopRuntimePaths(
        base_dir=base_dir,
        data_dir=resolved_data,
        global_dir=resolved_global,
        config_path=resolved_config,
        env_file=resolved_env,
        web_dir=resolved_web,
    )


def find_free_loopback_port() -> int:
    """Ask the OS for an unused TCP port bound strictly to 127.0.0.1."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class DesktopBridge:
    """Restricted JS API bridge exposed ONLY to the native pywebview window."""

    def __init__(self, token: str, api_base_url: str) -> None:
        self._token = token
        self._api_base_url = api_base_url

    def get_bootstrap(self) -> dict[str, str]:
        """Provide the process-exclusive ephemeral Bearer token to the local desktop WebView."""
        return {
            "token": self._token,
            "mode": "desktop",
            "apiBaseUrl": self._api_base_url,
        }


class DesktopRuntimeServer:
    """Manages an in-process background Uvicorn server bound to 127.0.0.1:<port>."""

    def __init__(
        self,
        config: AppConfig,
        *,
        config_path: Path,
        env_file: Path,
        web_dir: Path | None = None,
        seed_default_companion: bool = True,
    ) -> None:
        self.port = find_free_loopback_port()
        self.token = secrets.token_urlsafe(32)
        self.url = f"http://127.0.0.1:{self.port}"

        config.server.host = "127.0.0.1"
        config.server.port = self.port
        config.server.allow_non_loopback = False

        desktop_principal = AuthPrincipal(
            name="desktop_owner",
            token=self.token,
            allowed_companions=frozenset({"*"}),
            scopes=frozenset({"chat", "admin", "debug"}),
        )
        self.app = create_app(
            config,
            principals=[desktop_principal],
            web_dir=web_dir,
            config_path=config_path,
            env_file=env_file,
        )

        if seed_default_companion:
            self._ensure_starter_companion()

        self._uvicorn_config = uvicorn.Config(
            self.app,
            host="127.0.0.1",
            port=self.port,
            log_level="warning",
            access_log=False,
            # PyInstaller's windowed entry point has no stdout/stderr for Uvicorn formatters.
            log_config=(
                uvicorn.config.LOGGING_CONFIG
                if sys.stdout is not None and sys.stderr is not None
                else None
            ),
        )
        self._server = uvicorn.Server(self._uvicorn_config)
        self._thread = threading.Thread(
            target=self._server.run,
            name="companion-desktop-api",
            daemon=True,
        )

    def _ensure_starter_companion(self) -> None:
        """Seed a gentle starter companion when launching into an empty data directory."""
        runtime = self.app.state.runtime
        if runtime.bundle.list_companions():
            return
        examples_root = runtime.resolve_examples_root()
        daily_tpl = (examples_root / "daily_companion") if examples_root else None
        if daily_tpl is not None and (daily_tpl / "SOUL.md").is_file():
            runtime.bundle.init_from_template("linwan", daily_tpl)
        else:
            runtime.bundle.init_companion("linwan", display_name="林晚")
        runtime.memory.get_store("linwan")

    def start(self, timeout_sec: float = 15.0) -> None:
        self._thread.start()
        deadline = time.monotonic() + timeout_sec
        with httpx.Client(trust_env=False, timeout=0.5) as client:
            while time.monotonic() < deadline:
                if not self._thread.is_alive():
                    raise RuntimeError("Local Companion Core server exited prematurely.")
                try:
                    resp = client.get(f"{self.url}/healthz")
                    if resp.status_code == 200:
                        return
                except Exception:
                    time.sleep(0.05)
        raise RuntimeError(f"Local Companion Core server did not become ready in {timeout_sec}s.")

    def stop(self, timeout_sec: float = 8.0) -> None:
        self._server.should_exit = True
        if self._thread.is_alive():
            self._thread.join(timeout=timeout_sec)


def launch_desktop_app(
    *,
    config_path: Path | None = None,
    data_dir: Path | None = None,
    env_file: Path | None = None,
    web_dir: Path | None = None,
    width: int = 1240,
    height: int = 820,
    debug_devtools: bool = False,
    webview_module: Any | None = None,
) -> None:
    """Launch Companion Core in a native pywebview Edge WebView2 window with zero CLI noise."""
    paths = resolve_runtime_paths(
        config_path=config_path,
        data_dir=data_dir,
        env_file=env_file,
        web_dir=web_dir,
    )
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    paths.global_dir.mkdir(parents=True, exist_ok=True)

    cfg = load_config(
        paths.config_path if paths.config_path.exists() else None,
        env_file=paths.env_file,
        load_env=True,
    )
    cfg.data_dir = paths.data_dir
    cfg.global_dir = paths.global_dir

    if webview_module is None:
        try:
            import webview as webview_module  # type: ignore[no-redef]
        except ImportError as exc:
            raise RuntimeError(
                "未安装 pywebview。请先安装桌面依赖：uv pip install pywebview pyinstaller"
            ) from exc

    server = DesktopRuntimeServer(
        cfg,
        config_path=paths.config_path,
        env_file=paths.env_file,
        web_dir=paths.web_dir,
    )
    bridge = DesktopBridge(server.token, server.url)

    server.start()
    try:
        webview_module.create_window(
            "Companion Core",
            url=f"{server.url}/",
            js_api=bridge,
            width=width,
            height=height,
            min_size=(920, 620),
            background_color="#FAF9F5",
        )
        start_kwargs: dict[str, Any] = {"debug": debug_devtools}
        if sys.platform == "win32":
            start_kwargs["gui"] = "edgechromium"
        try:
            webview_module.start(**start_kwargs)
        except Exception:
            if "gui" in start_kwargs:
                start_kwargs.pop("gui")
                webview_module.start(**start_kwargs)
            else:
                raise
    finally:
        server.stop()
