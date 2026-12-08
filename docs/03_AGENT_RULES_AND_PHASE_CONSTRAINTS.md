# Agent 开发规范与分阶段约束手册（V1.0）

> 本文档是根目录 [AGENTS.md](../AGENTS.md) 的完整配套细则，供每个阶段的 Agent 在开发、测试与交接时按需查阅。

---

## 1. 通用编码与工程规范（Python 3.11+ / `uv`）

1. **包管理与命令约定**：
   - 统一使用 `uv` 管理依赖与运行命令（`uv sync`, `uv run pytest`, `uv run ruff check .`, `uv run companion ...`）。
   - 禁止在仓库中提交 `.venv/`、`.env`、`*.sqlite` 临时测试库及个人记忆文件（在 `.gitignore` 中明确排除）。
2. **代码风格与类型约束**：
   - 所有公共模块、Protocol 与 Pydantic DTO 必须带完整类型标注（Python 3.11 原生语法如 `str | None`, `list[str]`）。
   - 使用 `ruff` 做代码规范与格式化检查；异步 I/O（FastAPI / SQLite / HTTP / MCP）全程不阻塞事件循环（SQLite 读写或重计算用 `asyncio.to_thread` 或 `aiosqlite` 隔离）。
3. **错误处理与优雅降级**：
   - `sqlite-vec` 扩展加载失败或未配置 `embedding` 模型时，必须记录清晰 Warning 并自动降级为 `FTS5(Jieba) + memory_edges`，绝不允许启动报错崩溃。
   - 后台异步任务（提炼、Flush、Auto Dream）单次失败不得影响主聊天响应，必须写入 `maintenance_runs` 失败日志并支持重试。
4. **日志与脱敏**：
   - 结构化日志禁止打印任何 API Key、Authorization Header 或敏感系统环境变量。
   - 每轮调试 Trace 仅保存于本地对应伴侣目录的 SQLite/日志中，导出伴侣模板（`--strip-memory`）时必须彻底剔除。

---

## 2. 分阶段详细边界、交付清单与核验命令

### Phase 0：内核骨架、本地底座与 Mock 全链路闭环

- **允许新建/修改范围**：`pyproject.toml`, `.gitignore`, `config.example.yaml`, `src/companion_core/{core,memory,llm,safety}/`, `tests/phase0/`。
- **核心交付项**：
  1. `uv` 工程初始化 + `companion` CLI 入口（先提供 `init`, `rebuild-index`）。
  2. `Config` Pydantic Schema 与环境变量覆盖加载器。
  3. Portable Soul Bundle 文件层（`SOUL.md`, `USER.md`, `MEMORY.md`, `journal/`, `workspace/`）与路径沙箱校验。
  4. SQLite 底座：严格按 `docs/01_master_architecture_design_V1.1.md` 第 5.5 节 DDL 建表；接入 `jieba` 中文分词 + 动态自定义词典（用户昵称/角色名/专有名词）写入 `segmented_text` 并同步 `memory_fts`；实现可选 `sqlite-vec` 加载与纯 FTS5 降级；实现 `memory_edges` 1~2 跳关联查询与 `rebuild_index()`。
  5. `StateManager` 单一写入入口（`asyncio.Lock` 会话级串行 + `state_snapshots` 版本号自增 + `rollback()`）。
  6. `Anti-Junk Ingest Gate`（外部可配置规则拦截纯寒暄/重复/回声）+ `Memory-as-Data` 包裹器 + `ContextBundle` 四段拼装器 + `VirtualClock` 时间快进抽象。
  7. 8 阶段 `MiddlewareHook` 管线 + `TurnCoalescer` 连发短句防抖聚合器 + `MockModelRouter`。
  8. 12 诊断场景离线数据结构（`eval/scenarios/`）与 Phase 0 自动化测试套件。
- **阶段边界禁令**：禁止请求任何真实外网模型 API；禁止开发前端页面；禁止提前实现 CCv3 或 MCP 协议。
- **强制准出核验**：
  - `uv run ruff check .` 通过；
  - `uv run pytest tests/phase0 -v` 全绿，必须包含以下显式断言：
    - G2：多角色物理隔离 + 小说工作区写入不污染现实 `USER.md`/`MEMORY.md`；
    - G3：标记 `retract` / `superseded_by` 后，检索结果中旧条目 0 出现；
    - G6：删除 `index.sqlite` 后调用 `rebuild_index()`，检索与状态快照恢复 100%；
    - 缓存稳定：连续 10 轮 Mock 对话中 `static_prefix` 与 `semi_static_hot` 字节级 100% 一致；
    - 中文 FTS5：含中文昵称与专属梗的记忆在纯 FTS5 降级模式下 Top-5 命中。

---

### Phase 1：真实模型接入、完整记忆生命周期与双核心选型

- **允许新建/修改范围**：`src/companion_core/{llm,memory,character,eval}/`, `tests/phase1/`, `docs/reports/phase1_selection_report.md`。
- **核心交付项**：
  1. 真实 `ModelRouter`：兼容 OpenAI-compatible（DeepSeek / Kimi / GLM / OpenRouter 等）与本地 Ollama；按 `chat` / `memory` / `writing` / `embedding` 槽位路由；统计 TTFT、输入/输出/缓存 Token 与估算费用。
  2. 记忆生命周期补全：`Pre-Compaction Memory Flush` 静默落盘、`Auto Dream` 四步整合（消冲突 / 相对时间转绝对日期 / 合并去重 / 严格裁剪 `MEMORY.md <= 180` 行）、三级清晰度退化（`detail → summary → impression`）与召回再巩固。
  3. 记忆对照候选实现：
     - `R1`：强热层持续观察流 + `lookup_raw_turns` 原文回查；
     - `R2`：热层薄 `MEMORY.md` + 双时间混合检索（FTS5 + Vec + 1~2 跳边）+ MMR；
     - 开关对照：`auto_prefetch` vs `agentic_tool`；纯客观 vs 客观+`persona_note`。
  4. 角色与去 AI 味候选实现：纯设定 vs 精简 `SOUL.md` + `voice_anchors.md` vs Skill 挂载。
  5. 完整 `companion eval` CLI：12 场景诊断集（36 检查点）、AI 味黑名单检测器、4 类画像的 50~100 轮 `User Simulator`、匿名盲评包导出器。
- **阶段边界禁令**：禁止伪造真实模型评测数据；禁止跳过对照直接拍脑袋定型。
- **真实评测与费用边界**：先用 Mock 跑通全部 eval 流程。真实实验仅使用合成场景、独立的新建伴侣目录与全局目录；产物置于 `eval/runs/`，只提交已脱敏汇总。开始前核对目标服务商、模型及计价。凭据仅读环境变量或本地 .env。
  - 显式配置 `COMPANION_REAL_EVAL=1` 和本次整套对照实验的美元上限 `COMPANION_REAL_EVAL_MAX_USD`。每次新实验只构造一个 `RealEvalBudget`，所有付费槽位、模拟器、后台整理和重试统一走其 `dispatch`。按完整输入、最大输出及服务商价格计算保守上界，关闭 SDK 隐式重试；价格未知即停止。恢复中断实验须扣除先前预留费用，未知账单按预留上限计入。
  - 缺少凭据时标记 `waiting_for_user`，原因 `missing_api_keys_for_phase1_eval`；未启用、缺预算或预算不足也暂停真实实验并报告原因。Mock 测试继续离线运行。
  - 真实对照与 50 轮闭环完成后生成选型报告、更新推荐配置并导出匿名盲评包；验收结果完整后才能交接。
  - 每组完整对照使用同一运行目录 `eval/runs/<run-id>/`。将此目录传入 `RealEvalBudget`；其中的本地费用账本在发送请求前持久化预留金额，重启后继续使用同一目录。

---

### Phase 2：CCv3 生态兼容、MCP 桥接、安全护栏与完整服务端

- **允许新建/修改范围**：`src/companion_core/{character,mcp,safety,server}/`, `tests/phase2/`。
- **核心交付项**：
  1. CCv2 / CCv3（PNG `tEXt` chunk / JSON / `.charx`）解析器 + Lorebook 触发引擎（关键词/正则/常驻/预算/深度）+ 对话式创建伴侣流程。
  2. `relationship_friction` 可开关关系演化模块 + 日常多气泡节奏拆分器 + 近 20 轮反复读动态监测器。
  3. 标准 MCP Client（stdio / SSE / Streamable HTTP）：写作/RP 模式禁用现实生活工具、工具执行真实性守卫（G1）、副作用操作确认回调（HITL）。
  4. 完整安全护栏：Memory-as-Data 对抗注入测试（G4）+ 心理危机温和破壁模块（G5，触发后不推进恋爱数值）。
  5. FastAPI 服务层：WebSocket 双向协议、管理/调试 REST API、**OpenAI 兼容服务端（`/v1/models`, `/v1/chat/completions`）**、`companion import` / `export --strip-memory` CLI。
- **强制准出核验**：
  - P0 红线门禁 **G1 ~ G6 100% 自动化测试通过**；
  - 使用官方 `openai` Python SDK 连接本地 `/v1/chat/completions` 完成流式与非流式集成测试通过；
  - 默认仅监听回环；管理、调试和聊天接口验证调用方身份及目标伴侣权限。自动化验证未授权读写、跨角色操作和不受信 Origin 的浏览器 WebSocket 被拒绝，同时保留已授权 SDK 和调试台的正常路径。
  - 对 PNG/JSON/charx 的输入大小、解压总量、条目数量设置上限，拒绝越界路径与链接。失败导入不得留下部分写入，测试核对目标目录外文件和已有伴侣内容保持完整。
  - 真实 CCv2/CCv3 PNG & JSON 样本导入 + Lorebook 触发测试通过；
  - 本地示例 MCP Server（如时间/模拟音乐播放）完成正常执行、拒绝确认与执行失败兜底三路径测试。

---

### Phase 3：极简 Web 调试台、长程压测与 v0.1.0 开源发布准备

- **允许新建/修改范围**：`web/`, `companions/`（仅放脱敏示例模板）, `README.md`, `README_EN.md`, `docs/`, `tests/phase3/`。
- **核心交付项**：
  1. 静态单页 Web 调试台（随 `uv run companion serve` 直接提供，零 Node 运行时依赖）：
     - 多气泡聊天窗口 + 模式切换（陪伴 / RP / 写作）；
     - **Context X-Ray 透视面板**（展示热/冷召回、缓存分段、TTFT/Token、后台候选记忆驳回/编辑）；
     - `SOUL.md` / `USER.md` / `MEMORY.md` / `workspace` 可视化编辑 + 一键触发 `Auto Dream`；
     - **Time-Travel 时间快进器**（+3h / +1d / +3d / 凌晨2点）。
  2. 2 个高质量开源示例伴侣模板（`companions/examples/daily_companion` 与 `companions/examples/novel_partner`）。
  3. 完整开源文档：3 分钟快速开始、插件/中间件开发指南、SillyTavern/Open WebUI 接入指南、`eval` 复现说明、开源协议文件（`LICENSE`）。
- **强制准出核验**：
  - 性能基准测试：本地同步路径（不含外网 LLM）P95 <= 80ms；
  - 全量测试套件（`phase0` + `phase1` + `phase2` + `phase3`）100% 通过；
  - 通过真实调试台入口回归未授权读取 Context X-Ray、编辑记忆、触发 Dream 与跨源连接均被拒绝。
  - 实测启动 `companion serve` 并验证静态 Web 调试台与全部核心 API 可达；
  - 生成 `docs/reports/v0.1_release_checklist.md` 验收报告。

---

### Phase 4：开源生态扩展包与终态收尾（v0.2+）

- **允许新建/修改范围**：`plugins/`（或 `src/companion_core/extensions/`）, `examples/mcp_servers/`, `docs/plugins/`, `tests/phase4/`。
- **核心交付项**：
  1. IM 通道适配器包与测试：标准 `ChannelAdapter` 基类 + OneBot v11 / Telegram / Discord 适配器实现（均带 Mock 联调测试）。
  2. 生活 MCP Server 示例包：联网搜索、日程提醒、本地/模拟音乐共听 MCP Server（均遵循标准 MCP 协议）。
  3. 可选外部记忆后端适配器骨架与契约测试（`Mem0BackendAdapter`, `LettaBackendAdapter`）。
  4. 多模态/桌面外壳桥接协议：流式文本切句给 TTS 的事件接口、Live2D/Open-LLM-VTuber 情绪标签事件协议、离线主动触发调度器接口（默认关闭）。
- **阶段边界禁令**：
  - 严禁破坏 v0.1 核心内核接口兼容性；
  - 严禁实现微信个人号逆向自动化外挂；
  - **本阶段为自动链最后一站，完成后禁止再调用 `CreateConversation`**。
- **强制准出核验**：
  - 全部历史回归测试 + `tests/phase4` 100% 绿灯；
  - 所有插件均可热插拔独立开关，禁用全部插件后内核仍零报错运行；
  - 更新 `docs/PHASE_STATE.json` 为 `all_completed`，写入最终交付总报告 `docs/reports/FINAL_DELIVERY_SUMMARY.md`。

---

## 3. 下一阶段新对话标准启动 Prompt 模板

每次阶段完成调用 `CreateConversation` 时，使用以下结构生成初始 `prompt`（具体执行步骤见 `.agents/skills/phase-handoff/SKILL.md`）：

```text
你是 Companion Core 项目的自动化阶段开发 Agent。
请立即按以下顺序开工：
1. 读取根目录 `AGENTS.md`、`docs/PHASE_STATE.json` 和 `docs/HANDOFF_LOG.md`，如父对话尚在 handoff_pending，等待其保存回执、核验权限并完成 activate。确认 current_phase 为 `<NEXT_PHASE>` 后再开始业务工作。
2. 读取 `docs/01_master_architecture_design_V1.1.md`、`docs/02_interfaces_acceptance_and_phases_V1.0.md` 与 `docs/03_AGENT_RULES_AND_PHASE_CONSTRAINTS.md` 中本阶段的交付清单、开发边界和准出标准。
3. 严格在 `<NEXT_PHASE>` 的范围内完成全部代码实现与自动化测试，确保零越界、零跳过断言。
4. 全部准出标准验证通过后，激活 `.agents/skills/phase-handoff/SKILL.md`，更新状态与交接日志，执行本地 git commit，并按协议自动开启下一阶段新对话（若当前为 Phase 4 或遇到人工阻断项则停止并汇报）。
```
