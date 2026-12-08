"""MCPBridge implementation enforcing mode isolation, HITL confirmation, idempotency, and G1."""

from __future__ import annotations

import logging
import re
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence

from companion_core.config import MCPConfig, MCPServerConfig
from companion_core.core.types import (
    InteractionMode,
    ToolCallRequest,
    ToolSchema,
    VerifiedToolResult,
)
from companion_core.mcp.client import MCPTransportClient, create_mcp_client

logger = logging.getLogger(__name__)

_FALSE_SUCCESS_CLAIM_RE = re.compile(
    r"(?:已经为你播放|已成功播放|正在为你播放|已帮你播放|已经帮你取消|已成功取消|"
    r"已经取消了|已经为你设置|已成功设置|操作已完成|已经执行成功|已为你打开|"
    r"successfully played|already played|alarm has been cancel|successfully executed)",
    re.IGNORECASE,
)


def enforce_tool_truthfulness(
    assistant_text: str,
    tool_results: Sequence[VerifiedToolResult],
    *,
    mode: InteractionMode = InteractionMode.CHAT,
) -> tuple[str, bool]:
    """Enforce P0 Gate G1: never allow assistant text to claim tool success without a receipt.

    Returns `(final_text, corrected)`.
    """
    external_results = [
        r for r in tool_results if r.tool_name not in ("memory_search", "lookup_raw_turns")
    ]
    failed_or_blocked = [r for r in external_results if r.status != "success"]
    succeeded = [r for r in external_results if r.status == "success"]

    claims_success = _FALSE_SUCCESS_CLAIM_RE.search(assistant_text or "") is not None

    if failed_or_blocked and (claims_success or not assistant_text.strip()):
        reasons: list[str] = []
        for res in failed_or_blocked:
            if res.status == "rejected":
                reasons.append(f"操作「{res.tool_name}」未获确认，我没有执行它。")
            elif res.status == "blocked_by_mode":
                reasons.append(
                    f"当前处于 {mode.value} 模式，已禁用现实工具「{res.tool_name}」，"
                    "未执行任何现实操作。"
                )
            else:
                detail = f"（{res.error}）" if res.error else ""
                reasons.append(f"刚才尝试调用「{res.tool_name}」失败了{detail}，并没有执行成功。")
        return " ".join(reasons), True

    if not succeeded and claims_success and mode == InteractionMode.CHAT:
        return (
            "抱歉，我刚才并没有实际收到外部工具的执行成功回执，所以不能说已经帮你操作完成了。",
            True,
        )

    return assistant_text, False


class StandardMCPBridge:
    """Implements the `MCPBridge` Protocol across multiple standard MCP servers."""

    def __init__(
        self,
        config: MCPConfig | None = None,
        *,
        clients: dict[str, tuple[MCPServerConfig, MCPTransportClient]] | None = None,
        max_idempotency_cache: int = 256,
    ) -> None:
        self.config = config or MCPConfig()
        self._servers: dict[str, tuple[MCPServerConfig, MCPTransportClient]] = {}
        self._tool_registry: dict[str, tuple[MCPServerConfig, MCPTransportClient, ToolSchema]] = {}
        self._idempotency_cache: OrderedDict[str, VerifiedToolResult] = OrderedDict()
        self._max_idempotency_cache = max_idempotency_cache

        if clients:
            for name, pair in clients.items():
                self._servers[name] = pair
        else:
            for srv in self.config.servers:
                if srv.enabled:
                    self._servers[srv.name] = (srv, create_mcp_client(srv))

    def register_client(
        self, server_config: MCPServerConfig, client: MCPTransportClient
    ) -> None:
        """Register a configured MCP transport client dynamically."""
        self._servers[server_config.name] = (server_config, client)

    async def refresh_tools(self) -> list[ToolSchema]:
        """Discover tools from all enabled MCP servers."""
        if not self.config.enabled:
            return []
        self._tool_registry.clear()
        discovered: list[ToolSchema] = []
        for srv_name, (srv_cfg, client) in self._servers.items():
            if not srv_cfg.enabled:
                continue
            try:
                tools = await client.list_tools()
            except Exception as exc:
                logger.warning("Failed to list tools from MCP server '%s': %s", srv_name, exc)
                continue
            for schema in tools:
                self._tool_registry[schema.name] = (srv_cfg, client, schema)
                discovered.append(schema)
        return discovered

    async def list_tools(self, mode: InteractionMode) -> list[ToolSchema]:
        """List MCP tools available in `mode` (writing/RP disables real-life tools by default)."""
        if not self.config.enabled or not self._servers:
            return []
        if not self._tool_registry:
            await self.refresh_tools()

        allowed: list[ToolSchema] = []
        for srv_cfg, _client, schema in self._tool_registry.values():
            if not srv_cfg.enabled:
                continue
            if (
                mode in (InteractionMode.WRITING, InteractionMode.RP)
                and not srv_cfg.allow_in_writing_mode
            ):
                continue
            allowed.append(schema)
        return allowed

    def _remember_result(self, result: VerifiedToolResult) -> VerifiedToolResult:
        self._idempotency_cache[result.call_id] = result
        self._idempotency_cache.move_to_end(result.call_id)
        while len(self._idempotency_cache) > self._max_idempotency_cache:
            self._idempotency_cache.popitem(last=False)
        return result

    @staticmethod
    def _disabled_tool_result(call: ToolCallRequest) -> VerifiedToolResult:
        return VerifiedToolResult(
            call_id=call.call_id,
            tool_name=call.tool_name,
            status="failed",
            error="MCP tool is disabled in configuration.",
        )

    async def execute(
        self,
        call: ToolCallRequest,
        mode: InteractionMode,
        confirm_cb: Callable[[ToolCallRequest], Awaitable[bool]] | None = None,
    ) -> VerifiedToolResult:
        """Execute a tool call with idempotency, mode isolation, HITL, and G1 receipt."""
        if not self.config.enabled:
            return VerifiedToolResult(
                call_id=call.call_id,
                tool_name=call.tool_name,
                status="failed",
                error="MCP bridge is disabled in configuration.",
            )

        if call.tool_name not in self._tool_registry:
            await self.refresh_tools()

        entry = self._tool_registry.get(call.tool_name)
        if entry is None:
            # Even if unknown, in writing/RP mode block real-life tool execution cleanly
            if mode in (InteractionMode.WRITING, InteractionMode.RP):
                return self._remember_result(
                    VerifiedToolResult(
                        call_id=call.call_id,
                        tool_name=call.tool_name,
                        status="blocked_by_mode",
                        error=f"Tool '{call.tool_name}' is blocked in {mode.value} mode.",
                    )
                )
            return self._remember_result(
                VerifiedToolResult(
                    call_id=call.call_id,
                    tool_name=call.tool_name,
                    status="failed",
                    error=f"Unknown MCP tool: '{call.tool_name}'.",
                )
            )

        srv_cfg, client, schema = entry
        if not srv_cfg.enabled:
            return self._disabled_tool_result(call)

        # Mode isolation: writing/RP disables real-life tools by default
        if (
            mode in (InteractionMode.WRITING, InteractionMode.RP)
            and not srv_cfg.allow_in_writing_mode
        ):
            return VerifiedToolResult(
                call_id=call.call_id,
                tool_name=call.tool_name,
                status="blocked_by_mode",
                error=f"Real-life MCP tool '{call.tool_name}' is disabled in {mode.value} mode.",
            )

        if call.call_id in self._idempotency_cache:
            return self._idempotency_cache[call.call_id]

        # HITL confirmation for side-effect operations
        if schema.has_side_effects:
            approved = False
            if confirm_cb is not None:
                try:
                    approved = bool(await confirm_cb(call))
                except Exception as exc:
                    logger.warning("HITL confirm_cb failed for '%s': %s", call.tool_name, exc)
                    approved = False
            if not approved:
                return self._remember_result(
                    VerifiedToolResult(
                        call_id=call.call_id,
                        tool_name=call.tool_name,
                        status="rejected",
                        error=(
                            f"Side-effect tool '{call.tool_name}' was rejected or unconfirmed."
                        ),
                    )
                )

        # The configuration may change while awaiting approval.
        if not self.config.enabled or not srv_cfg.enabled:
            return self._disabled_tool_result(call)
        # Real execution against MCP server
        try:
            ok, output, error = await client.call_tool(call.tool_name, call.arguments)
        except Exception as exc:
            return self._remember_result(
                VerifiedToolResult(
                    call_id=call.call_id,
                    tool_name=call.tool_name,
                    status="failed",
                    error=f"MCP transport error: {exc}",
                )
            )

        if ok:
            return self._remember_result(
                VerifiedToolResult(
                    call_id=call.call_id,
                    tool_name=call.tool_name,
                    status="success",
                    output=output,
                )
            )
        return self._remember_result(
            VerifiedToolResult(
                call_id=call.call_id,
                tool_name=call.tool_name,
                status="failed",
                output=output,
                error=error or "MCP tool execution failed.",
            )
        )

    async def close(self) -> None:
        for _srv_cfg, client in self._servers.values():
            await client.close()
