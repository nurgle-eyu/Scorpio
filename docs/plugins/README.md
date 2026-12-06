# Phase 4 生态扩展插件总览（v0.2+）

`Companion Core` 在保持 `v0.1.0` 核心内核（`core/`、`memory/`、`character/`、`llm/`、`mcp/`、`safety/`、`server/`）接口 **100% 向后兼容** 的前提下，通过 `src/companion_core/extensions/` 与 `examples/mcp_servers/` 提供可独立开关、热插拔的官方标准生态扩展包：

| 扩展模块 | 对应实现 | 默认状态 | 指南文档 |
|---|---|---|---|
| **IM 通道适配器** | `OneBotV11Adapter` / `TelegramAdapter` / `DiscordAdapter` / `WeComWebhookAdapter` | 关闭 | [im_channels.md](./im_channels.md) |
| **生活 MCP 示例集** | `web_search_server.py` / `calendar_reminder_server.py` / `music_together_server.py` | 按需挂载 | [lifestyle_mcp_servers.md](./lifestyle_mcp_servers.md) |
| **可选外部记忆后端** | `Mem0BackendAdapter` / `LettaBackendAdapter`（实现 `MemoryBackend`） | 关闭（默认 `LocalMemoryEngine`） | [external_memory.md](./external_memory.md) |
| **多模态与主动触发** | `StreamingTTSSentenceChunker` / `Live2DEmotionBridge` / `ProactiveTriggerScheduler` | 全部关闭 | [multimodal_proactive.md](./multimodal_proactive.md) |

---

## 核心安全与热插拔原则

1. **默认全关闭、零破坏性**：`ExtensionsConfig().enabled` 与所有子插件的 `enabled` 均默认为 `False`。关闭全部插件后，内核无需任何外部服务即可零报错运行。
2. **禁止 YAML 明文凭据**：所有 Token / API Key / Webhook Secret 只能通过 `*_env` 字段引用环境变量，严禁写入配置文件；违者将在 `load_extensions_config()` 阶段直接阻断（`UnsafePluginConfigError`）。
3. **严禁微信个人号逆向协议**：通道适配器仅支持官方/标准协议（OneBot v11、Telegram Bot API、Discord Bot REST/Interaction、企业微信官方群机器人 Webhook 与官方回调），显式禁止任何个人号外挂或逆向 Hook 协议。

## 使用 `ExtensionRegistry` 热插拔开关

```python
from companion_core.extensions import ExtensionRegistry, ExtensionsConfig

registry = ExtensionRegistry(ExtensionsConfig())
assert all(not p.enabled for p in registry.list_plugins())

# 独立启用某几个插件，而不影响其他插件或内核稳定性
registry.set_plugin_enabled("channel.telegram", True)
registry.set_plugin_enabled("multimodal.tts_chunking", True)
registry.set_plugin_enabled("multimodal.live2d", True)

# 动态挂载至现有 CompanionPipeline
registry.attach_to_pipeline(runtime.pipeline)

# 运行时热拔除全部插件
registry.disable_all()
registry.detach_from_pipeline(runtime.pipeline)
```
