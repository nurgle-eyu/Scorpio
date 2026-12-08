"""Hot-pluggable Phase 4 ExtensionRegistry with independent per-plugin toggles."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Literal
from weakref import WeakSet, ref

from pydantic import BaseModel

from companion_core.config import AppConfig, MCPServerConfig
from companion_core.core.clock import VirtualClock
from companion_core.core.pipeline import CompanionPipeline
from companion_core.core.protocols import MemoryBackend, ModelRouter
from companion_core.core.state_manager import LocalStateManager
from companion_core.extensions.channels.base import ChannelAdapter, ChannelDispatcher
from companion_core.extensions.channels.discord import DiscordAdapter
from companion_core.extensions.channels.onebot import OneBotV11Adapter
from companion_core.extensions.channels.telegram import TelegramAdapter
from companion_core.extensions.channels.wecom import WeComWebhookAdapter
from companion_core.extensions.config import ExtensionsConfig
from companion_core.extensions.memory_adapters import (
    LettaBackendAdapter,
    LettaTransport,
    Mem0BackendAdapter,
    Mem0Transport,
)
from companion_core.extensions.multimodal import MultimodalBridgeMiddleware
from companion_core.extensions.proactive import ProactiveDispatchCallback, ProactiveTriggerScheduler
from companion_core.memory.bundle import SoulBundleManager
from companion_core.memory.engine import LocalMemoryEngine

_CHANNEL_ADAPTERS: dict[str, type[ChannelAdapter]] = {
    "onebot": OneBotV11Adapter,
    "telegram": TelegramAdapter,
    "discord": DiscordAdapter,
    "wecom": WeComWebhookAdapter,
}


class PluginDescriptor(BaseModel):
    """Runtime status metadata for one hot-pluggable Phase 4 plugin."""

    name: str
    category: Literal["channel", "memory", "mcp_example", "multimodal", "proactive"]
    enabled: bool
    description: str


class ExtensionRegistry:
    """Coordinates all optional Phase 4 plugins with independent enable/disable switches.

    When disabled (the default), zero plugins attach to the v0.1 core kernel.
    """

    def __init__(self, config: ExtensionsConfig | None = None) -> None:
        self.config = config or ExtensionsConfig()
        self._multimodal_middleware: MultimodalBridgeMiddleware | None = None
        self._dispatchers: WeakSet[ChannelDispatcher] = WeakSet()
        self._memory_backends: WeakSet[Mem0BackendAdapter | LettaBackendAdapter] = WeakSet()
        self._schedulers: WeakSet[ProactiveTriggerScheduler] = WeakSet()
        self._mcp_configs: list[tuple[str, ref[MCPServerConfig]]] = []

    def is_enabled(self, plugin_name: str) -> bool:
        """Return effective enabled state for an individual plugin."""
        if not self.config.enabled:
            return False
        mapping: dict[str, bool] = {
            "channel.onebot": self.config.channels.onebot.enabled,
            "channel.telegram": self.config.channels.telegram.enabled,
            "channel.discord": self.config.channels.discord.enabled,
            "channel.wecom": self.config.channels.wecom.enabled,
            "memory.mem0": (
                self.config.external_memory.mem0_enabled
                and self.config.external_memory.provider == "mem0"
            ),
            "memory.letta": (
                self.config.external_memory.letta_enabled
                and self.config.external_memory.provider == "letta"
            ),
            "mcp.web_search": self.config.mcp_examples.web_search_enabled,
            "mcp.calendar_reminder": self.config.mcp_examples.calendar_reminder_enabled,
            "mcp.music_together": self.config.mcp_examples.music_together_enabled,
            "multimodal.tts_chunking": self.config.multimodal.tts_chunking_enabled,
            "multimodal.live2d": self.config.multimodal.live2d_enabled,
            "proactive.scheduler": self.config.proactive.enabled,
        }
        return mapping.get(plugin_name, False)

    def set_plugin_enabled(self, plugin_name: str, enabled: bool) -> None:
        """Hot-toggle an individual plugin (auto-enables master switch when turning one on)."""
        if plugin_name == "channel.onebot":
            self.config.channels.onebot.enabled = enabled
        elif plugin_name == "channel.telegram":
            self.config.channels.telegram.enabled = enabled
        elif plugin_name == "channel.discord":
            self.config.channels.discord.enabled = enabled
        elif plugin_name == "channel.wecom":
            self.config.channels.wecom.enabled = enabled
        elif plugin_name == "memory.mem0":
            self.config.external_memory.mem0_enabled = enabled
            if enabled:
                self.config.external_memory.provider = "mem0"
            elif self.config.external_memory.provider == "mem0":
                self.config.external_memory.provider = "local"
        elif plugin_name == "memory.letta":
            self.config.external_memory.letta_enabled = enabled
            if enabled:
                self.config.external_memory.provider = "letta"
            elif self.config.external_memory.provider == "letta":
                self.config.external_memory.provider = "local"
        elif plugin_name == "mcp.web_search":
            self.config.mcp_examples.web_search_enabled = enabled
        elif plugin_name == "mcp.calendar_reminder":
            self.config.mcp_examples.calendar_reminder_enabled = enabled
        elif plugin_name == "mcp.music_together":
            self.config.mcp_examples.music_together_enabled = enabled
        elif plugin_name == "multimodal.tts_chunking":
            self.config.multimodal.tts_chunking_enabled = enabled
        elif plugin_name == "multimodal.live2d":
            self.config.multimodal.live2d_enabled = enabled
        elif plugin_name == "proactive.scheduler":
            self.config.proactive.enabled = enabled
        else:
            raise KeyError(f"Unknown Phase 4 plugin: {plugin_name!r}")

        if enabled:
            self.config.enabled = True
        self._sync_live_plugins()

    def _sync_live_plugins(self) -> None:
        if self._multimodal_middleware is not None:
            self._multimodal_middleware.sync_config(self.config.multimodal)
        for dispatcher in self._dispatchers:
            self._sync_channel_dispatcher(dispatcher)
        for backend in self._memory_backends:
            backend.enabled = self.is_enabled(f"memory.{backend.adapter_name}")
        for scheduler in self._schedulers:
            scheduler.set_enabled(self.is_enabled("proactive.scheduler"))
        active_configs: list[tuple[str, ref[MCPServerConfig]]] = []
        for name, config_ref in self._mcp_configs:
            config = config_ref()
            if config is not None:
                config.enabled = self.is_enabled(name)
                active_configs.append((name, config_ref))
        self._mcp_configs = active_configs

    def disable_all(self) -> None:
        """Disable master extension switch and every individual plugin cleanly."""
        self.config.enabled = False
        for name in (
            "channel.onebot",
            "channel.telegram",
            "channel.discord",
            "channel.wecom",
            "memory.mem0",
            "memory.letta",
            "mcp.web_search",
            "mcp.calendar_reminder",
            "mcp.music_together",
            "multimodal.tts_chunking",
            "multimodal.live2d",
            "proactive.scheduler",
        ):
            self.set_plugin_enabled(name, False)

    def list_plugins(self) -> list[PluginDescriptor]:
        specs: list[
            tuple[
                str,
                Literal["channel", "memory", "mcp_example", "multimodal", "proactive"],
                str,
            ]
        ] = [
            ("channel.onebot", "channel", "OneBot v11 (QQ / NapCat / Lagrange) adapter"),
            ("channel.telegram", "channel", "Official Telegram Bot API adapter"),
            ("channel.discord", "channel", "Official Discord Bot / Interaction adapter"),
            ("channel.wecom", "channel", "Compliant Enterprise WeChat (WeCom) webhook adapter"),
            ("memory.mem0", "memory", "Optional Mem0 external MemoryBackend adapter"),
            ("memory.letta", "memory", "Optional Letta external MemoryBackend adapter"),
            ("mcp.web_search", "mcp_example", "Example Web Search & safe fetch MCP Server"),
            ("mcp.calendar_reminder", "mcp_example", "Example Calendar & Reminder MCP Server"),
            ("mcp.music_together", "mcp_example", "Example Listen-Together Music MCP Server"),
            ("multimodal.tts_chunking", "multimodal", "Streaming TTS sentence chunker"),
            ("multimodal.live2d", "multimodal", "Live2D & Open-LLM-VTuber emotion bridge"),
            (
                "proactive.scheduler",
                "proactive",
                "Offline proactive check-in scheduler (default off)",
            ),
        ]
        return [
            PluginDescriptor(
                name=name,
                category=cat,
                enabled=self.is_enabled(name),
                description=desc,
            )
            for name, cat, desc in specs
        ]

    def attach_to_pipeline(
        self,
        pipeline: CompanionPipeline,
        *,
        sinks: tuple[Any, ...] = (),
    ) -> MultimodalBridgeMiddleware | None:
        """Attach multimodal bridge middleware only if TTS/Live2D plugins are enabled."""
        tts_on = self.is_enabled("multimodal.tts_chunking")
        l2d_on = self.is_enabled("multimodal.live2d")
        if not (tts_on or l2d_on):
            self.detach_from_pipeline(pipeline)
            return None

        if self._multimodal_middleware is None:
            self._multimodal_middleware = MultimodalBridgeMiddleware(
                self.config.multimodal, sinks=sinks
            )
        else:
            self._multimodal_middleware.sync_config(self.config.multimodal)
        if self._multimodal_middleware not in pipeline.middlewares:
            pipeline.add_middleware(self._multimodal_middleware)
        return self._multimodal_middleware

    def detach_from_pipeline(self, pipeline: CompanionPipeline) -> None:
        """Hot-unplug multimodal middleware from a running CompanionPipeline."""
        if self._multimodal_middleware is None:
            return
        pipeline.middlewares = [
            mw for mw in pipeline.middlewares if mw is not self._multimodal_middleware
        ]

    def build_channel_dispatcher(self, *, runtime: Any | None = None) -> ChannelDispatcher:
        """Instantiate a ChannelDispatcher containing ONLY enabled IM adapters."""
        dispatcher = ChannelDispatcher(runtime=runtime)
        self._sync_channel_dispatcher(dispatcher)
        self._dispatchers.add(dispatcher)
        return dispatcher

    def _sync_channel_dispatcher(self, dispatcher: ChannelDispatcher) -> None:
        for name, adapter_type in _CHANNEL_ADAPTERS.items():
            enabled = self.is_enabled(f"channel.{name}")
            adapter = dispatcher.get(name)
            if adapter is not None:
                adapter.enabled = enabled
            elif enabled:
                dispatcher.register(adapter_type(getattr(self.config.channels, name)))

    def build_memory_backend(
        self,
        app_config: AppConfig,
        bundle_manager: SoulBundleManager,
        *,
        clock: VirtualClock | None = None,
        model_router: ModelRouter | None = None,
        mem0_transport: Mem0Transport | None = None,
        letta_transport: LettaTransport | None = None,
    ) -> MemoryBackend:
        """Return configured external MemoryBackend if enabled, else v0.1 LocalMemoryEngine."""
        backend: Mem0BackendAdapter | LettaBackendAdapter
        if self.is_enabled("memory.mem0"):
            backend = Mem0BackendAdapter(
                bundle_manager,
                config=self.config.external_memory,
                transport=mem0_transport,
                enabled=True,
                memory_config=app_config.memory,
                anti_junk_config=app_config.anti_junk,
                clock=clock,
            )
        elif self.is_enabled("memory.letta"):
            backend = LettaBackendAdapter(
                bundle_manager,
                config=self.config.external_memory,
                transport=letta_transport,
                enabled=True,
                memory_config=app_config.memory,
                anti_junk_config=app_config.anti_junk,
                clock=clock,
            )
        else:
            return LocalMemoryEngine(
                app_config,
                bundle_manager=bundle_manager,
                clock=clock,
                model_router=model_router,
            )
        self._memory_backends.add(backend)
        return backend

    def build_proactive_scheduler(
        self,
        *,
        bundle_manager: SoulBundleManager,
        state_manager: LocalStateManager,
        clock: VirtualClock | None = None,
        dispatch_cb: ProactiveDispatchCallback | None = None,
    ) -> ProactiveTriggerScheduler:
        """Build ProactiveTriggerScheduler honoring master + plugin enable switches."""
        eff_cfg = self.config.proactive.model_copy(
            update={"enabled": self.is_enabled("proactive.scheduler")}
        )
        scheduler = ProactiveTriggerScheduler(
            eff_cfg,
            bundle_manager=bundle_manager,
            state_manager=state_manager,
            clock=clock,
            dispatch_cb=dispatch_cb,
        )
        self._schedulers.add(scheduler)
        return scheduler

    def build_mcp_server_configs(
        self,
        examples_dir: Path | None = None,
        *,
        offline_search: bool = False,
    ) -> list[MCPServerConfig]:
        """Generate `MCPServerConfig` entries for enabled Phase 4 lifestyle example servers."""
        if examples_dir is not None:
            base_dir = Path(examples_dir)
        else:
            repo_dir = Path(__file__).resolve().parents[3] / "examples" / "mcp_servers"
            base_dir = repo_dir if repo_dir.is_dir() else (Path.cwd() / "examples" / "mcp_servers")
        configs: list[MCPServerConfig] = []

        if self.is_enabled("mcp.web_search"):
            cmd = [sys.executable, str(base_dir / "web_search_server.py")]
            if offline_search:
                cmd.append("--offline")
            configs.append(
                MCPServerConfig(
                    name="example_web_search",
                    transport="stdio",
                    command=cmd,
                    enabled=True,
                    allow_in_writing_mode=True,
                )
            )

        if self.is_enabled("mcp.calendar_reminder"):
            configs.append(
                MCPServerConfig(
                    name="example_calendar_reminder",
                    transport="stdio",
                    command=[sys.executable, str(base_dir / "calendar_reminder_server.py")],
                    enabled=True,
                    side_effect_tools=["create_reminder", "complete_reminder", "cancel_reminder"],
                    allow_in_writing_mode=False,
                )
            )

        if self.is_enabled("mcp.music_together"):
            configs.append(
                MCPServerConfig(
                    name="example_music_together",
                    transport="stdio",
                    command=[sys.executable, str(base_dir / "music_together_server.py")],
                    enabled=True,
                    side_effect_tools=[
                        "music_play_together",
                        "music_pause_resume",
                        "music_sync_progress",
                    ],
                    allow_in_writing_mode=False,
                )
            )

        for config in configs:
            name = config.name.removeprefix("example_")
            self._mcp_configs.append((f"mcp.{name}", ref(config)))
        return configs
