# AGENTS.md — Companion Core 开发规范与自动分阶段协作约束

> 本文件为仓库根目录常驻规则，适用于 `D:\companion-core` 内所有开发与自动化阶段对话。任何 Agent 在动手改代码前必须先遵守本规范。

## 1. 项目定位与已锁定技术栈

- **项目定位**：GitHub 开源、本地优先（Local-First）、可自托管的情感陪伴与创作 Agent 框架（Companion Cognitive Core / Soul Engine），非中心化商业 SaaS。
- **锁定技术栈**：
  - Python **3.11+** + **`uv`**（统一依赖与虚拟环境管理）
  - **FastAPI** + **WebSocket** + **Pydantic v2** + **asyncio**
  - 本地默认存储：**Markdown 真相源**（`SOUL.md` / `USER.md` / 薄 `MEMORY.md` / `journal/` / `workspace/`）+ **单文件 SQLite（WAL）** + **FTS5（Jieba 中文分词 + 自定义词典）** + 可选 **`sqlite-vec`**（缺失时自动优雅降级）
  - 评测与测试：`pytest` + `pytest-asyncio` + 内置 `companion eval` CLI
- **权威文档（唯一真相源，严禁偏离）**：
  - 决策基线：`docs/00_DECISIONS_LOG.md`
  - 总体架构与 SQLite Schema：`docs/01_master_architecture_design_V1.1.md`
  - 接口契约、P0/P1 验收与路线图：`docs/02_interfaces_acceptance_and_phases_V1.0.md`
  - 详细规范与分阶段检查单：`docs/03_AGENT_RULES_AND_PHASE_CONSTRAINTS.md`
  - 当前阶段状态机：`docs/PHASE_STATE.json`

---

## 2. 不可违背的开发边界（Hard Boundaries）

### 2.1 架构红线（禁止越界）
1. **记忆范式红线**：严禁退化为纯传统 RAG。必须坚持“热层常驻（`SOUL.md` + `USER.md` + `<=180` 行薄 `MEMORY.md` + `state.json`）+ 温层整理（`Pre-Compaction Flush` + `Auto Dream`）+ 冷层按需混合检索与 1~2 跳边扩散”。
2. **零运维本地优先**：严禁在默认启动路径引入 Docker、PostgreSQL、Redis、Neo4j、Qdrant 等外部服务依赖；外部记忆后端仅允许作为可选插件实现 `MemoryBackend` 协议。
3. **单一状态写入入口**：情绪依据、承诺、关系阶段/阻力状态**只能**通过 `StateManager.propose_and_commit()` 写入（带会话锁与版本快照），禁止其他模块绕过直写 `state.json`。
4. **Prompt Cache 四段铁律**：`ContextBundle` 必须严格按 `static_prefix` → `semi_static_hot` → `dynamic_inject` → `recent_window` 顺序拼装，禁止将时间戳、瞬时状态或冷召回证据插入前两段。
5. **三层事实与作用域硬隔离**：严禁小说/RP 工作区草稿写入现实 `USER.md` 或 `MEMORY.md`；严禁跨角色记忆串台；原始消息与记忆演进必须 Append-Only（通过 `valid_until` / `superseded_by` 失效，禁止静默物理覆盖历史）。
6. **功能开关保持正交**：`relationship_friction`（关系阻力）、`character_lorebook`（角色背景导入）、`multi_bubble_pacing`、`mental_crisis_guard` 必须配置化可开关，禁止硬编码写死；叙事默认以用户为中心（`USER.md` 优先）。
7. **工具与安全底线**：未收到 MCP 成功回执前严禁宣称操作成功；召回记忆必须包裹 `<memory_context trust="data_only">` 防注入边界；API 密钥仅读环境变量/`.env`，严禁写入代码、日志或 Prompt。

### 2.2 工程与自律红线
1. **禁止篡改验收标准**：严禁为让测试通过而删弱断言、跳过失败用例或伪造评测数据。
2. **禁止跳阶段与超范围膨胀**：每次对话**只负责 `docs/PHASE_STATE.json` 中指定的当前阶段**，严禁提前开发后续阶段的业务功能（允许预留干净接口/Stub）。
3. **禁止越权与危险操作**：严禁修改系统/宿主权限配置来强行开启 Turbo，严禁自动执行 `git push` 或向仓库外任意目录写入文件，严禁在 Phase 4 接入存在封号风险的微信个人号逆向协议。

---

## 3. 分阶段开发约束总览（Phase 0 ~ Phase 4）

> 详细交付清单与检查项见 `docs/03_AGENT_RULES_AND_PHASE_CONSTRAINTS.md`。

| 阶段 | 核心边界与唯一焦点 | 严禁提前越界事项 | 硬性准出条件（Exit Gate） |
|---|---|---|---|
| **Phase 0** | `uv` 工程骨架、配置 Schema、Soul Bundle 读写、SQLite 全套 DDL + Jieba FTS5 + `sqlite-vec` 降级 + 边查询、`StateManager`、8 钩子管线、防抖、`Anti-Junk Gate`、虚拟时钟、`MockModelRouter` 与离线测试骨架 | 禁止调用真实外部 LLM API；禁止写前端 UI；禁止实现 MCP 真实连接或 CCv3 解析 | `uv run pytest` 全绿；验证 G2 隔离、G3 纠错失效、G6 删库重建与状态回滚、Prefix Cache 段1/2 100% 字节稳定、防抖聚合 |
| **Phase 1** | 真实异构 `ModelRouter`、`Pre-Compaction Flush`、`Auto Dream`、三级遗忘再巩固、R1 vs R2 / 预检索 vs Agentic / `persona_note` 对照实现、角色去 AI 味候选实现、完整 `eval` CLI（12 诊断集 + AI 味黑名单 + 50~100 轮 User Simulator + 盲评导出） | 禁止硬编码锁定单一记忆路线或单一厂商模型；禁止开发 Web UI | Mock 跑通全套 `eval` 流水线；若有真实 API Key 则跑完对照实验输出《Phase 1 选型结论报告》并更新默认配置；**若缺失真实 API Key 则暂停自动交接并汇报用户** |
| **Phase 2** | CCv2/CCv3（PNG/JSON/`.charx`）+ Lorebook 引擎、对话式创建角色、`relationship_friction` 开关模块、分条气泡节奏、反复读监控、标准 MCP Client（含真实性校验与确认回调）、心理危机温和破壁、FastAPI WS + **OpenAI 兼容接口（`/v1/models`, `/v1/chat/completions`）**、导入/脱敏导出 CLI | 禁止过度设计复杂前端；禁止引入外部数据库 | **P0 红线 G1~G6 100% 自动化通过**；实测 OpenAI SDK 流式接入通过；CCv3 + Lorebook 导入测试通过；至少 1 个本地/模拟 MCP Server 端到端通过 |
| **Phase 3** | 轻量静态 Web 调试台（聊天气泡 / Context X-Ray / 记忆与工作区编辑 / 手动 Dream / 时间快进）、2 个高质量示例伴侣模板（陪伴 + 写作）、中英文 `README.md` / 插件开发文档 / `config.example.yaml`、长程压测回归与 `v0.1.0` 发布准备 | 禁止引入需要用户单独运行 Node/构建链的前端启动流程（必须静态打包随 `companion serve` 一键启动） | 干净环境验证 3 分钟开箱启动；本地同步路径 P95 <= 80ms；100 轮闭环回归满足 P1 指标；打本地 `v0.1.0` 验收记录 |
| **Phase 4** | 官方标准生态插件包与适配层：IM 通道适配器骨架与测试（OneBot/Telegram/Discord）、标准生活 MCP 示例（搜索/时间/本地音乐模拟）、可选外部记忆插件接口示例（Mem0/Letta Adapter）、流式语音/Live2D 桥接协议与示例 | 禁止破坏 v0.1 核心内核接口兼容性；禁止接入违规个人号逆向协议；**禁止在 Phase 4 后继续自动开启新对话** | 所有 Phase 0~3 回归测试保持 100% 绿灯；各插件可独立启用/禁用；完成 `docs/PHASE_STATE.json` 终态标记 `all_completed` 并结束自动链 |

---

## 4. 自动分阶段开发与新对话交接协议（Phase 0 → Phase 4）

当 `docs/PHASE_STATE.json` 中 `"auto_handoff_enabled": true` 时，每个阶段的 Agent 必须严格按以下顺序执行，并在需要交接时先激活本地 Skill：`.agents/skills/phase-handoff/SKILL.md`。

1. **启动自检**：对话开始先读取 `docs/PHASE_STATE.json` 与 `docs/HANDOFF_LOG.md`，确认自己负责的 `current_phase` 及上一阶段遗留备注，严禁偏离。
2. **闭环验证**：完成本阶段所有编码后，必须运行全套单元测试、集成测试与本阶段 Exit Gate 核验，输出真实命令执行结果（不得臆测“应该通过”）。
3. **本地存档**：
   - 更新 `docs/PHASE_STATE.json`（标记本阶段 `completed`，推进 `current_phase` 为下一阶段，记录验证摘要与唯一 `handoff_token` 防重）。
   - 在 `docs/HANDOFF_LOG.md` 追加本阶段完成清单、关键文件、验证数据与下阶段注意事项。
   - 若当前目录已初始化 Git，执行本地 `git add` + `git commit`（严禁 `git push`）。
4. **自动开启下一阶段新对话**：
   - 仅当 **本阶段 Exit Gate 全部通过** 且 **当前阶段不是 Phase 4** 且 **不存在需要人工介入的阻断项**（如 Phase 1 缺少真实 API Key）时，调用 Antigravity 本地 `ConversationService/CreateConversation` 接口创建下一阶段新对话。
   - 请求必须携带 `"projectId": "$ANTIGRAVITY_PROJECT_ID"`、清晰标题（如 `[Companion Core] Phase 1: 真实模型接入与双核心选型`）、标签 `["companion-core", "auto-dev", "phase-1"]` 与标准阶段启动 Prompt。
5. **关于 Turbo 权限继承（重要边界说明）**：
   - `ConversationService/CreateConversation` 接口**不提供**修改权限模式的参数，Agent **严禁**试图篡改宿主配置绕过权限。
   - 请由用户在 Antigravity **Project Settings（项目 `D:\companion-core`）** 中一次性将 **Auto-Execution Policy** 设为 **Turbo / Always Proceed**；由于每次交接均在同一 `projectId` 下创建新对话，所有新对话将**自动合法继承项目的 Turbo 权限**。
6. **熔断与停机规则**：
   - 同一问题连续尝试修复 **3 次** 仍失败 → 立即停止，将 `PHASE_STATE.json` 状态置为 `blocked`，写入详细排障上下文后汇报用户，**禁止**强行开启下一阶段对话。
   - Phase 4 验收通过并写完最终交付总结后 → 将状态置为 `all_completed`，**终止自动开新对话**。
