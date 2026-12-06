"""Example Lifestyle MCP Server: Local / Simulated Listen-Together Music Player.

Run over stdio:
  uv run python examples/mcp_servers/music_together_server.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from examples.mcp_servers.common import MCPExampleServer, MCPToolDefinition


class ListenTogetherState:
    """Simulated shared music playback session between user and companion."""

    def __init__(self, state_file: Path | None = None) -> None:
        self.state_file = state_file
        self.state: dict[str, Any] = {
            "is_playing": False,
            "track": "",
            "artist": "",
            "mood_tag": "",
            "position_sec": 0,
            "duration_sec": 240,
            "queue": [],
        }
        if self.state_file is not None and self.state_file.exists():
            try:
                loaded = json.loads(self.state_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.state.update(loaded)
            except Exception:
                pass

    def _persist(self) -> None:
        if self.state_file is None:
            return
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)


def create_server(state_file: Path | None = None) -> MCPExampleServer:
    """Create the Listen-Together Music example MCP Server."""
    env_path = os.getenv("COMPANION_MUSIC_STATE_FILE", "").strip()
    resolved_path = state_file or (Path(env_path) if env_path else None)
    session = ListenTogetherState(resolved_path)
    server = MCPExampleServer("companion-music-together-mcp")

    def _handle_status(_args: dict[str, Any]) -> tuple[bool, str]:
        st = session.state
        if not st["track"]:
            return True, "当前共听房间暂未播放曲目。"
        state_word = "正在共听" if st["is_playing"] else "已暂停"
        artist_part = f"{st['artist']} - " if st["artist"] else ""
        mood_part = f" [氛围: {st['mood_tag']}]" if st["mood_tag"] else ""
        progress = f"{st['position_sec']}s/{st['duration_sec']}s"
        return (
            True,
            f"{state_word}：{artist_part}{st['track']} ({progress}){mood_part}",
        )

    def _handle_play(args: dict[str, Any]) -> tuple[bool, str]:
        track = str(args.get("track") or "").strip()
        artist = str(args.get("artist") or "").strip()
        mood_tag = str(args.get("mood_tag") or "").strip()
        simulate_error = bool(args.get("simulate_error", False))
        if not track or simulate_error or "__FAIL__" in track or "故障" in track:
            return False, "模拟共听播放器故障：音频流连接失败或曲目不存在。"
        if session.state["track"]:
            session.state["queue"].append(session.state["track"])
        session.state.update(
            {
                "is_playing": True,
                "track": track,
                "artist": artist,
                "mood_tag": mood_tag,
                "position_sec": 0,
            }
        )
        session._persist()
        label = f"{artist} - {track}" if artist else track
        return True, f"已开启音乐共听：{label}"

    def _handle_pause_resume(args: dict[str, Any]) -> tuple[bool, str]:
        action = str(args.get("action") or "").strip().lower()
        if not session.state["track"]:
            return False, "当前没有正在共听的曲目。"
        if action == "pause":
            session.state["is_playing"] = False
            session._persist()
            return True, f"已暂停共听：{session.state['track']}"
        if action == "resume":
            session.state["is_playing"] = True
            session._persist()
            return True, f"已恢复共听：{session.state['track']}"
        return False, f"不支持的操作：{action!r}（仅支持 pause / resume）。"

    def _handle_sync_progress(args: dict[str, Any]) -> tuple[bool, str]:
        if not session.state["track"]:
            return False, "当前没有正在共听的曲目。"
        pos = max(0, min(int(args.get("position_sec") or 0), int(session.state["duration_sec"])))
        session.state["position_sec"] = pos
        session._persist()
        return True, f"已同步共听进度至 {pos}s / {session.state['duration_sec']}s。"

    server.register_tool(
        MCPToolDefinition(
            name="music_get_status",
            description="查询当前音乐共听播放状态与进度（只读操作）。",
            input_schema={"type": "object", "properties": {}},
            annotations={"readOnlyHint": True, "destructiveHint": False},
            handler=_handle_status,
        )
    )
    server.register_tool(
        MCPToolDefinition(
            name="music_play_together",
            description="播放指定歌曲开启音乐共听（存在外部副作用，需人工确认，写作模式禁用）。",
            input_schema={
                "type": "object",
                "properties": {
                    "track": {"type": "string", "description": "歌曲名"},
                    "artist": {"type": "string", "default": ""},
                    "mood_tag": {"type": "string", "default": ""},
                    "simulate_error": {"type": "boolean", "default": False},
                },
                "required": ["track"],
            },
            annotations={"readOnlyHint": False, "destructiveHint": False},
            handler=_handle_play,
        )
    )
    server.register_tool(
        MCPToolDefinition(
            name="music_pause_resume",
            description="暂停或恢复当前共听播放（存在副作用，需确认）。",
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["pause", "resume"]},
                },
                "required": ["action"],
            },
            annotations={"readOnlyHint": False, "destructiveHint": False},
            handler=_handle_pause_resume,
        )
    )
    server.register_tool(
        MCPToolDefinition(
            name="music_sync_progress",
            description="同步当前共听曲目播放进度（秒）。",
            input_schema={
                "type": "object",
                "properties": {"position_sec": {"type": "integer", "minimum": 0}},
                "required": ["position_sec"],
            },
            annotations={"readOnlyHint": False, "destructiveHint": False},
            handler=_handle_sync_progress,
        )
    )
    return server


_DEFAULT_SERVER = create_server()


def handle_jsonrpc_request(message: dict[str, Any]) -> dict[str, Any] | None:
    return _DEFAULT_SERVER.handle_jsonrpc_request(message)


def main() -> None:
    parser = argparse.ArgumentParser(description="Companion Core Listen-Together Music MCP Server")
    parser.add_argument(
        "--state-file", type=Path, default=None, help="Optional JSON playback state path."
    )
    args = parser.parse_args()
    create_server(state_file=args.state_file).run_stdio()


if __name__ == "__main__":
    main()
