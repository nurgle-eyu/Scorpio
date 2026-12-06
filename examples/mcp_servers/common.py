"""Shared JSON-RPC 2.0 MCP server scaffold for Phase 4 lifestyle example servers."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

PROTOCOL_VERSION = "2024-11-05"

ToolHandler = Callable[[dict[str, Any]], tuple[bool, str]]


@dataclass(frozen=True)
class MCPToolDefinition:
    """Declarative MCP tool schema + handler."""

    name: str
    description: str
    input_schema: dict[str, Any]
    annotations: dict[str, Any]
    handler: ToolHandler

    def to_spec(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": self.annotations,
        }


class MCPExampleServer:
    """Minimal, dependency-light JSON-RPC 2.0 MCP server (stdio & in-process handler)."""

    def __init__(self, name: str, version: str = "0.2.0") -> None:
        self.server_info = {"name": name, "version": version}
        self._tools: dict[str, MCPToolDefinition] = {}

    def register_tool(self, tool: MCPToolDefinition) -> None:
        self._tools[tool.name] = tool

    def handle_jsonrpc_request(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 MCP message and return a response dict (or None)."""
        method = str(message.get("method") or "")
        req_id = message.get("id")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}

        if req_id is None:
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": self.server_info,
                },
            }

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": [tool.to_spec() for tool in self._tools.values()]},
            }

        if method == "tools/call":
            name = str(params.get("name") or "")
            args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            tool = self._tools.get(name)
            if tool is None:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                }
            try:
                ok, text = tool.handler(args)
            except Exception as exc:
                ok, text = False, f"Tool '{name}' internal error: {exc}"
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": not ok,
                    "content": [{"type": "text", "text": text}],
                },
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def run_stdio(self) -> None:
        """Serve JSON-RPC 2.0 requests line-by-line over stdin/stdout."""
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
                resp = self.handle_jsonrpc_request(msg)
                if resp is not None:
                    sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                    sys.stdout.flush()
