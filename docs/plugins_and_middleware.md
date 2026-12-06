# 插件、8 阶段中间件与 MCP 扩展开发指南

`Companion Core` 内核通过 Python `Protocol`（`src/companion_core/core/protocols.py`）实现全链路解耦。你可以在**不修改核心管线代码**的前提下，扩展 8 阶段中间件钩子、替换外部记忆后端或接入标准 MCP Server。

---

## 1. 8 阶段标准中间件钩子（`MiddlewareHook`）

每轮对话在 `CompanionPipeline.process_turn()` 中严格依次经过 8 个阶段：

1. `on_channel_receive(ctx)` — 渠道消息标准化与元信息注入
2. `on_turn_coalesce(ctx)` — 连发短消息防抖聚合后检查
3. `on_route_and_guard(ctx)` — 模式路由、危机护栏与显式命令拦截
4. `before_context_assemble(ctx)` — 热层加载、冷层检索、Lorebook 触发后可追加/过滤记忆
5. `before_llm_request(ctx)` — Prompt Cache 四段 `ContextBundle` 装配完成、请求主模型前（**严禁破坏段 1 / 段 2 前缀稳定性**）
6. `on_tool_call(ctx, call)` — 模型请求调用内存工具或 MCP 工具时触发审计/限流
7. `on_output_pace(ctx)` — 分条气泡生成后、发送前轻量后处理
8. `after_turn_commit(ctx)` — 原始消息、记忆与单一状态快照提交完成后触发异步通知或统计

### 示例：编写并挂载自定义中间件

```python
from companion_core.core.protocols import BaseMiddleware
from companion_core.core.types import ToolCallRequest, TurnContext


class AuditMetricsMiddleware(BaseMiddleware):
    """记录每轮召回数量与工具调用次数的轻量中间件。"""

    async def before_llm_request(self, ctx: TurnContext) -> None:
        ctx.metadata["recalled_count"] = len(ctx.recalled_memories)

    async def on_tool_call(self, ctx: TurnContext, call: ToolCallRequest) -> None:
        calls = ctx.metadata.setdefault("audited_tools", [])
        calls.append(call.tool_name)

    async def after_turn_commit(self, ctx: TurnContext) -> None:
        if ctx.commit_receipt and ctx.commit_receipt.committed_memory_ids:
            ctx.metadata["new_memories"] = len(ctx.commit_receipt.committed_memory_ids)
```

挂载方式：

```python
pipeline.add_middleware(AuditMetricsMiddleware())
```

---

## 2. 遵循的核心架构红线（插件开发者必读）

1. **单一状态写入入口**：任何插件都**禁止**直接写 `state.json`，必须构造 `StateChangeProposal` 并调用 `state_manager.propose_and_commit(companion_id, turn_id, proposal)`。
2. **三层事实隔离**：当 `ctx.turn.scope.startswith("workspace:")` 时，严禁将内容写入现实 `USER.md` 或 `MEMORY.md`。
3. **Append-Only 记忆演进**：修正或删除记忆必须调用 `memory.retract()` 或 `memory.supersede_memory()`，严禁物理覆盖历史记录。
4. **Prompt Cache 稳定**：动态时间、临时提示、冷召回只能注入段 3（`dynamic_inject`），绝不可塞入段 1（`static_prefix`）或段 2（`semi_static_hot`）。
5. **Memory-as-Data 安全包裹**：任何外部召回文本注入上下文时必须经过 `wrap_memory_context()` 包裹 `<memory_context trust="data_only">`。

---

## 3. 挂载标准 MCP Server（`stdio` / `SSE` / `Streamable HTTP`）

在 `config.yaml` 中直接声明标准 MCP Server 即可启用，内核会自动处理：
- **写作 / RP 模式自动屏蔽现实生活工具**（防止剧情台词误触现实闹钟或播放器）；
- **副作用操作 HITL 人工确认**（`has_side_effects=true` 时通过 WebSocket `tool_event(pending_confirm)` 等待用户批准）；
- **G1 工具真实性守卫**（未收到成功回执时自动拦阻模型虚构“已帮你办好了”）。

```yaml
mcp:
  enabled: true
  servers:
    - name: "local_demo"
      transport: "stdio"
      command: "uv"
      args: ["run", "python", "-m", "companion_core.mcp.sample_server"]
      enabled: true
      side_effect_tools: ["play_music", "cancel_alarm"]
```

内置参考实现见 `src/companion_core/mcp/sample_server.py`（提供 `get_current_time`、`play_music`、`cancel_alarm` 三个标准 JSON-RPC 2.0 工具）。

---

## 4. 自定义外部 `MemoryBackend` 协议（预留扩展接口）

若需要把记忆存储桥接到外部引擎（例如 Mem0 / Letta / Zep），只需实现 `src/companion_core/core/protocols.py` 中的 `MemoryBackend` Protocol：

- `load_hot(companion_id, scope)`
- `retrieve_cold(companion_id, query, scope, top_k=6, hop_depth=1)`
- `lookup_raw_turns(companion_id, turn_ids)`
- `commit_turn(companion_id, record)`
- `retract(companion_id, memory_id, reason)`
- `pre_compaction_flush(companion_id, messages)`
- `run_auto_dream(companion_id, trigger)`
- `rebuild_index(companion_id)`

默认本地实现 `LocalMemoryEngine` 保持零外部服务依赖；外部适配器作为可选插件在 Phase 4 生态包中提供示例。
