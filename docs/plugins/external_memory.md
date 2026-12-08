# 可选外部记忆后端适配器（Mem0 / Letta）

默认情况下，`Companion Core` 坚持零运维本地优先方案（`LocalMemoryEngine`：Markdown 真相源 + 单文件 SQLite WAL + Jieba FTS5）。若需要把冷/归档记忆桥接到外部服务，`src/companion_core/extensions/memory_adapters.py` 提供了两个严格实现 `MemoryBackend` Protocol 的可选适配器：

- **`Mem0BackendAdapter`**：通过 `Mem0Transport`（默认 `HTTPMem0Transport`，内置 `InMemoryMem0Transport` 用于离线契约测试）对接 Mem0 v1 REST API。
- **`LettaBackendAdapter`**：通过 `LettaTransport`（默认 `HTTPLettaTransport`，内置 `InMemoryLettaTransport`）对接 Letta (MemGPT) Archival Memory 与 Core Memory Blocks。

## 内核红线兼容性保障

1. **热层真相源保留本地（G2 零污染）**：`load_hot(companion_id, scope)` 始终从本地 `SoulBundleManager` 读取 `SOUL.md`、`USER.md`、`MEMORY.md`（或写作区 `canon_sheet.md`），小说草稿绝对不会写入现实档案。
2. **严格作用域分区**：
   - Mem0 使用 `user_id = "{companion_id}::{scope}"` 并二次校验返回结果的 `metadata.companion_id` 与 `metadata.scope`；
   - Letta 为每个 `(companion_id, scope)` 映射独立的确定性 `agent_id`，彻底杜绝跨角色或 `workspace:<id>` 串台。
3. **Append-Only 撤回不回魂（G3）**：每次 `retract()` 不仅请求远端删除，还会同步在本地 `memory/archive/external_retractions.jsonl` 留痕，召回阶段强过滤已撤回/已被覆盖条目，即使远端存在缓存延迟也保持 **0 复现**。
4. **禁用即回退**：当插件未开启时，调用适配器会抛出 `ExtensionDisabledError`；通过 `ExtensionRegistry.build_memory_backend()` 会自动回退为本地 `LocalMemoryEngine`。

重建录入的新远端 ID 会关联到原记忆，撤回对这些副本同样生效。Auto Dream 只更新 `MEMORY.md` 中由外部适配器管理的区块，保留现有本地条目。
