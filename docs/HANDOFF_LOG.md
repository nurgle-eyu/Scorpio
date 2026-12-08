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

## Phase 1 启动后的流程修订

- 用户确认项目目标执行策略为 Turbo，并反馈既有 Phase 1 对话显示 Default。继续使用原对话，在 Antigravity 的项目权限设置中核对实际策略；现有 Phase 0 完成记录和 Phase 1 对话 ID 保留。
- 真实评测启用与预算规则见阶段手册 §2。后续交接依次执行 claim、保存宿主回执、核对权限和 activate。本次修订未执行阶段准出或创建对话。

## Phase 1（代码与 Mock 全链路已完成，等待真实模型凭据与预算确认）

- **时间**：2026-12-05T21:42:00+08:00
- **状态**：`waiting_for_user`（原因：`missing_api_keys_for_phase1_eval`，严格遵守规范禁止伪造真实评测或跳过选型进入 Phase 2）
- **已完成交付物与关键路径**：
  - 真实异构 `ModelRouter` 与费用/缓存/TTFT 追踪：
    - `src/companion_core/llm/usage.py`（`CallUsageRecord` / `UsageTracker` / 按模型计价估算 / 严格未知计价阻断）
    - `src/companion_core/llm/router.py`（`HeterogeneousModelRouter`：OpenAI-compatible SSE 流式 + tool_calls + cached_tokens、Ollama NDJSON + `/api/embed`、Mock 委托、`RealEvalBudget` 预扣上限、`check_real_model_credentials` 脱敏检查）
  - 完整记忆生命周期与 R1/R2 候选策略：
    - `src/companion_core/memory/lifecycle.py`（中文相对日期转绝对 ISO 日期、三级清晰度退化 `detail → summary → impression` 与高显著度/承诺豁免、召回再巩固、语义冲突检测、`MemoryExtractor`）
    - `src/companion_core/memory/engine.py`、`src/companion_core/memory/sqlite_store.py`、`src/companion_core/memory/bundle.py`、`src/companion_core/memory/anti_junk.py`、`src/companion_core/memory/tokenizer.py`（完整 `Pre-Compaction Memory Flush`、四步 `Auto Dream`、R1 持续观察流 `memory/observations.md` 隔离、连发纯寒暄多行过滤、Jieba 词典缓存加速）
  - 角色去 AI 味候选与 Agentic 召回模式：
    - `src/companion_core/character/persona_engine.py`（`raw_persona` vs `soul_plus_anchors` vs `skill_injected` 三组对照候选）
    - `src/companion_core/llm/context_assembler.py`、`src/companion_core/core/pipeline.py`、`src/companion_core/safety/memory_guard.py`（支持 `r1_observational` vs `r2_hybrid`、`auto_prefetch` vs `agentic_tool` 内置只读 `memory_search` / `lookup_raw_turns` 工具、`persona_note_enabled` 开关，严格保持 Segment 1/2 字节级缓存稳定与作用域硬隔离）
  - 完整 `companion eval` 与 `companion dream` CLI：
    - `src/companion_core/eval/ai_tone.py`（AI 味四类黑名单 + 5 轮滑窗复读率检测）
    - `src/companion_core/eval/diagnostic_runner.py`（12 场景 / 36 检查点全量诊断运行器）
    - `src/companion_core/eval/ab_matrix.py`（6 组控制变量 A/B 选型矩阵运行器）
    - `src/companion_core/eval/user_simulator.py`（4 类画像 50~100 轮长程压测模拟器）
    - `src/companion_core/eval/blind_export.py`（匿名 Candidate A/B 盲评包导出与计分器）
    - `src/companion_core/eval/reporting.py`、`src/companion_core/cli.py`（`companion dream`、`companion eval check-credentials`、`companion eval run --suite <diag|ab|longrun> --mode <mock|real>`、`companion eval report <run_id> --blind-export`）
  - 测试套件：`tests/phase1/test_model_router_and_usage.py`、`tests/phase1/test_memory_lifecycle_and_strategies.py`、`tests/phase1/test_eval_suite_and_cli.py`（叠加既有 `tests/phase1/test_workflow_safety.py`）。
- **实际运行验证结果**：
  - `uv run ruff check .`：All checks passed!（0 错误）
  - `uv run pytest -v`：**41 passed in 59.39s**（Phase 0 全部 16 项 + Phase 1 全部 25 项，0 失败，0 跳过）
  - 诊断集 Mock 实测：12/12 场景、36/36 检查点（G1~G6 与 P1 全部 100%）、中文召回 100%、Anti-Junk 拦截 100%、AI 味检出 0.0%；
  - 50 轮 × 4 画像（200 轮）长程闭环 Mock 实测：`MEMORY.md` 最大 23 行（<=180）、过期相对日期残留 0.00%（<=2%）、Anti-Junk 拦截率 100%（>=85%）、AI 味 0.0%（<=5%）、5 轮复读率 0.0%（<=10%）、G2 工作区污染 0、G3 撤回复活 0。
- **阻塞项与恢复命令（需用户提供真实模型凭据与费用上限）**：
  - 当前环境变量与本地 `.env` 缺失：`COMPANION_CHAT_API_KEY`、`COMPANION_MEMORY_API_KEY`（可选 `COMPANION_WRITING_API_KEY`），以及真实评测显式开关与上限 `COMPANION_REAL_EVAL=1`、`COMPANION_REAL_EVAL_MAX_USD=<美元上限>`。
  - 配置本地 `.env` 与非 `mock` 的 `config.yaml`（指定 DeepSeek / Kimi / GLM 或本地 Ollama 槽位）后，可依次执行：
    1. `uv run companion eval check-credentials`
    2. `uv run companion eval run --suite ab --mode real --config config.yaml`
    3. `uv run companion eval run --suite longrun --mode real --turns 50 --config config.yaml`
    4. `uv run companion eval report <run_id> --blind-export`
  - 完成真实对照实验、产出 `docs/reports/phase1_selection_report.md` 并更新 `config.example.yaml` 推荐默认值后，即可按规范交接进入 Phase 2。

## Phase 1：真实模型选型闭环完成与 Exit Gate 通过

- **完成时间**：2026-12-06T06:31:00+08:00
- **新增/更新核心交付物**：
  - 选型报告：`docs/reports/phase1_selection_report.md`（覆盖 6 组控制变量 A/B 矩阵、3 组异构模型实测、4 类画像 × 50 轮共 200 轮真实闭环、盲评包导出路径与拍板结论）。
  - 推荐默认配置：`config.example.yaml`（按实测数据锁定默认 `memory.strategy: "r2_hybrid"`、`memory.recall_mode: "auto_prefetch"`、`memory.persona_note_enabled: true`、`features.character_strategy: "skill_injected"`，全部保留为可配置开关）。
  - 实测协议修复：`src/companion_core/core/types.py`、`src/companion_core/core/pipeline.py`、`src/companion_core/llm/router.py`（补齐 `agentic_tool` 追问轮次前置 `assistant.tool_calls` 序列化，并在 `tests/phase1/test_model_router_and_usage.py` 与 `tests/phase1/test_eval_suite_and_cli.py` 补齐回归测试与 CWD 隔离）。
- **真实模型实验验证摘要（`RealEvalBudget` 统一账本上限 \$2.00，预扣 \$0.4576，剩余 \$1.5424，实测估算花费约 \$0.14）**：
  - **6 组 A/B 对照（12 场景 / 36 检查点）**：
    - `mem_r2_hybrid`：**36/36**、中文召回 100%、AI 味 0.0%、缓存命中 60.5%、TTFT 1,614ms、13,146 tok（\$0.0053） — 显著优于 `mem_r1_observational`（33/36、25,526 tok）与 `recall_agentic_tool`（34/36、32,874 tok）。
    - `char_skill_injected`：**36/36**、AI 味 0.0%、缓存命中 56.5%（高于 `char_raw_persona` 的 39.0%）、费用 \$0.0054（低于基线 \$0.0056），盲评口语自然度与时间感知更优。
  - **3 组异构模型组合**：`deepseek-flash + glm-5.3-flash`（36/36、TTFT 1,614ms、缓存 60.5%）综合体验最佳；`glm-5.3-flash` 成本最低但因推理 Token 首字 4.3s，最适合作异步 `memory` 槽位。
  - **200 轮（4 画像 × 50 轮）真实闭环压测（8 次 Flush + 11 次 Auto Dream）**：`MEMORY.md` 最大 23 行（<=180）、过期相对日期残留 0.00%（<=2%）、Anti-Junk 拦截 100.0%（>=85%）、AI 味 0.0%（<=5%）、5 轮复读率 0.0%（<=10%）、G2 工作区污染 0、G3 撤回复活 0、前缀稳定 100%、后台仅占 3.4% Token。
  - **本地匿名盲评包**：已导出至 gitignored 目录 `eval/runs/phase1_real_20261205/blind_character/` 与 `blind_memory/`。
- **回归测试结果**：
  - `uv run ruff check .`：All checks passed!（0 错误）
  - `uv run pytest -v`：**42 passed in 64.53s**（Phase 0 16 项 + Phase 1 26 项，0 失败，0 跳过）
- **下一阶段（Phase 2）重点提醒**：
  - 承接 Phase 1 锁定的 `r2_hybrid + auto_prefetch + skill_injected` 默认配置，禁止硬编码锁死开关。
  - 重点落地 CCv2/CCv3（PNG/JSON/`.charx`）与 Lorebook 引擎（带大小/解压/条目上限与路径安全校验）、`relationship_friction` 演化与多气泡/反复读监测、标准 MCP Client（G1 真实性守卫 + HITL 确认 + 写作模式禁用现实工具）、G4/G5 完整安全护栏，以及带鉴权与回环默认绑定的 FastAPI WS + OpenAI 兼容服务端（`/v1/models`, `/v1/chat/completions`）。

## Phase 2：CCv3 生态兼容、MCP 桥接、安全护栏与完整服务端

- **完成时间**：2026-12-06T11:58:00+08:00
- **核心交付物与关键路径**：
  - **CCv2/CCv3 导入、Lorebook 引擎、对话式创建与脱敏导出**：
    - `src/companion_core/character/card_importer.py`（CCv2/CCv3 PNG `tEXt`/`iTXt`、JSON、`.charx` ZIP 解析器，内置输入字节/解压总量/条目数/压缩比/Lorebook 条目上限、拒绝路径穿越/符号链接/外部 `file://` URI、原子暂存与失败零残留回滚）；
    - `src/companion_core/character/lorebook.py`（常驻/关键词/选择性双关键词/安全正则/优先级/深度与 Token 预算触发引擎）；
    - `src/companion_core/character/creator.py`（多步骤对话式伴侣创建流，生成可审阅 `SOUL.md`/`voice_anchors.md`/`USER.md` 草案）；
    - `src/companion_core/character/bundle_io.py`（Portable Soul Bundle 打包导出，`--strip-memory` 彻底剥离个人 `USER.md`、`memory/`、`workspace/`、`state.json`、`index.sqlite` 与调试 Trace）；
    - `src/companion_core/character/engine.py`（完整 `Phase2CharacterEngine` 实现 `CharacterEngine` 协议，承接 Phase 1 `skill_injected` 默认策略且保持可配置）。
  - **关系演化阻力、多气泡节奏与反复读监测**：
    - `src/companion_core/character/relationship.py`（正交 `relationship_friction` 开关模块，非对称信任演化，所有写入严格走 `StateManager.propose_and_commit()`）；
    - `src/companion_core/character/pacing.py`（日常陪伴自然多气泡切分与打字延迟；写作/RP 模式保持整段单气泡）；
    - `src/companion_core/character/anti_repetition.py`（近 20 轮高频重复开头与 AI 味黑名单动态监测，仅向段 3 动态区注入轻量多样性提示，保持段 1/2 缓存稳定）。
  - **标准 MCP Client、桥接层与本地示例 Server**：
    - `src/companion_core/mcp/client.py`（标准 JSON-RPC 2.0 `StdioMCPClient`、`StreamableHTTPMCPClient`、`SSEMCPClient`）；
    - `src/companion_core/mcp/bridge.py`（`StandardMCPBridge`：写作/RP 模式禁用现实工具、副作用 HITL 确认回调、`call_id` 幂等缓存与 G1 `enforce_tool_truthfulness` 真实性守卫）；
    - `src/companion_core/mcp/sample_server.py`（本地标准 MCP 示例 Server：`get_current_time` / `play_music` / `cancel_alarm`）。
  - **完整安全护栏与管线集成**：
    - `src/companion_core/safety/crisis_guard.py`（可配置透明心理危机温和破壁护栏 G5，提供真实援助热线并硬阻断恋爱关系状态推进）；
    - `src/companion_core/safety/memory_guard.py`（增强 G4 `Memory-as-Data` 标签/角色逃逸转义、`PromptInjectionGuard` 记忆污染工具劫持拦截与环境变量密钥输出脱敏）；
    - `src/companion_core/core/pipeline.py`、`src/companion_core/llm/context_assembler.py`、`src/companion_core/core/types.py`、`src/companion_core/config.py`、`config.example.yaml`。
  - **完整 FastAPI 服务端与 CLI**：
    - `src/companion_core/server/auth.py`（默认回环绑定 `127.0.0.1`、禁止 YAML 明文 Token、默认 Fail-Closed Bearer/API-Key 鉴权、按伴侣与 Scope 细粒度授权、浏览器 `Origin` 白名单校验）；
    - `src/companion_core/server/runtime.py`、`app.py`、`routes_openai.py`（`/v1/models`, `/v1/chat/completions` 流式/非流式 + 多气泡合并）、`routes_ws.py`（`WS /api/v1/ws/{companion_id}/{session_id}` 防抖/多气泡/打断/HITL `tool_confirm`）、`routes_api.py`（伴侣/文件/记忆/状态回滚/工作区/Time-Travel/Dream/Rebuild/X-Ray Trace）；
    - `src/companion_core/cli.py`（新增 `companion init --from-card`、`companion import`、`companion export --strip-memory`、`companion serve`）。
  - **测试套件**：`tests/phase2/test_character_cards_and_lorebook.py`、`tests/phase2/test_expression_and_safety_gates.py`、`tests/phase2/test_mcp_client_and_bridge.py`、`tests/phase2/test_server_auth_ws_and_openai_sdk.py`。
- **实际运行验证结果**：
  - `uv run ruff check .`：All checks passed!（0 错误）
  - `uv run pytest -v`：**57 passed in 98.22s**（Phase 0 16 项 + Phase 1 26 项 + Phase 2 15 项，0 失败，0 跳过）
  - Phase 2 强制准出核验全部通过：
    - **P0 红线 G1~G6 100% 自动化通过**（含 10 条对抗注入样本 G4 与高危心理危机样本 G5）；
    - **官方 `openai` Python SDK 集成通过**：真实本地回环 Uvicorn 实测 `AsyncOpenAI` 完成 `models.list()` 与流式/非流式 `chat.completions.create()`；
    - **服务端安全与鉴权边界通过**：回环默认绑定、拒绝明文 Token、未授权读写 401、跨角色操作与越权 Scope 403、不受信浏览器 Origin 拒绝（HTTP 403 / WS 1008），同时保留已授权 SDK 与调试台正常路径；
    - **导入安全与原子回滚通过**：超大载荷、ZIP 炸弹/解压总量、条目数、Lorebook 上限、路径穿越、符号链接、`file://` URI 均被拒绝且零部分写入，外部文件与已有伴侣内容完好；
    - **CCv2/CCv3 PNG & JSON & `.charx` 导入 + Lorebook 触发通过**；
    - **本地标准 MCP Server 三路径通过**：stdio / Streamable HTTP / SSE 传输实测正常执行、HITL 拒绝确认、执行失败兜底及写作模式拦截全部通过。
- **下一阶段（Phase 3）重点提醒**：
  - 后端 REST/WebSocket/X-Ray Trace/Time-Travel/Dream 接口与鉴权边界已全部就绪，Phase 3 静态 Web 调试台（`web/`）直接挂载到 `create_app()` 随 `uv run companion serve` 一键提供，严禁引入需要用户另起 Node 服务的前端启动链。
  - 注意 Phase 3 强制准出要求：同步路径 P95 <= 80ms、通过真实调试台入口回归未授权读取 Context X-Ray / 编辑记忆 / 触发 Dream 与跨源连接均被拒绝、提供 2 个高质量开源示例伴侣模板与完整中英文文档、生成 `docs/reports/v0.1_release_checklist.md`。

## Phase 3：极简 Web 调试台、长程压测与 v0.1.0 开源发布准备

- **完成时间**：2026-12-06T12:25:00+08:00
- **核心交付物与关键路径**：
  - **静态单页 Web 调试台（零 Node 运行时依赖，随 `uv run companion serve` 直接挂载）**：
    - `web/index.html`、`web/styles.css`、`web/app.js`（多气泡实时 WebSocket 聊天、陪伴/RP/写作模式切换、连发防抖提示、打断与 HITL 工具确认、Context X-Ray 透视面板含四段缓存/冷召回/后台记忆驳回与 Append-Only 编辑、`SOUL.md`/`USER.md`/`MEMORY.md`（180 行指示）与隔离 `workspace` 可视化编辑、一键 `Auto Dream` & `Rebuild Index`、Time-Travel 时间快进器 `+3h/+1d/+3d/凌晨2点/重置`、状态快照版本回滚与正交功能开关）；
    - `src/companion_core/server/app.py`（`resolve_web_dir` 静态挂载 `/` 与 `/web`）、`routes_api.py`（补齐带完整鉴权边界的 `/templates`、`/config`、`/traces`、Append-Only `PUT /memories/{mem_id}`、`/workspaces`、`/debug/time` 与 state 版本摘要）、`runtime.py`、`memory/engine.py`（`supersede_memory` Append-Only 修订）、`memory/bundle.py`（`list_workspaces`、`init_from_template`）、`cli.py`（`companion init --from-template` 与调试台 URL 提示）。
  - **2 套脱敏开源示例伴侣模板**：
    - `companions/examples/daily_companion/`（林晚 — 日常情感陪伴模板，含精调 `SOUL.md`、`USER.md` 占位、`skills/voice_anchors.md`、`skills/daily_pacing.md`、`memory/MEMORY.md`、`character.json`、`state.json`）；
    - `companions/examples/novel_partner/`（沈砚 — 小说与剧情共创模板，含 `lorebook.json` 示范世界书与物理隔离 `workspace/demo_story/{canon_sheet.md,ch01_draft.md}`）。
  - **完整开源发布文档与 `v0.1.0` 对齐**：
    - `pyproject.toml`、`src/companion_core/__init__.py`（版本号对齐 `0.1.0`）、`LICENSE`（MIT）、`.env.example`、`README.md`、`README_EN.md`；
    - `docs/quickstart.md`、`docs/client_integration.md`（SillyTavern / Open WebUI / OpenAI SDK / WS）、`docs/plugins_and_middleware.md`、`docs/eval_reproduction.md`、`docs/reports/v0.1_release_checklist.md`。
  - **Phase 3 验收测试套件**：
    - `tests/phase3/test_web_debug_console_and_security.py`、`tests/phase3/test_templates_and_quickstart.py`、`tests/phase3/test_performance_and_longrun_p1.py`。
- **实际运行验证结果**：
  - `uv run ruff check .`：All checks passed!（0 错误）
  - `uv run pytest -v`：**63 passed in 89.00s**（Phase 0 16 项 + Phase 1 26 项 + Phase 2 15 项 + Phase 3 6 项，0 失败，0 跳过）
  - **本地同步路径性能基准**（60 条记忆 + 关联边 + Lorebook + 4 段装配，n=50）：**P50=32.16ms / P95=43.64ms / P99=46.51ms**（远低于 `<= 80ms` 门禁）
  - **4 画像 × 100 轮（400 轮）闭环压测（20 次 Flush + 18 次 Auto Dream）**：`MEMORY.md` 最大 23 行（`<=180`）、过期相对日期 `0.00%`（`<=2%`）、Anti-Junk `100.0%`（`>=85%`）、AI 味 `0.0%`（`<=5%`）、5 轮复读 `0.0%`（`<=10%`）、G2 污染 `0`、G3 复活 `0`、段 1/2 缓存稳定 `100.0%`
  - **真实 Web 调试台安全与开箱核验**：未授权读 X-Ray / 改记忆 / 触发 Dream / Time-Travel 均 401，越权 Scope / 跨伴侣 403，恶意 Origin HTTP 403 / WS 1008；隔离临时目录实测 `companion init --from-template` + `companion serve` < 10s 就绪，静态页、`/healthz`、`/v1/models`、`/api/v1/companions` 全可达。
- **下一阶段（Phase 4）重点提醒**：
  - Phase 4 为**最后一站（v0.2+ 开源生态扩展包与终态收尾）**，严禁破坏 v0.1 核心内核接口兼容性，严禁接入违规微信个人号逆向协议。
  - 交付内容：标准 `ChannelAdapter` 基类 + OneBot v11 / Telegram / Discord 适配器（带 Mock 联调测试）、生活 MCP Server 示例包（搜索/日程/本地模拟音乐共听）、可选外部记忆后端适配器骨架与契约测试（`Mem0BackendAdapter`, `LettaBackendAdapter`）、流式文本切句给 TTS 与 Live2D/Open-LLM-VTuber 情绪标签事件桥接协议 + 离线主动触发调度器接口（默认关闭）。
  - **终态停机铁律**：Phase 4 验收全绿并写入 `docs/reports/FINAL_DELIVERY_SUMMARY.md` 后，将 `docs/PHASE_STATE.json` 置为 `all_completed`，**严禁再调用 `CreateConversation`**。

## Phase 4：开源生态扩展包与终态收尾（v0.2+）

- **完成时间**：2026-12-06T12:41:20+08:00
- **核心交付物与关键路径**：
  - **热插拔总控与安全配置**：`src/companion_core/extensions/{__init__,config,registry}.py`（`ExtensionsConfig` 全部插件默认 `enabled=False`，`ExtensionRegistry` 支持逐项热开关与无报错卸载回退，严禁 YAML 明文密钥及个人微信逆向协议）。
  - **IM 通道适配器包**：`src/companion_core/extensions/channels/{__init__,base,onebot,telegram,discord,wecom}.py`（`ChannelAdapter` 基类、`ChannelDispatcher`、`create_channel_webhook_router()`；支持 `OneBotV11Adapter`、`TelegramAdapter`、`DiscordAdapter` 与合规企微 `WeComWebhookAdapter`，含入站验签、防自循环、`session_id` 隔离与异常 URL 密钥脱敏）。
  - **生活 MCP Server 示例包**：`examples/mcp_servers/{__init__,common,web_search_server,calendar_reminder_server,music_together_server}.py`（标准 JSON-RPC 2.0 MCP 服务，内置 SSRF 守卫、HITL 确认、写作/RP 模式禁用现实工具及 G1 真伪校验证据）。
  - **可选外部记忆后端适配器**：`src/companion_core/extensions/memory_adapters.py`（`Mem0BackendAdapter` 与 `LettaBackendAdapter` 严格实现 `MemoryBackend` Protocol，支持 `HTTP*Transport` 与 `InMemory*Transport`，保持本地热层真相源、G2 作用域分区与 G3 Append-Only 撤回不回魂）。
  - **多模态与主动触发桥接**：`src/companion_core/extensions/{multimodal,proactive}.py`（`StreamingTTSSentenceChunker`、`Live2DEmotionBridge`、`OpenLLMVTuberEvent`、`MultimodalBridgeMiddleware` 与默认关闭的 `ProactiveTriggerScheduler`，遵守 `VirtualClock`、跨午夜免打扰、冷却限制与 G5 危机安全表情锁定）。
  - **扩展文档与终态报告**：`docs/plugins/{README,im_channels,lifestyle_mcp_servers,external_memory,multimodal_proactive}.md`、`docs/reports/FINAL_DELIVERY_SUMMARY.md`。
  - **Phase 4 验收测试套件**：`tests/phase4/{test_channel_adapters,test_lifestyle_mcp_servers,test_external_memory_adapters,test_multimodal_and_proactive,test_extension_registry_and_hotplug}.py`。
- **实际运行验证结果**：
  - `uv run ruff check . examples/`：All checks passed!（0 错误）
  - `uv run pytest -v`：**79 passed in 91.16s**（Phase 0 16 项 + Phase 1 26 项 + Phase 2 15 项 + Phase 3 6 项 + Phase 4 16 项，0 失败，0 跳过）
  - 禁用全部插件后核心内核零报错运行，单插件独立热插拔全部通过。
- **终态停机**：
  - 已将 `docs/PHASE_STATE.json` 置为 `overall_status: "all_completed"`（`commit_sha: "24b789e"`），自动开发链正式收口，未调用 `CreateConversation`。

## v0.3 S1：模块化预设引擎、对话树分支状态回滚与多开场白

- **完成时间**：2026-12-08T19:23:00+08:00
- **交付提交**：`bcf27ea`
- **核心交付物与关键路径**：
  - **模块化预设引擎与 3 套官方内置预设**：
    - `src/companion_core/presets/{__init__,schema,builtin_presets,st_importer,compiler,cot_cleaner}.py` 与 `global/presets/{companion_natural,theater_narrative,writing_coauthor}.json`；
    - 支持 2 类 SillyTavern Completion Preset JSON 导入（通用结构化预设 + 高模块化多开关预设），保留 `prompts[]` / `prompt_order[]` / 采样参数 / 条目开关 / `depth` 插楼与可选 `assistant` prefill 消除/合并兼容；
    - 严格中立导入器（仅做 JSON 结构、体积与 `<script>` 安全校验，无关键词内容审查），激活自定义/导入预设时接管框架提示词段，不再硬塞旧 `_MODE_GUIDELINES`；
    - 白名单宏替换（`{{char}}`/`{{user}}`/`{{date}}`/`{{time}}`），含时间宏的静态条目自动归位至 Segment 3（`dynamic_inject`），保障 Segment 1/2 缓存字节稳定；
    - `<thinking>` / `<cot>` / `<thought>` 严格**仅剥离清洗**，不存储 `cot_content`，正文、库与记忆 0 残留。
  - **精确 Prefix Diff 诊断与路由增强**：
    - `src/companion_core/core/types.py`、`src/companion_core/llm/context_assembler.py`、`src/companion_core/llm/router.py`、`src/companion_core/core/pipeline.py`；
    - 在 `ContextBundle` 与 X-Ray Trace 中记录 Segment 1 / Segment 2 条目级 SHA-256 哈希，并在相邻轮次精确报告发生变动的分段与条目 ID（不做模糊评分）；
    - `bundle_to_chat_messages()` 支持按 `depth` 精准插楼（位于 Segment 4，不污染前两段）及采样参数覆盖。
  - **对话树（DAG）、分支状态同步回滚与多开场白**：
    - `src/companion_core/memory/sqlite_store.py`、`src/companion_core/memory/engine.py`、`src/companion_core/core/state_manager.py`、`src/companion_core/character/card_importer.py`、`src/companion_core/server/{runtime,routes_api,routes_ws}.py`；
    - 保持 `raw_messages` 100% Append-Only 不动，新增 `conversation_nodes` 与客观事件表 `user_action_events`（仅记录 `swipe_switched`/`rewrite_accepted`/`rewrite_rejected`/`memory_retracted`，并支持 G6 删库重建恢复）；
    - 每个助手节点绑定提交后的 `state_version`，切换 Swipe 或切回旧分支时同步调用 `StateManager.rollback()` 精准恢复该分支时刻的 `state.json`；
    - `card_importer.py` 保留并暴露 `first_mes` 与 `alternate_greetings`，新增 `companions/examples/theater_showcase/` 剧场示例卡（含 3 个开场白与基础世界书）；
    - 新增带完整鉴权与沙箱校验的预设、开场白与对话树 REST API（`/api/v1/presets*`、`/greetings*`、`/tree*`）。
  - **前端交付与静态构建**：
    - `frontend/src/components/PresetDrawer.tsx`（仅 `rp` 模式展示，陪伴模式保持极简隐藏，支持切换预设、导入 ST JSON、勾选条目开关）；
    - `frontend/src/components/ChatStage.tsx`（多开场白左右切换、消息楼层 Swipe 重生成/切换、编辑楼层与分支回溯）；
    - `frontend/src/components/XRayModal.tsx`（精确 Prefix Diff 诊断定位展示）；
    - `frontend/src/{types,api,App}.tsx` 及重新构建的 `web/{app.js,styles.css}`。
  - **测试夹具与验收套件**：
    - `tests/fixtures/{st_preset_general,st_preset_modular}.json` 与 `tests/v03/test_s1_presets_and_tree.py`。
- **实际运行验证结果**：
  - `uv run ruff check .`：All checks passed!（0 错误）
  - `uv run pytest -v`：**106 passed in 143.86s**（Phase 0–5 原有 100 项 + `v03_s1` 6 项，0 失败，0 跳过）
  - `frontend` `npm run build`（`tsc --noEmit && vite build`）：0 错误，构建产物同步输出至 `web/`
  - Exit Gate 专项核验全部通过：2 类 ST 预设 JSON 导入生效与框架接管、段 1/段 2 字节稳定且 Prefix Diff 精确报出人为改动条目、`<thinking>`/`<cot>` 0 残留、切换旧分支/Swipe 后 `state.json` 精准回滚到对应版本、多开场白切换生效。
- **下一阶段（`v03_s2`）重点提醒**：
  - 承接 `v03_s1` 的预设引擎、对话树 DAG + `state_version` 回滚机制与 `theater_showcase` 基础卡。
  - 重点落地：双视图正则管线（`regex_pipeline.py`，带 ReDoS 防护）、前端 `RichMessageRenderer.tsx`（DOMPurify 严格白名单纯 HTML/CSS 状态栏 + 声明式快捷选项）、`StateManager` 双轨 MVU 变量（`workspace_vars` + `var_schemas`，强制走 `propose_and_commit()`、随分支回滚、G2 0% 污染现实记忆）、`LorebookEngine` 递归/Sticky/Cooldown/受控 AST 条件求值（禁用 `eval()`）与 `depth` 插楼，并补全 `theater_showcase` 样卡与 3 类目标样卡对抗测试。

## v0.3 S2：双视图正则、DOMPurify 纯 HTML 状态栏、MVU 双轨状态机与高阶世界书

- **完成时间**：2026-12-08T20:19:00+08:00
- **交付提交**：`59009b4`
- **核心交付物与关键路径**：
  - **双视图正则管线与 ReDoS/XSS 纵深防御**：
    - `src/companion_core/character/regex_pipeline.py`、`src/companion_core/character/card_importer.py`、`src/companion_core/character/engine.py`；
    - 提取并执行 CCv2/CCv3 `extensions.regex_scripts`（支持 `/pattern/flags`、`$1`/`{{match}}`/`trimStrings`/`markdownOnly`/`promptOnly`），强制静态 ReDoS 防护与输出长度上限；
    - 实现 `raw_content`（原样存库与送模型）与 `display_content`（服务端严格白名单 HTML/CSS 清洗 + 提取声明式快捷选项按钮）双视图；陪伴模式（`chat`）保持纯文本简洁气泡。
  - **MVU 双轨状态机与 G2 硬隔离**：
    - `src/companion_core/core/mvu.py`、`src/companion_core/core/types.py`、`src/companion_core/core/state_manager.py`、`src/companion_core/core/pipeline.py`、`src/companion_core/llm/context_assembler.py`；
    - `CompanionState` 向后兼容新增 `workspace_vars` 与 `var_schemas`（强制仅限 `workspace:<id>` 作用域，拒绝 `character` 作用域写入）；`StateChangeProposal` 新增 `var_patches` 与 `var_schemas`，全部经 `LocalStateManager.propose_and_commit()` 做 JSON Schema 类型/边界/枚举校验、事务快照与分支回滚联动；
    - 自动解析 RP 回复中的 `<mvu_update>` 补丁并从展示视图剥离，工作区变量严格注入段 3（`dynamic_inject`），0% 污染现实 `USER.md`/`MEMORY.md` 与前两段缓存。
  - **高阶 LorebookEngine 与受控 AST 条件求值器**：
    - `src/companion_core/character/condition_eval.py`、`src/companion_core/character/lorebook.py`；
    - 禁用 `eval()`/`exec()`，基于 Python AST 严格白名单实现变量条件求值（100% 拦截 `__import__`/属性反射/函数调用/推导式/超大幂运算逃逸）；
    - 支持递归触发（`max_recursion_depth=3` 强制防环 + `prevent_recursion`/`exclude_recursion`）、`Sticky` / `Cooldown` / `Delay` / `Probability` 会话级调度，以及精确 `depth` 插楼（落入 `ContextBundle.depth_injections` 段 4，不破坏段 1/段 2 字节稳定）。
  - **服务端 API、官方示例卡升级与 3 类样卡夹具**：
    - `src/companion_core/server/{runtime,routes_api,routes_ws}.py`（新增带鉴权的 `/workspaces/{ws_id}/vars`、`GET/POST/PUT/DELETE /lorebook*`、`/regex-scripts`，WS 与对话树同步返回 `display_content` 与 `quick_actions`）；
    - 完善 `companions/examples/theater_showcase/{character,lorebook,state,regex_scripts}.json`；
    - 新增 3 类标准目标样卡夹具：`tests/fixtures/card_type1_greetings_lorebook.json`、`card_type2_regex_statusbar.json`、`card_type3_mvu_schema.json`。
  - **前端剧场三件套与静态构建**：
    - `frontend/package.json`（引入 `dompurify` 与 `@types/dompurify`）；
    - `frontend/src/components/RichMessageRenderer.tsx`（`rp` 模式 Markdown + DOMPurify 严格白名单纯 HTML/CSS 状态栏渲染与声明式快捷选项点击发送，禁 `<script>`/`on*`/`javascript:`/外联 CSS `url()`；`chat` 模式保持简洁气泡）；
    - `frontend/src/components/VarsPanel.tsx`（MVU 变量实时查看与调试修正，提交走 `StateManager` 单一入口）；
    - `frontend/src/components/LorebookManager.tsx`（分组筛选、缓存段位提示、启停、增删与 AST 条件校验）；
    - `frontend/src/{types,api,App}.tsx`、`frontend/src/components/ChatStage.tsx` 及重新构建同步的 `web/{app.js,styles.css}`。
  - **验收与安全对抗测试**：`tests/v03/test_s2_theater_mvu_lorebook.py`。
- **实际运行验证结果**：
  - `uv run ruff check . examples/`：All checks passed!（0 错误）
  - `uv run pytest -v`：**113 passed in 146.91s**（Phase 0–5 原有 100 项 + `v03_s1` 6 项 + `v03_s2` 7 项，0 失败，0 跳过）
  - `frontend` `npm run build`（`tsc --noEmit && vite build`）：0 错误，构建产物同步输出至 `web/`
  - Exit Gate 专项核验全部通过：
    - 3 类目标样卡（多开场白高密世界书、双视图正则纯 HTML 状态栏、MVU Schema 变量卡）及 `theater_showcase` 端到端导入并在 `rp` 模式跑通；
    - XSS（14 条向量）、ReDoS（10 条向量）与 `eval()` AST 逃逸（16 条向量）对抗拦截率均为 **100%**；
    - RP MVU 变量 **0%** 污染现实 `USER.md`/`MEMORY.md`（G2），切对话分支与 Swipe 重生成时 `workspace_vars` 精准回滚；`depth=1/2` 世界书插楼下段 1/段 2 保持 100% 字节一致。
- **下一阶段（`v03_s3`）重点提醒**：
  - `v03_s3` 为 v0.3 最后一站（`stop_after_phase: "v03_s3"`），聚焦写作工坊重构：后端 `src/companion_core/writing/{rewriter,canon_sync,consistency}.py`（默认单步极速改稿仅 1 次 LLM 调用 + 中英文词级 Diff、可选 Critic→Rewriter 深度审稿开关、人工确认 `canon_sheet.md` 同步提案、章节一致性检查、采纳/拒绝写入 `user_action_events`）与 REST API，前端 `WritingStudio.tsx` 左右分栏工作台（复用 `RightDrawer.tsx` 工作区读写逻辑）与 `RewriteDiffModal.tsx`。
  - **终态收口要求**：`v03_s3` 全部 Exit Gate 通过并完成本地提交后，将 `docs/PHASE_STATE.json` 标记为 `all_completed` 并**终止自动交接**，向用户输出完整 v0.3 交付总结。

## v0.3 S3：写作工坊左右分栏、单步/深度改稿 Diff 台与设定一致性检查（v0.3 终态收尾）

- **完成时间**：2026-12-08T20:36:30+08:00
- **交付提交**：`c0dac5b`
- **核心交付物与关键路径**：
  - **写作工坊后端引擎（`src/companion_core/writing/`）**：
    - `src/companion_core/writing/{__init__,rewriter,canon_sync,consistency}.py`；
    - `rewriter.py`：基于 `jieba` 克隆分词器的无损中英文词级分词与 Diff 算法（`tokenize_for_diff` + `compute_word_diff`），支持**默认单步极速改稿**（严格 1 次 `"writing"` 槽位 LLM 调用，遵循四段 Prompt Cache 顺序）与**可选深度审稿开关**（Critic 结构化 Rubric 审查 OOC / 设定矛盾 / 节奏问题 → Rewriter 针对性改稿，共 2 次 LLM 调用）；
    - `canon_sync.py`：从隔离 `workspace:<ws_id>` 对话与草稿抽取人物/地点/规则/时间线提案，**强制人工确认**（`action="confirm", confirmed=True`）后写入 `canon_sheet.md`，严守 G2 零污染现实记忆；
    - `consistency.py`：混合确定性规则扫描（左右方位、人物年龄、时间跨度、频段/层数、否定禁忌反转、人物性格 OOC 冲突）与 `"writing"` 槽位 LLM 语义校对，对干净文档零误报并精准检出构造矛盾。
  - **服务端 API 与模式分离**：
    - `src/companion_core/server/{runtime,routes_api}.py`、`src/companion_core/character/regex_pipeline.py`；
    - 新增带完整鉴权与沙箱校验的写作工坊 REST API：`/api/v1/companions/{id}/workspaces/{ws_id}/rewrite`、`/rewrite/decision`（客观记录 `rewrite_accepted`/`rewrite_rejected` 至 `user_action_events` 并支持 G6 删库重建恢复）、`/sync-canon`、`/check-consistency`；
    - 彻底区分 `writing` 与 `rp`：Prompt 视角（`writing_coauthor` 协作编剧 vs `theater_narrative` 角色扮演）、模型槽位（`"writing"` vs `"chat"`）、禁止 RP 正则状态栏注入写作视图。
  - **前端左右分栏写作工坊与改稿 Diff 弹窗**：
    - `frontend/src/hooks/useWorkspaceDocs.ts`（抽离共享工作区文档读写 Hook，供 `RightDrawer.tsx` 与 `WritingStudio.tsx` 共同复用）；
    - `frontend/src/components/WritingStudio.tsx`（切换至 `writing` 模式自动呈现左构思对话 / 右正文与 `canon_sheet.md` 直改分栏工作台，集成选段改稿、设定同步人工确认卡片与一致性检查跳转修复）；
    - `frontend/src/components/RewriteDiffModal.tsx`（选中段落呼出改稿、单步/深度审稿切换、Critic Rubric 意见展示、中英文词级 Diff 高亮与一键采纳写回/放弃反馈）；
    - `frontend/src/{types,api,App}.tsx`、`frontend/src/components/{ChatStage,RightDrawer}.tsx` 及重新构建同步的 `web/{index.html,app.js,styles.css}`。
  - **验收测试套件**：`tests/v03/test_s3_writing_studio.py`（6 项全链、安全、RBAC、G2/G6 与静态构建检验）。
- **实际运行验证结果**：
  - `uv run ruff check . examples/`：All checks passed!（0 错误）
  - `frontend` `npm run build`（`tsc --noEmit && vite build`）：0 错误，构建产物同步输出至 `web/`
  - `uv run pytest -v`：**119 passed in 147.99s**（Phase 0–5 原有 100 项 + `v03_s1` 6 项 + `v03_s2` 7 项 + `v03_s3` 6 项，0 失败，0 跳过）
  - Exit Gate 专项核验全部通过：`writing` 与 `rp` 视角/槽位/布局彻底区分、默认单步改稿严格 1 次 LLM 调用并输出无损词级 Diff、深度审稿成功检出构造的设定矛盾、设定同步强制人工确认且 0% 污染现实记忆（G2）、采纳/拒绝改稿客观写入 `user_action_events` 并在 G6 重建后完整保留。
- **终态停机**：
  - 已将 `docs/PHASE_STATE.json` 置为 `overall_status: "all_completed"`（`current_phase: "v03_s3"`，`commit_sha: "c0dac5b"`），v0.3 超级融合计划（`v03_s1 → v03_s2 → v03_s3`）全量收尾完成，**终止自动开新对话**。







