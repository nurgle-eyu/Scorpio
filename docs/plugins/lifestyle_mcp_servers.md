# 生活 MCP Server 示例包（搜索 / 日程 / 模拟音乐共听）

`examples/mcp_servers/` 提供了三个开箱即用、遵循标准 JSON-RPC 2.0 MCP 协议（`2024-11-05`）的生活能力示例服务器，可直接通过 `StandardMCPBridge` 挂载到 `Companion Core`：

| 文件 | 工具清单 | 副作用 & 安全特性 |
|---|---|---|
| `examples/mcp_servers/web_search_server.py` | `web_search`、`fetch_webpage_summary` | 只读无副作用；内置 SSRF 守卫阻断 `file://`、回环地址与内网 IP；支持 `--offline` / `COMPANION_MCP_OFFLINE=1` 离线示例模式 |
| `examples/mcp_servers/calendar_reminder_server.py` | `list_reminders`（只读）、`create_reminder`、`complete_reminder`、`cancel_reminder` | 写入与取消操作声明 `readOnlyHint=false`（取消带 `destructiveHint=true`），自动触发内核 HITL 人工确认；支持 `--store-path` JSON 持久化 |
| `examples/mcp_servers/music_together_server.py` | `music_get_status`（只读）、`music_play_together`、`music_pause_resume`、`music_sync_progress` | 播放与进度同步自动受 HITL 确认与 **G1 工具真实性守卫** 保护；**写作/RP 模式下自动屏蔽现实工具** |

## 在 `config.yaml` 中直接挂载

```yaml
mcp:
  enabled: true
  servers:
    - name: "example_web_search"
      transport: "stdio"
      command: ["uv", "run", "python", "examples/mcp_servers/web_search_server.py", "--offline"]
      enabled: true
      allow_in_writing_mode: true

    - name: "example_calendar_reminder"
      transport: "stdio"
      command: ["uv", "run", "python", "examples/mcp_servers/calendar_reminder_server.py"]
      enabled: true
      side_effect_tools: ["create_reminder", "complete_reminder", "cancel_reminder"]
      allow_in_writing_mode: false

    - name: "example_music_together"
      transport: "stdio"
      command: ["uv", "run", "python", "examples/mcp_servers/music_together_server.py"]
      enabled: true
      side_effect_tools: ["music_play_together", "music_pause_resume", "music_sync_progress"]
      allow_in_writing_mode: false
```

也可以通过 `ExtensionRegistry.build_mcp_server_configs()` 动态生成启用子集的 `MCPServerConfig` 列表。
