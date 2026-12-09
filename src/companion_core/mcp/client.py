"""Standard JSON-RPC 2.0 MCP Client supporting stdio, SSE, and Streamable HTTP transports."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Any
from urllib.parse import urljoin

import httpx

from companion_core import __version__
from companion_core.config import MCPServerConfig
from companion_core.core.types import ToolSchema

MCP_PROTOCOL_VERSION = "2024-11-05"


class MCPClientError(RuntimeError):
    """Raised when an MCP transport fails to connect, parse, or complete a JSON-RPC call."""


def _resolve_headers(headers_env: dict[str, str]) -> dict[str, str]:
    headers: dict[str, str] = {}
    for header_name, env_name in headers_env.items():
        val = os.getenv(env_name, "").strip()
        if val:
            headers[header_name] = val
    return headers


def _parse_tool_schemas(
    raw_tools: Sequence[dict[str, Any]],
    *,
    side_effect_overrides: Sequence[str] = (),
) -> list[ToolSchema]:
    override_set = set(side_effect_overrides)
    schemas: list[ToolSchema] = []
    for raw in raw_tools:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        description = str(raw.get("description") or "").strip()
        input_schema = raw.get("inputSchema")
        if not isinstance(input_schema, dict):
            input_schema = raw.get("parameters") if isinstance(raw.get("parameters"), dict) else {}
        annotations = raw.get("annotations") if isinstance(raw.get("annotations"), dict) else {}
        read_only = annotations.get("readOnlyHint")
        destructive = annotations.get("destructiveHint")
        has_side_effects = bool(
            name in override_set
            or destructive is True
            or read_only is False
            or raw.get("has_side_effects") is True
        )
        schemas.append(
            ToolSchema(
                name=name,
                description=description,
                parameters=input_schema,
                has_side_effects=has_side_effects,
            )
        )
    return schemas


def _extract_call_result(response: dict[str, Any]) -> tuple[bool, str, str | None]:
    """Extract `(ok, output_text, error_msg)` from a standard MCP `tools/call` JSON-RPC reply."""
    if "error" in response and response["error"] is not None:
        err = response["error"]
        err_msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        return False, "", err_msg

    result = response.get("result")
    if not isinstance(result, dict):
        return False, "", "Malformed MCP tools/call result."

    content = result.get("content")
    text_parts: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text_parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                text_parts.append(item)
    elif isinstance(content, str):
        text_parts.append(content)
    output_text = "\n".join(p for p in text_parts if p).strip()

    if result.get("isError") is True:
        return False, output_text, output_text or "MCP tool returned isError=true."
    return True, output_text, None


class MCPTransportClient(ABC):
    """Base protocol for MCP transport clients."""

    def __init__(self, config: MCPServerConfig) -> None:
        self.config = config
        self._req_id = 0
        self._initialized = False

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    @abstractmethod
    async def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Send a JSON-RPC 2.0 request and await its matching response."""

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Send a JSON-RPC 2.0 notification (no response expected)."""
        return None

    async def ensure_initialized(self) -> None:
        if self._initialized:
            return
        resp = await self.request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "companion-core", "version": __version__},
            },
        )
        if "error" in resp and resp["error"] is not None:
            raise MCPClientError(f"MCP initialize failed: {resp['error']}")
        await self.notify("notifications/initialized", {})
        self._initialized = True

    async def list_tools(self) -> list[ToolSchema]:
        await self.ensure_initialized()
        resp = await self.request("tools/list", {})
        if "error" in resp and resp["error"] is not None:
            raise MCPClientError(f"MCP tools/list failed: {resp['error']}")
        result = resp.get("result") if isinstance(resp.get("result"), dict) else {}
        raw_tools = result.get("tools") if isinstance(result.get("tools"), list) else []
        return _parse_tool_schemas(
            raw_tools,
            side_effect_overrides=self.config.side_effect_tools,
        )

    async def call_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> tuple[bool, str, str | None]:
        await self.ensure_initialized()
        resp = await self.request(
            "tools/call",
            {"name": name, "arguments": arguments},
        )
        return _extract_call_result(resp)

    @abstractmethod
    async def close(self) -> None:
        """Close underlying subprocess or network connections cleanly."""


class StdioMCPClient(MCPTransportClient):
    """MCP Client communicating over subprocess newline-delimited JSON-RPC 2.0 stdio."""

    def __init__(self, config: MCPServerConfig) -> None:
        super().__init__(config)
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()

    async def _ensure_process(self) -> asyncio.subprocess.Process:
        if self._proc is not None and self._proc.returncode is None:
            return self._proc
        if not self.config.command:
            raise MCPClientError(f"Stdio MCP server '{self.config.name}' has empty command.")

        # Pass minimal safe environment plus explicitly requested env vars
        safe_keys = (
            "PATH",
            "PATHEXT",
            "SYSTEMROOT",
            "COMSPEC",
            "TEMP",
            "TMP",
            "HOME",
            "USERPROFILE",
            "PYTHONPATH",
            "PYTHONUTF8",
        )
        env = {k: os.environ[k] for k in safe_keys if k in os.environ}
        env["PYTHONIOENCODING"] = "utf-8"
        for var in self.config.env_vars:
            if var in os.environ:
                env[var] = os.environ[var]

        self._proc = await asyncio.create_subprocess_exec(
            *self.config.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        self._initialized = False
        return self._proc

    async def _send_line(self, payload: dict[str, Any]) -> None:
        proc = await self._ensure_process()
        if proc.stdin is None:
            raise MCPClientError("Stdio MCP process stdin is unavailable.")
        encoded = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        proc.stdin.write(encoded)
        await proc.stdin.drain()

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        async with self._lock:
            msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                msg["params"] = params
            await self._send_line(msg)

    async def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        async with self._lock:
            req_id = self._next_id()
            msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                msg["params"] = params
            await self._send_line(msg)

            proc = await self._ensure_process()
            if proc.stdout is None:
                raise MCPClientError("Stdio MCP process stdout is unavailable.")

            deadline = asyncio.get_running_loop().time() + self.config.timeout_sec
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise MCPClientError(
                        f"Timed out waiting for MCP stdio response to '{method}'."
                    )
                line_bytes = await asyncio.wait_for(proc.stdout.readline(), timeout=remaining)
                if not line_bytes:
                    stderr_text = ""
                    if proc.stderr is not None:
                        with_err = await proc.stderr.read()
                        stderr_text = with_err.decode("utf-8", errors="replace").strip()
                    raise MCPClientError(
                        f"MCP stdio server '{self.config.name}' closed unexpectedly. {stderr_text}"
                    )
                line = line_bytes.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict) and parsed.get("id") == req_id:
                    return parsed

    async def close(self) -> None:
        if self._proc is None:
            return
        proc = self._proc
        self._proc = None
        self._initialized = False
        if proc.stdin is not None:
            with contextlib.suppress(Exception):
                proc.stdin.close()
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except TimeoutError:
                proc.kill()
                await proc.wait()


class StreamableHTTPMCPClient(MCPTransportClient):
    """MCP Client for Streamable HTTP transport (JSON-RPC POST -> JSON or SSE response)."""

    def __init__(
        self,
        config: MCPServerConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(config)
        self._external_client = http_client is not None
        self._client = http_client or httpx.AsyncClient(timeout=config.timeout_sec)
        self._session_id: str | None = None

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        headers.update(_resolve_headers(self.config.headers_env))
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        if not self.config.url:
            raise MCPClientError(f"MCP server '{self.config.name}' missing url.")
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        try:
            await self._client.post(self.config.url, json=msg, headers=self._headers())
        except httpx.HTTPError:
            return None

    async def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.config.url:
            raise MCPClientError(f"MCP server '{self.config.name}' missing url.")
        req_id = self._next_id()
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params

        try:
            resp = await self._client.post(
                self.config.url,
                json=msg,
                headers=self._headers(),
                timeout=self.config.timeout_sec,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise MCPClientError(f"Streamable HTTP MCP error: {exc}") from exc

        if sid := resp.headers.get("mcp-session-id"):
            self._session_id = sid

        content_type = resp.headers.get("content-type", "").lower()
        if "text/event-stream" in content_type:
            return self._parse_sse_jsonrpc(resp.text, req_id)
        try:
            data = resp.json()
        except json.JSONDecodeError as exc:
            raise MCPClientError(f"Invalid JSON from Streamable HTTP MCP server: {exc}") from exc
        if not isinstance(data, dict):
            raise MCPClientError("Streamable HTTP MCP response must be a JSON object.")
        return data

    @staticmethod
    def _parse_sse_jsonrpc(body: str, req_id: int) -> dict[str, Any]:
        last_obj: dict[str, Any] | None = None
        for raw_line in body.splitlines():
            line = raw_line.strip()
            if not line.startswith("data:"):
                continue
            payload_str = line[5:].strip()
            if not payload_str or payload_str == "[DONE]":
                continue
            try:
                parsed = json.loads(payload_str)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                last_obj = parsed
                if parsed.get("id") == req_id:
                    return parsed
        if last_obj is not None:
            return last_obj
        raise MCPClientError("SSE Streamable HTTP response contained no JSON-RPC payload.")

    async def close(self) -> None:
        self._initialized = False
        if not self._external_client:
            await self._client.aclose()


class SSEMCPClient(MCPTransportClient):
    """MCP Client for legacy SSE transport (GET SSE endpoint -> POST message endpoint)."""

    def __init__(
        self,
        config: MCPServerConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(config)
        self._external_client = http_client is not None
        self._client = http_client or httpx.AsyncClient(timeout=config.timeout_sec)
        self._post_endpoint: str | None = None
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._sse_task: asyncio.Task[None] | None = None
        self._endpoint_ready = asyncio.Event()
        self._sse_error: Exception | None = None

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "text/event-stream"}
        headers.update(_resolve_headers(self.config.headers_env))
        return headers

    async def _sse_reader(self) -> None:
        current_event = "message"
        data_lines: list[str] = []
        try:
            async with self._client.stream(
                "GET",
                self.config.url,
                headers=self._headers(),
                timeout=None,
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if line == "":
                        payload_str = "\n".join(data_lines).strip()
                        data_lines.clear()
                        if payload_str:
                            if current_event == "endpoint":
                                self._post_endpoint = urljoin(self.config.url, payload_str)
                                self._endpoint_ready.set()
                            else:
                                try:
                                    parsed = json.loads(payload_str)
                                except json.JSONDecodeError:
                                    parsed = None
                                if isinstance(parsed, dict):
                                    rid = parsed.get("id")
                                    fut = (
                                        self._pending.pop(rid, None)
                                        if isinstance(rid, int)
                                        else None
                                    )
                                    if fut is not None and not fut.done():
                                        fut.set_result(parsed)
                        current_event = "message"
                        continue
                    if line.startswith("event:"):
                        current_event = line[6:].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].strip())
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._sse_error = exc
            self._endpoint_ready.set()
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(MCPClientError(f"SSE stream failed: {exc}"))
            self._pending.clear()

    async def _ensure_connected(self) -> str:
        if not self.config.url:
            raise MCPClientError(f"SSE MCP server '{self.config.name}' missing url.")
        if self._sse_task is None or self._sse_task.done():
            self._endpoint_ready.clear()
            self._sse_error = None
            self._sse_task = asyncio.create_task(self._sse_reader())
        await asyncio.wait_for(self._endpoint_ready.wait(), timeout=self.config.timeout_sec)
        if self._sse_error is not None:
            raise MCPClientError(
                f"SSE MCP connection failed: {self._sse_error}"
            ) from self._sse_error
        if not self._post_endpoint:
            raise MCPClientError("SSE MCP server did not provide a message endpoint.")
        return self._post_endpoint

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        endpoint = await self._ensure_connected()
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        headers = {"Content-Type": "application/json", **_resolve_headers(self.config.headers_env)}
        try:
            await self._client.post(endpoint, json=msg, headers=headers)
        except httpx.HTTPError:
            return None

    async def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        endpoint = await self._ensure_connected()
        req_id = self._next_id()
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[req_id] = fut

        headers = {"Content-Type": "application/json", **_resolve_headers(self.config.headers_env)}
        try:
            resp = await self._client.post(
                endpoint,
                json=msg,
                headers=headers,
                timeout=self.config.timeout_sec,
            )
            resp.raise_for_status()
            if resp.status_code == 200 and resp.content:
                try:
                    direct = resp.json()
                    if isinstance(direct, dict) and direct.get("id") == req_id:
                        self._pending.pop(req_id, None)
                        return direct
                except json.JSONDecodeError:
                    pass
            return await asyncio.wait_for(fut, timeout=self.config.timeout_sec)
        except Exception as exc:
            self._pending.pop(req_id, None)
            if isinstance(exc, MCPClientError):
                raise
            raise MCPClientError(f"SSE MCP request '{method}' failed: {exc}") from exc

    async def close(self) -> None:
        self._initialized = False
        if self._sse_task is not None and not self._sse_task.done():
            self._sse_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sse_task
        self._sse_task = None
        self._post_endpoint = None
        if not self._external_client:
            await self._client.aclose()


def create_mcp_client(
    config: MCPServerConfig,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> MCPTransportClient:
    """Instantiate the appropriate MCP transport client for `config.transport`."""
    if config.transport == "stdio":
        return StdioMCPClient(config)
    if config.transport == "streamable_http":
        return StreamableHTTPMCPClient(config, http_client=http_client)
    if config.transport == "sse":
        return SSEMCPClient(config, http_client=http_client)
    raise MCPClientError(f"Unsupported MCP transport: {config.transport!r}")
