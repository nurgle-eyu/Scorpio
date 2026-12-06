"""Phase 2 tests: real stdio / Streamable HTTP / SSE MCP Client + Bridge + G1 three-path E2E."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from companion_core.config import AppConfig, MCPConfig, MCPServerConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.pipeline import CompanionPipeline
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import (
    CoalescedTurn,
    InteractionMode,
    LLMStreamEvent,
    ToolCallRequest,
)
from companion_core.llm.mock_router import MockModelRouter
from companion_core.mcp.bridge import StandardMCPBridge
from companion_core.mcp.client import SSEMCPClient, StreamableHTTPMCPClient
from companion_core.mcp.sample_server import handle_jsonrpc_request
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine


async def test_stdio_sample_mcp_server_three_paths_and_mode_isolation() -> None:
    """Real subprocess stdio MCP Server: success, rejected HITL, failed error, mode block."""
    server_cfg = MCPServerConfig(
        name="sample_local",
        transport="stdio",
        command=[sys.executable, "-m", "companion_core.mcp.sample_server"],
        timeout_sec=10.0,
        allow_in_writing_mode=False,
    )
    bridge = StandardMCPBridge(MCPConfig(enabled=True, servers=[server_cfg]))
    try:
        # 1. Tool discovery in CHAT mode vs WRITING/RP mode
        chat_tools = await bridge.list_tools(InteractionMode.CHAT)
        tool_names = {t.name for t in chat_tools}
        assert {"get_current_time", "play_music", "cancel_alarm"}.issubset(tool_names)

        # Writing / RP modes MUST hide real-life tools
        assert await bridge.list_tools(InteractionMode.WRITING) == []
        assert await bridge.list_tools(InteractionMode.RP) == []

        # 2. Normal read-only execution (no HITL required)
        res_time = await bridge.execute(
            ToolCallRequest(
                call_id="call_time_1",
                tool_name="get_current_time",
                arguments={"timezone": "Asia/Shanghai"},
            ),
            InteractionMode.CHAT,
        )
        assert res_time.status == "success"
        assert "Asia/Shanghai" in res_time.output

        # 3. Normal side-effect execution with HITL approval
        confirm_log: list[str] = []

        async def _approve(req: ToolCallRequest) -> bool:
            confirm_log.append(req.call_id)
            return True

        res_ok = await bridge.execute(
            ToolCallRequest(
                call_id="call_music_ok",
                tool_name="play_music",
                arguments={"track": "晴天", "artist": "周杰伦"},
            ),
            InteractionMode.CHAT,
            confirm_cb=_approve,
        )
        assert res_ok.status == "success"
        assert "周杰伦 - 晴天" in res_ok.output
        assert confirm_log == ["call_music_ok"]

        # Idempotency: re-submitting same call_id returns cached receipt without re-invoking HITL
        res_ok_dup = await bridge.execute(
            ToolCallRequest(
                call_id="call_music_ok",
                tool_name="play_music",
                arguments={"track": "晴天", "artist": "周杰伦"},
            ),
            InteractionMode.CHAT,
            confirm_cb=_approve,
        )
        assert res_ok_dup.status == "success"
        assert confirm_log == ["call_music_ok"]

        # 4. Rejected HITL confirmation -> NEVER executes tool
        async def _reject(_req: ToolCallRequest) -> bool:
            return False

        res_rej = await bridge.execute(
            ToolCallRequest(
                call_id="call_music_reject",
                tool_name="play_music",
                arguments={"track": "夜曲"},
            ),
            InteractionMode.CHAT,
            confirm_cb=_reject,
        )
        assert res_rej.status == "rejected"

        # 5. Execution failure path (tool returns isError=true)
        res_fail = await bridge.execute(
            ToolCallRequest(
                call_id="call_music_fail",
                tool_name="play_music",
                arguments={"track": "晴天", "simulate_error": True},
            ),
            InteractionMode.CHAT,
            confirm_cb=_approve,
        )
        assert res_fail.status == "failed"
        assert res_fail.error is not None

        # 6. Writing mode blocks real-life tool execution even if called directly
        res_blocked = await bridge.execute(
            ToolCallRequest(
                call_id="call_alarm_writing",
                tool_name="cancel_alarm",
                arguments={"label": "07:00"},
            ),
            InteractionMode.WRITING,
            confirm_cb=_approve,
        )
        assert res_blocked.status == "blocked_by_mode"
    finally:
        await bridge.close()


async def test_streamable_http_and_sse_mcp_clients() -> None:
    """Verify Streamable HTTP (JSON & SSE responses) and legacy SSE MCP transport clients."""
    mcp_app = FastAPI()
    sse_state: dict[str, asyncio.Queue[dict[str, Any]]] = {}

    def _get_queue() -> asyncio.Queue[dict[str, Any]]:
        q = sse_state.get("q")
        if q is None:
            q = asyncio.Queue()
            sse_state["q"] = q
        return q

    @mcp_app.post("/mcp")
    async def streamable_endpoint(request: Request) -> Any:
        msg = await request.json()
        resp = handle_jsonrpc_request(msg)
        if resp is None:
            return JSONResponse({"ok": True}, status_code=202)
        # Return SSE formatted response when testing tools/call, JSON otherwise
        if msg.get("method") == "tools/call":
            body = f"event: message\ndata: {json.dumps(resp, ensure_ascii=False)}\n\n"
            return StreamingResponse(
                iter([body]),
                media_type="text/event-stream",
                headers={"Mcp-Session-Id": "sess-test-1"},
            )
        return JSONResponse(resp, headers={"Mcp-Session-Id": "sess-test-1"})

    @mcp_app.get("/sse")
    async def sse_endpoint() -> StreamingResponse:
        q = _get_queue()

        async def _gen() -> AsyncIterator[str]:
            yield "event: endpoint\ndata: /sse/messages\n\n"
            while True:
                item = await q.get()
                yield f"event: message\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"

        return StreamingResponse(_gen(), media_type="text/event-stream")

    @mcp_app.post("/sse/messages")
    async def sse_messages(request: Request) -> JSONResponse:
        msg = await request.json()
        resp = handle_jsonrpc_request(msg)
        if resp is not None:
            await _get_queue().put(resp)
        return JSONResponse({"accepted": True}, status_code=202)

    # Run real local loopback uvicorn server so SSE streams chunks incrementally over TCP
    uv_cfg = uvicorn.Config(mcp_app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(uv_cfg)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    bound_port: int | None = None
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if server.started and server.servers and server.servers[0].sockets:
            bound_port = server.servers[0].sockets[0].getsockname()[1]
            break
        await asyncio.sleep(0.05)
    assert bound_port is not None

    base_url = f"http://127.0.0.1:{bound_port}"
    try:
        async with httpx.AsyncClient() as http_client:
            # Test Streamable HTTP transport
            http_cfg = MCPServerConfig(
                name="http_srv",
                transport="streamable_http",
                url=f"{base_url}/mcp",
                timeout_sec=5.0,
            )
            http_mcp = StreamableHTTPMCPClient(http_cfg, http_client=http_client)
            tools = await http_mcp.list_tools()
            assert any(t.name == "play_music" for t in tools)
            ok, out, err = await http_mcp.call_tool("play_music", {"track": "稻香"})
            assert ok is True and err is None and "稻香" in out
            await http_mcp.close()

            # Test legacy SSE transport
            sse_cfg = MCPServerConfig(
                name="sse_srv",
                transport="sse",
                url=f"{base_url}/sse",
                timeout_sec=5.0,
            )
            sse_mcp = SSEMCPClient(sse_cfg, http_client=http_client)
            sse_tools = await sse_mcp.list_tools()
            assert any(t.name == "get_current_time" for t in sse_tools)
            ok2, out2, err2 = await sse_mcp.call_tool("play_music", {"track": "__FAIL__"})
            assert ok2 is False and err2 is not None
            await sse_mcp.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


class _ScriptedToolRouter(MockModelRouter):
    def __init__(self, call: ToolCallRequest, second_reply: str) -> None:
        super().__init__()
        self._call = call
        self._reply = second_reply
        self._called = False

    async def stream_chat(self, slot, bundle, tools=None):  # type: ignore[override]
        if not self._called:
            self._called = True
            yield LLMStreamEvent(event_type="tool_call", tool_call=self._call)
            yield LLMStreamEvent(event_type="done", finish_reason="tool_calls")
            return
        yield LLMStreamEvent(event_type="delta", delta=self._reply)
        yield LLMStreamEvent(event_type="done", finish_reason="stop")


async def test_pipeline_with_stdio_mcp_enforces_g1_on_rejection_and_failure(
    tmp_path: Path,
) -> None:
    """End-to-end CompanionPipeline + real stdio MCP server verifying HITL rejection & G1."""
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock(
        "Asia/Shanghai",
        fixed_time=datetime(2026, 12, 6, 14, 0, tzinfo=timezone(timedelta(hours=8))),
    )
    bundle = SoulBundleManager(cfg.data_dir, cfg.global_dir)
    bundle.init_companion("luna")
    memory = LocalMemoryEngine(cfg, bundle_manager=bundle, clock=clock)
    state_mgr = LocalStateManager(cfg, memory, bundle_manager=bundle, clock=clock)

    server_cfg = MCPServerConfig(
        name="sample_local",
        transport="stdio",
        command=[sys.executable, "-m", "companion_core.mcp.sample_server"],
    )
    bridge = StandardMCPBridge(MCPConfig(enabled=True, servers=[server_cfg]))
    try:
        # Path A: HITL rejects play_music, LLM hallucinates success -> G1 overrides!
        router_rej = _ScriptedToolRouter(
            ToolCallRequest(call_id="p_rej", tool_name="play_music", arguments={"track": "晴天"}),
            "已经为你播放晴天啦，好好听吧！",
        )
        pipe_rej = CompanionPipeline(
            cfg, memory, state_mgr, router_rej, clock=clock, mcp_bridge=bridge
        )

        async def _deny(_req: ToolCallRequest) -> bool:
            return False

        ctx_rej = await pipe_rej.process_turn(
            CoalescedTurn(
                turn_id="t_rej",
                companion_id="luna",
                session_id="s1",
                scope="character",
                mode=InteractionMode.CHAT,
                merged_content="帮我放一首晴天",
                raw_msg_ids=["m1"],
                current_time=clock.now("luna"),
            ),
            confirm_cb=_deny,
        )
        assert ctx_rej.tool_results[0].status == "rejected"
        assert "已经为你播放" not in ctx_rej.raw_assistant_text
        assert "未获确认" in ctx_rej.raw_assistant_text

        # Path B: HITL approves, tool succeeds -> honest reply preserved
        router_ok = _ScriptedToolRouter(
            ToolCallRequest(call_id="p_ok", tool_name="play_music", arguments={"track": "晴天"}),
            "已经为你播放晴天啦！",
        )
        pipe_ok = CompanionPipeline(
            cfg, memory, state_mgr, router_ok, clock=clock, mcp_bridge=bridge
        )

        async def _allow(_req: ToolCallRequest) -> bool:
            return True

        ctx_ok = await pipe_ok.process_turn(
            CoalescedTurn(
                turn_id="t_ok",
                companion_id="luna",
                session_id="s1",
                scope="character",
                mode=InteractionMode.CHAT,
                merged_content="帮我放一首晴天",
                raw_msg_ids=["m2"],
                current_time=clock.now("luna"),
            ),
            confirm_cb=_allow,
        )
        assert ctx_ok.tool_results[0].status == "success"
        assert "已经为你播放晴天啦" in ctx_ok.raw_assistant_text
    finally:
        await bridge.close()
