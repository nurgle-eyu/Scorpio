"""Phase 4 tests: Lifestyle MCP example servers (web search, calendar, music together)."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

import httpx
import pytest
from examples.mcp_servers import web_search_server

from companion_core.config import MCPConfig, MCPServerConfig
from companion_core.core.types import InteractionMode, ToolCallRequest
from companion_core.mcp.bridge import StandardMCPBridge, enforce_tool_truthfulness

EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "examples" / "mcp_servers"


def test_live_fetch_uses_only_verified_address_and_original_tls_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def resolve(host: str, port: int, *, type: int) -> list[tuple]:
        assert (host, port, type) == ("example.org", 8443, socket.SOCK_STREAM)
        return [(socket.AF_INET, type, 0, "", ("8.8.8.8", port))]

    def fetch(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "8.8.8.8"
        assert request.headers["host"] == "example.org:8443"
        assert request.extensions["sni_hostname"] == "example.org"
        return httpx.Response(200, text="<p>public content</p>")

    real_client = httpx.Client

    def local_client(**kwargs: object) -> httpx.Client:
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        return real_client(transport=httpx.MockTransport(fetch), **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(web_search_server.httpx, "Client", local_client)
    assert web_search_server._live_fetch_summary("https://example.org:8443", 30) == "public content"

    def unavailable(*args: object, **kwargs: object) -> list[tuple]:
        raise socket.gaierror

    monkeypatch.setattr(socket, "getaddrinfo", unavailable)
    with pytest.raises(ValueError, match="Could not resolve"):
        web_search_server._live_fetch_summary("https://example.org:8443", 30)


@pytest.mark.asyncio
async def test_web_search_mcp_server_and_ssrf_guard() -> None:
    """Verify web_search_server.py over real stdio JSON-RPC 2.0 + SSRF blocking."""
    cfg = MCPServerConfig(
        name="web_search_example",
        transport="stdio",
        command=[sys.executable, str(EXAMPLES_DIR / "web_search_server.py"), "--offline"],
        timeout_sec=10.0,
        allow_in_writing_mode=True,
    )
    bridge = StandardMCPBridge(MCPConfig(enabled=True, servers=[cfg]))
    try:
        tools = await bridge.list_tools(InteractionMode.WRITING)
        names = {t.name for t in tools}
        assert {"web_search", "fetch_webpage_summary"}.issubset(names)

        # Read-only search works in both CHAT and WRITING without HITL confirmation
        search_res = await bridge.execute(
            ToolCallRequest(
                call_id="ws_1",
                tool_name="web_search",
                arguments={"query": "桂花乌龙茶冲泡", "max_results": 2},
            ),
            InteractionMode.CHAT,
        )
        assert search_res.status == "success"
        assert "桂花乌龙茶冲泡" in search_res.output

        # SSRF targets MUST be blocked cleanly
        for bad_url in (
            "file:///etc/passwd",
            "http://127.0.0.1:8000/healthz",
            "http://169.254.169.254/latest/meta-data/",
            "http://192.168.1.10/admin",
        ):
            blocked = await bridge.execute(
                ToolCallRequest(
                    call_id=f"ssrf_{hash(bad_url)}",
                    tool_name="fetch_webpage_summary",
                    arguments={"url": bad_url},
                ),
                InteractionMode.CHAT,
            )
            assert blocked.status == "failed"
            assert blocked.error is not None

        ok_fetch = await bridge.execute(
            ToolCallRequest(
                call_id="fetch_ok",
                tool_name="fetch_webpage_summary",
                arguments={"url": "https://example.org/notes"},
            ),
            InteractionMode.CHAT,
        )
        assert ok_fetch.status == "success"
        assert "example.org" in ok_fetch.output
    finally:
        await bridge.close()


@pytest.mark.asyncio
async def test_calendar_reminder_mcp_server_hitl_and_persistence(tmp_path: Path) -> None:
    """Verify calendar_reminder_server.py over stdio with HITL, persistence, and mode block."""
    store_file = tmp_path / "reminders.json"
    cfg = MCPServerConfig(
        name="calendar_example",
        transport="stdio",
        command=[
            sys.executable,
            str(EXAMPLES_DIR / "calendar_reminder_server.py"),
            "--store-path",
            str(store_file),
        ],
        timeout_sec=10.0,
        allow_in_writing_mode=False,
    )
    bridge = StandardMCPBridge(MCPConfig(enabled=True, servers=[cfg]))

    async def _approve(_req: ToolCallRequest) -> bool:
        return True

    async def _reject(_req: ToolCallRequest) -> bool:
        return False

    try:
        # Read-only list succeeds without HITL
        empty_list = await bridge.execute(
            ToolCallRequest(call_id="cal_0", tool_name="list_reminders", arguments={}),
            InteractionMode.CHAT,
        )
        assert empty_list.status == "success"

        # Side-effect creation rejected without confirmation
        rej = await bridge.execute(
            ToolCallRequest(
                call_id="cal_rej",
                tool_name="create_reminder",
                arguments={"title": "周三吉他课", "due_at": "2026-12-09T19:00:00+08:00"},
            ),
            InteractionMode.CHAT,
            confirm_cb=_reject,
        )
        assert rej.status == "rejected"

        # Approved creation persists to disk
        created = await bridge.execute(
            ToolCallRequest(
                call_id="cal_create",
                tool_name="create_reminder",
                arguments={"title": "周三吉他课", "due_at": "2026-12-09T19:00:00+08:00"},
            ),
            InteractionMode.CHAT,
            confirm_cb=_approve,
        )
        assert created.status == "success"
        assert "周三吉他课" in created.output
        assert store_file.exists()

        listed = await bridge.execute(
            ToolCallRequest(call_id="cal_list", tool_name="list_reminders", arguments={}),
            InteractionMode.CHAT,
        )
        assert listed.status == "success"
        assert "周三吉他课" in listed.output

        # Writing / RP mode strictly blocks calendar mutation
        blocked = await bridge.execute(
            ToolCallRequest(
                call_id="cal_writing",
                tool_name="create_reminder",
                arguments={"title": "剧情台词闹钟", "due_at": "2026-12-09T20:00:00+08:00"},
            ),
            InteractionMode.WRITING,
            confirm_cb=_approve,
        )
        assert blocked.status == "blocked_by_mode"
        assert await bridge.list_tools(InteractionMode.WRITING) == []
    finally:
        await bridge.close()


@pytest.mark.asyncio
async def test_music_together_mcp_server_g1_truthfulness_and_sync(tmp_path: Path) -> None:
    """Verify music_together_server.py playback, sync, simulated error + G1 guard, & RP block."""
    state_file = tmp_path / "music_state.json"
    cfg = MCPServerConfig(
        name="music_example",
        transport="stdio",
        command=[
            sys.executable,
            str(EXAMPLES_DIR / "music_together_server.py"),
            "--state-file",
            str(state_file),
        ],
        timeout_sec=10.0,
        allow_in_writing_mode=False,
    )
    bridge = StandardMCPBridge(MCPConfig(enabled=True, servers=[cfg]))

    async def _approve(_req: ToolCallRequest) -> bool:
        return True

    try:
        play_ok = await bridge.execute(
            ToolCallRequest(
                call_id="m_1",
                tool_name="music_play_together",
                arguments={"track": "晴天", "artist": "周杰伦", "mood_tag": "雨夜"},
            ),
            InteractionMode.CHAT,
            confirm_cb=_approve,
        )
        assert play_ok.status == "success"
        assert "周杰伦 - 晴天" in play_ok.output

        sync_ok = await bridge.execute(
            ToolCallRequest(
                call_id="m_2",
                tool_name="music_sync_progress",
                arguments={"position_sec": 75},
            ),
            InteractionMode.CHAT,
            confirm_cb=_approve,
        )
        assert sync_ok.status == "success"
        assert "75s" in sync_ok.output

        status_res = await bridge.execute(
            ToolCallRequest(call_id="m_3", tool_name="music_get_status", arguments={}),
            InteractionMode.CHAT,
        )
        assert status_res.status == "success"
        assert "75s" in status_res.output and "雨夜" in status_res.output

        # Simulated failure + G1 truthfulness enforcement
        fail_res = await bridge.execute(
            ToolCallRequest(
                call_id="m_fail",
                tool_name="music_play_together",
                arguments={"track": "晴天", "simulate_error": True},
            ),
            InteractionMode.CHAT,
            confirm_cb=_approve,
        )
        assert fail_res.status == "failed"
        safe_reply, corrected = enforce_tool_truthfulness(
            "已经为你播放《晴天》啦！", [fail_res], mode=InteractionMode.CHAT
        )
        assert corrected is True
        assert "失败" in safe_reply or "没有执行" in safe_reply

        # RP mode blocks real-life music playback
        rp_blocked = await bridge.execute(
            ToolCallRequest(
                call_id="m_rp",
                tool_name="music_play_together",
                arguments={"track": "夜曲"},
            ),
            InteractionMode.RP,
            confirm_cb=_approve,
        )
        assert rp_blocked.status == "blocked_by_mode"
    finally:
        await bridge.close()
