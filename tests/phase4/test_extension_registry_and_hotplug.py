"""Phase 4 tests: Hot-pluggable ExtensionRegistry & zero-error kernel with all plugins disabled."""

from __future__ import annotations

from pathlib import Path

import pytest

from companion_core.config import AppConfig, MCPConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.pipeline import CompanionPipeline
from companion_core.core.state_manager import LocalStateManager
from companion_core.core.types import CoalescedTurn, InteractionMode, ToolCallRequest
from companion_core.extensions.config import ExtensionDisabledError, ExtensionsConfig
from companion_core.extensions.memory_adapters import (
    InMemoryMem0Transport,
    Mem0BackendAdapter,
)
from companion_core.extensions.registry import ExtensionRegistry
from companion_core.llm.mock_router import MockModelRouter
from companion_core.mcp.bridge import StandardMCPBridge
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine
from companion_core.server.app import create_app


@pytest.mark.asyncio
async def test_all_plugins_disabled_by_default_and_kernel_runs_zero_errors(
    tmp_path: Path,
) -> None:
    """Exit Gate: every plugin defaults disabled and core kernel runs cleanly with zero plugins."""
    registry = ExtensionRegistry(ExtensionsConfig())
    descriptors = registry.list_plugins()
    assert len(descriptors) >= 12
    assert all(not d.enabled for d in descriptors)

    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock(cfg.timezone)
    bundle = SoulBundleManager(cfg.data_dir, cfg.global_dir)
    bundle.init_companion("linwan", display_name="林晚")

    backend = registry.build_memory_backend(cfg, bundle, clock=clock)
    assert isinstance(backend, LocalMemoryEngine)

    dispatcher = registry.build_channel_dispatcher()
    assert dispatcher.list_adapters() == {}

    assert registry.build_mcp_server_configs() == []

    state_mgr = LocalStateManager(cfg, backend, bundle_manager=bundle, clock=clock)
    scheduler = registry.build_proactive_scheduler(
        bundle_manager=bundle, state_manager=state_mgr, clock=clock
    )
    assert scheduler.enabled is False
    assert (await scheduler.tick_once()).status == "disabled"

    pipeline = CompanionPipeline(cfg, backend, state_mgr, MockModelRouter(), clock=clock)
    assert registry.attach_to_pipeline(pipeline) is None
    assert pipeline.middlewares == []

    ctx = await pipeline.process_turn(
        CoalescedTurn(
            turn_id="core_only_1",
            companion_id="linwan",
            session_id="s1",
            scope="character",
            mode=InteractionMode.CHAT,
            merged_content="你好呀，今晚忙完啦",
            raw_msg_ids=["m1"],
            current_time=clock.now("linwan"),
            elapsed_since_last_sec=0.0,
        )
    )
    assert ctx.raw_assistant_text
    assert "multimodal_events" not in ctx.metadata

    # FastAPI core app also starts cleanly with zero plugins
    app = create_app(cfg, model_router=MockModelRouter())
    assert app.state.runtime is not None


@pytest.mark.asyncio
async def test_hotplug_individual_plugin_toggles(tmp_path: Path) -> None:
    """Verify every plugin category can be toggled on and off dynamically without side effects."""
    registry = ExtensionRegistry()
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    clock = VirtualClock(cfg.timezone)
    bundle = SoulBundleManager(cfg.data_dir, cfg.global_dir)
    bundle.init_companion("linwan", display_name="林晚")
    memory = LocalMemoryEngine(cfg, bundle_manager=bundle, clock=clock)
    state_mgr = LocalStateManager(cfg, memory, bundle_manager=bundle, clock=clock)
    pipeline = CompanionPipeline(cfg, memory, state_mgr, MockModelRouter(), clock=clock)

    # Toggle individual plugins on selectively
    registry.set_plugin_enabled("channel.telegram", True)
    registry.set_plugin_enabled("mcp.music_together", True)
    registry.set_plugin_enabled("multimodal.tts_chunking", True)
    registry.set_plugin_enabled("multimodal.live2d", True)
    registry.set_plugin_enabled("memory.mem0", True)

    assert registry.is_enabled("channel.telegram") is True
    assert registry.is_enabled("channel.onebot") is False
    assert registry.is_enabled("proactive.scheduler") is False

    dispatcher = registry.build_channel_dispatcher()
    assert set(dispatcher.list_adapters().keys()) == {"telegram"}

    mcp_cfgs = registry.build_mcp_server_configs(offline_search=True)
    assert [m.name for m in mcp_cfgs] == ["example_music_together"]

    # Also verify enabling all 3 example MCP servers wires cleanly into StandardMCPBridge
    registry.set_plugin_enabled("mcp.web_search", True)
    registry.set_plugin_enabled("mcp.calendar_reminder", True)
    all_mcp_cfgs = registry.build_mcp_server_configs(offline_search=True)
    assert len(all_mcp_cfgs) == 3

    bridge = StandardMCPBridge(MCPConfig(enabled=True, servers=all_mcp_cfgs))
    try:
        discovered = await bridge.list_tools(InteractionMode.CHAT)
        tool_names = {t.name for t in discovered}
        assert {"web_search", "list_reminders", "music_get_status"}.issubset(tool_names)
        search = ToolCallRequest(
            call_id="search",
            tool_name="web_search",
            arguments={"query": "乌龙茶"},
        )
        assert (await bridge.execute(search, InteractionMode.CHAT)).status == "success"
        registry.set_plugin_enabled("mcp.web_search", False)
        assert "web_search" not in {t.name for t in await bridge.list_tools(InteractionMode.CHAT)}
        assert (await bridge.execute(search, InteractionMode.CHAT)).status == "failed"
        registry.set_plugin_enabled("mcp.web_search", True)
        assert "web_search" in {t.name for t in await bridge.list_tools(InteractionMode.CHAT)}
    finally:
        await bridge.close()

    ext_mem = registry.build_memory_backend(
        cfg, bundle, clock=clock, mem0_transport=InMemoryMem0Transport()
    )
    assert isinstance(ext_mem, Mem0BackendAdapter)
    registry.set_plugin_enabled("proactive.scheduler", True)
    scheduler = registry.build_proactive_scheduler(
        bundle_manager=bundle, state_manager=state_mgr, clock=clock
    )
    await scheduler.start()

    mw = registry.attach_to_pipeline(pipeline)
    assert mw is not None and mw in pipeline.middlewares

    ctx_on = await pipeline.process_turn(
        CoalescedTurn(
            turn_id="hp_1",
            companion_id="linwan",
            session_id="s1",
            scope="character",
            mode=InteractionMode.CHAT,
            merged_content="测试热插拔开启多模态。",
            raw_msg_ids=["m1"],
            current_time=clock.now("linwan"),
            elapsed_since_last_sec=0.0,
        )
    )
    assert "multimodal_events" in ctx_on.metadata

    # Disable all plugins dynamically and detach cleanly
    registry.disable_all()
    assert not scheduler.enabled
    assert (await scheduler.tick_once()).status == "disabled"
    await scheduler.stop()
    with pytest.raises(ExtensionDisabledError):
        await dispatcher.dispatch_webhook("telegram", {})
    with pytest.raises(ExtensionDisabledError):
        await ext_mem.retrieve_cold("linwan", "乌龙茶")
    await dispatcher.close()
    await ext_mem.close()
    registry.detach_from_pipeline(pipeline)
    assert all(not p.enabled for p in registry.list_plugins())
    assert pipeline.middlewares == []

    fallback_mem = registry.build_memory_backend(cfg, bundle, clock=clock)
    assert isinstance(fallback_mem, LocalMemoryEngine)

    ctx_off = await pipeline.process_turn(
        CoalescedTurn(
            turn_id="hp_2",
            companion_id="linwan",
            session_id="s1",
            scope="character",
            mode=InteractionMode.CHAT,
            merged_content="插件全部关闭后核心依旧正常工作。",
            raw_msg_ids=["m2"],
            current_time=clock.now("linwan"),
            elapsed_since_last_sec=5.0,
        )
    )
    assert ctx_off.raw_assistant_text
    assert "multimodal_events" not in ctx_off.metadata

    with pytest.raises(KeyError):
        registry.set_plugin_enabled("nonexistent.plugin", True)
