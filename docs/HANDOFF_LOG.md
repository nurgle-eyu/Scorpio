# 阶段交接日志（Handoff Log）

> 每个开发阶段完成 Exit Gate 验证后，由负责该阶段的 Agent 在此追加交接记录，供下一阶段新对话快速承接上下文。

## 初始化（Pre-Phase 0）

- **时间**：2026-12-05
- **已完成**：
  - 锁定项目定位（GitHub 开源本地优先情感陪伴与创作 Agent 框架）与技术栈（Python 3.11+ / `uv` / FastAPI / Pydantic v2 / SQLite FTS5+Jieba+`sqlite-vec`）。
  - 定稿 `docs/00_DECISIONS_LOG.md`、`docs/01_master_architecture_design_V1.1.md`、`docs/02_interfaces_acceptance_and_phases_V1.0.md`、`docs/03_AGENT_RULES_AND_PHASE_CONSTRAINTS.md` 与 `AGENTS.md`。
  - 建立阶段状态机 `docs/PHASE_STATE.json` 与自动交接 Skill `.agents/skills/phase-handoff/SKILL.md`。
- **下一阶段（Phase 0）注意事项**：
  - 若尚未初始化本地 Git 仓库，可在 Phase 0 开头执行 `git init` 并配置 `.gitignore`。
  - 优先保证 SQLite Schema、Jieba 中文分词、双时间失效、单一状态写入入口与 Prefix Cache 4 段结构 100% 严格按文档落地。

## Phase 0：内核骨架、本地底座与 Mock 全链路闭环

- **完成时间**：2026-12-05T18:32:00+08:00
- **核心交付物与关键路径**：
  - 工程与配置：`pyproject.toml`、`.gitignore`、`config.example.yaml`、`src/companion_core/config.py`（Pydantic v2 Schema + `.env`/环境变量覆盖，API Key 不入序列化与日志）。
  - 核心契约与时钟：`src/companion_core/core/types.py`、`src/companion_core/core/protocols.py`（六大 Protocol）、`src/companion_core/core/clock.py`（`VirtualClock` 时间快进与中文时间差格式化）。
  - 安全边界：`src/companion_core/safety/sandbox.py`（路径沙箱防穿越）、`src/companion_core/safety/memory_guard.py`（`<memory_context trust="data_only">` 防注入包裹与标签逃逸转义）。
  - Portable Soul Bundle 与本地三层记忆底座：
    - `src/companion_core/memory/bundle.py`（`SoulBundleManager` + `MEMORY.md <= 180` 行裁剪 + `SoulBundleWatcher` 防抖监听 + Append-Only JSONL 归档）；
    - `src/companion_core/memory/tokenizer.py`（`ChineseTokenizer` Jieba 分词 + 动态自定义词典）；
    - `src/companion_core/memory/sqlite_store.py`（严格按 V1.1 §5.5 DDL 建表，WAL 模式、FTS5 中文检索、`sqlite-vec` 可选优雅降级、`memory_edges` 1~2 跳关联、RRF×RecencyDecay + MMR）；
    - `src/companion_core/memory/anti_junk.py`（可配置 `AntiJunkGate` 反垃圾/回声/去重门控）；
    - `src/companion_core/memory/engine.py`（`LocalMemoryEngine` 实现 `MemoryBackend`，含 `rebuild_index()` 删库重建及 Flush/Dream 调度 Stub）。
  - 状态管理、总链路与离线模拟：
    - `src/companion_core/core/state_manager.py`（`LocalStateManager` 单一写入锁、版本快照、`relationship_friction` 正交开关、历史版本 `rollback()`）；
    - `src/companion_core/core/coalescer.py`（`TurnCoalescer` 连发短消息防抖聚合）；
    - `src/companion_core/core/pipeline.py`（8 阶段 `MiddlewareHook` 管线）；
    - `src/companion_core/llm/context_assembler.py`（Prompt Cache 4 段严格顺序拼装）；
    - `src/companion_core/llm/mock_router.py`（零外网调用 `MockModelRouter`）。
  - CLI 与离线诊断集：`src/companion_core/cli.py`（`companion init` / `companion rebuild-index`）、`src/companion_core/eval/schemas.py`、`eval/scenarios/01~12_*.yaml`（12 场景、36 检查点）。
- **实际运行验证结果**：
  - `uv run ruff check .`：All checks passed!（0 错误）
  - `uv run pytest tests/phase0 -v`：**16 passed in 9.79s**（0 失败，0 跳过）
  - Exit Gate 显式核验全部通过：
    - **G2** 多角色物理隔离 + 小说工作区零污染 `USER.md`/`MEMORY.md`：PASS
    - **G3** `retract()` / `superseded_by` 失效后（含删库重建后）旧记忆 0 出现：PASS
    - **G6** 删除 `index.sqlite` 后 `rebuild_index()` 100% 恢复检索、关联边与 `StateManager.rollback()`：PASS
    - **Prompt Cache 稳定**：连续 10 轮 Mock 对话段 1（`static_prefix`）与段 2（`semi_static_hot`）字节级 100% 一致：PASS
    - **中文 FTS5 降级模式**：无 `sqlite-vec` 下昵称/专属梗 Top-5 命中 + 1~2 跳 `memory_edges` 扩散：PASS
    - **防抖聚合与 Anti-Junk**：连发短句聚合与纯寒暄/回声过滤达标：PASS
- **下一阶段（Phase 1）重点提醒**：
  - Phase 0 已在 `LocalMemoryEngine` 预留 `pre_compaction_flush`、`run_auto_dream` 签名及 `maintenance_runs` 表，并在 `eval/scenarios/` 落盘 12 诊断场景（36 检查点），Phase 1 可直接承接。
  - **关键提醒（真实 API Key 熔断规则）**：Phase 1 需先用 Mock 跑通全套 `eval` 与选型管道，再检查环境变量 / `.env` 是否配置真实模型 API Key（如 `COMPANION_CHAT_API_KEY` 等）。若缺失真实 Key，务必按规范将 `PHASE_STATE.json` 置为 `waiting_for_user` 并向用户汇报所需环境变量，**严禁伪造实验数据或跳过对照直接进入 Phase 2**。

