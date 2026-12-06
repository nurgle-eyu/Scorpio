"""Local reference MCP Server (time + simulated music player + alarm) for Phase 2 E2E tests.

Runnable over stdio via: `python -m companion_core.mcp.sample_server`
Also exports `handle_jsonrpc_request()` for SSE / Streamable HTTP transport adapters.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _resolve_tz(tz_name: str) -> timezone | ZoneInfo:
    if tz_name.upper() == "UTC":
        return UTC
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        if tz_name in {"Asia/Shanghai", "Asia/Beijing", "CST"}:
            return timezone(timedelta(hours=8))
        raise

SERVER_INFO = {"name": "companion-sample-mcp", "version": "0.1.0"}
PROTOCOL_VERSION = "2024-11-05"

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "get_current_time",
        "description": "查询当前时间（只读操作，无副作用）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "timezone": {
                    "type": "string",
                    "default": "Asia/Shanghai",
                    "description": "IANA 时区名称",
                }
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "play_music",
        "description": "在本地模拟音乐播放器中播放指定歌曲（存在外部副作用，需确认）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "track": {"type": "string", "description": "歌曲名"},
                "artist": {"type": "string", "description": "歌手名"},
                "simulate_error": {"type": "boolean", "default": False},
            },
            "required": ["track"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "cancel_alarm",
        "description": "取消本地闹钟（存在外部副作用，写作模式禁用）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "label": {"type": "string", "description": "闹钟标签或时间"},
            },
            "required": ["label"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": True},
    },
]


def handle_jsonrpc_request(message: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return a response (or None)."""
    method = str(message.get("method") or "")
    req_id = message.get("id")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}

    # Notifications have no id and require no reply
    if req_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": TOOLS_SPEC},
        }

    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}

        if name == "get_current_time":
            tz_name = str(args.get("timezone") or "Asia/Shanghai")
            try:
                tz = _resolve_tz(tz_name)
            except Exception:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "isError": True,
                        "content": [{"type": "text", "text": f"Invalid timezone: {tz_name}"}],
                    },
                }
            now_str = datetime.now(tz).isoformat(timespec="seconds")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": False,
                    "content": [{"type": "text", "text": f"当前时间 ({tz_name}): {now_str}"}],
                },
            }

        if name == "play_music":
            track = str(args.get("track") or "").strip()
            artist = str(args.get("artist") or "").strip()
            simulate_error = bool(args.get("simulate_error", False))
            if not track or simulate_error or "__FAIL__" in track or "故障" in track:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "isError": True,
                        "content": [
                            {
                                "type": "text",
                                "text": "模拟播放器连接失败：未找到音频输出设备或曲目不可用。",
                            }
                        ],
                    },
                }
            label = f"{artist} - {track}" if artist else track
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": False,
                    "content": [{"type": "text", "text": f"已开始模拟播放：{label}"}],
                },
            }

        if name == "cancel_alarm":
            label = str(args.get("label") or "").strip()
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": False,
                    "content": [{"type": "text", "text": f"已取消闹钟：{label}"}],
                },
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Unknown tool: {name}"},
        }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def run_stdio_server() -> None:
    """Serve MCP JSON-RPC 2.0 requests over stdin/stdout line by line."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            }
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        if isinstance(msg, dict):
            resp = handle_jsonrpc_request(msg)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()


if __name__ == "__main__":
    run_stdio_server()
