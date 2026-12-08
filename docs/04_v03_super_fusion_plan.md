# Companion Core v0.3 超级融合决策书与实施规范（S1–S3）

> **文档状态**：已由用户审阅确认（2026-12-08），作为 `v03_s1 → v03_s2 → v03_s3` 自动分阶段开发的唯一权威实施依据。
> **架构基线**：严格继承 [AGENTS.md](../AGENTS.md)、[docs/00_DECISIONS_LOG.md](./00_DECISIONS_LOG.md)、[docs/01_master_architecture_design_V1.1.md](./01_master_architecture_design_V1.1.md) 与 [docs/02_interfaces_acceptance_and_phases_V1.0.md](./02_interfaces_acceptance_and_phases_V1.0.md)。

---

## 1. 不可违背的融合红线

1. **Prompt Cache 四段铁律**：`static_prefix`（段 1）与 `semi_static_hot`（段 2）在常规对话轮次必须保持 **100% 字节稳定**；任何动态预设、时间宏、变量状态、动态世界书严禁污染前两段。
2. **单一状态写入入口**：陪伴内置情感状态与 RP 卡自定义 MVU 变量，**全部强制走** `LocalStateManager.propose_and_commit()`（事务锁 + Schema 校验 + 版本快照 + Append-Only 归档）。
3. **作用域硬隔离（G2）**：`rp` 与 `writing` 的剧情变量、世界书、草稿、重写记录**绝对禁止**写入现实 `USER.md` / `MEMORY.md`，并保持现实生活 MCP 工具禁用。
4. **框架中立与安全边界**：
   - 官方内置预设**只包含中立高质量叙事与工程规则，绝不内置任何破限/绕过安全审核内容**；
   - 预设导入器保持中立通用（仅做 JSON 格式、体积上限与 ReDoS/XSS 校验，不做内容关键词审查），并在启用自定义/导入预设时由激活预设接管框架提示词段，避免与旧 `_MODE_GUIDELINES` 打架；
   - 严禁无沙箱 `<script>` 注入或裸 `eval()`；保持零外部数据库/Docker 依赖。
5. **全量向后兼容**：现有 `Phase 0 ~ Phase 5` 全部自动化测试 100% 保持绿灯；旧版伴侣目录（如 `companions/linwan`）无需手动迁移即可直接打开。

---

## 2. 首版锚定兼容范围与内置资产

### 2.1 首版承诺兼容的外部标准（固化合成测试样板于 `tests/fixtures/`）
- **2 类 ST 预设 JSON**：
  1. **通用结构化 Completion Preset JSON**：`prompts[]` + `prompt_order[]`、`role`（`system/user/assistant`）、条目 `enabled` 开关、采样参数、`assistant` prefill 消除/合并兼容、`<thinking>`/`<cot>` **仅剥离清洗**。
  2. **高模块化多开关预设 JSON**：多条目开关分类、文风切换、跨模块优先级规则、精确 `depth` 插楼。
  - *首版不做*：依赖改写酒馆浏览器 DOM 或劫持请求编码的 TavernHelper 外部 JS 脚本。
- **3 类角色卡形态**：
  1. **多开场白 + 高密度世界书卡**：CCv2/CCv3（PNG/JSON/`.charx`）、`first_mes` + `alternate_greetings` 多开局切换、递归世界书（`max_recursion_depth=3` 防环）、Sticky/Cooldown、精确 `depth` 插楼。
  2. **正则 + 纯 HTML/CSS 状态栏卡**：提取 `extensions.regex_scripts`，经 **DOMPurify 白名单静态安全渲染** 展示纯 HTML/CSS 状态栏与小剧场卡片（禁 `<script>`、禁 `on*`、禁外联），支持声明式快捷选项按钮。
  3. **MVU 结构化变量大卡**：卡声明 JSON Schema 自定义变量表，走 `StateManager.propose_and_commit()` 校验落盘、随分支回滚，并以安全 AST 表达式门控世界书触发（禁用 `eval()`）。
  - *首版不做*：强依赖 `<iframe allow-scripts>` 执行任意社区 JS 的重型交互卡。

### 2.2 仓库官方内置资产（非外部导入）
- **3 套官方内置预设**（存放于 `global/presets/*.json`）：
  1. `companion_natural.json`（💬 陪伴模式默认）：用户中心、工具真实性、去 AI 味（禁动作括号/旁白/三段式/说教）、微信口语短句、隐式续聊与时间差承接。
  2. `theater_narrative.json`（🎭 剧场/RP 模式默认）：跨模块优先级协调（`安全红线 > 角色卡 > 触发世界书 > 文风`）、反八股文学润色、禁媚 user / 禁替用户发言、多档文风开关、可选 `<thinking>` 隐藏推演（仅剥离清洗）、MVU 状态协议条目。
  3. `writing_coauthor.json`（✍️ 写作工坊默认）：明确跳出第一人称的协作编剧视角、`canon_sheet.md` 真相源约束、落地改稿规范与结构化修订输出契约。
- **3 张官方内置示例角色卡**（存放于 `companions/examples/`）：
  1. 保留 `daily_companion`（林晚 — 💬 陪伴模式示例）；
  2. 保留 `novel_partner`（沈砚 — ✍️ 写作工坊示例，含 `workspace/demo_story/`）；
  3. 新增 `theater_showcase`（🎭 剧场/RP 全功能示例卡：3 个开场白 + 递归与条件门控世界书 + MVU 变量表 + 双视图正则纯 HTML/CSS 状态栏与快捷选项；`v03_s1` 先落多开场白与基础结构，`v03_s2` 补全正则状态栏与 MVU 联动）。

---

## 3. 三模式差异化契约

| 维度 | 💬 陪伴模式 (`chat`) | 🎭 剧场 / RP 模式 (`rp`) | ✍️ 写作工坊 (`writing`) |
|---|---|---|---|
| **核心视角** | 真人陪伴者（用户中心） | 沉浸式角色/叙事演绎 | 协作编剧/合著者（跳出第一人称） |
| **界面默认态** | 极简微信气泡（隐藏 RP 控件） | 剧场主舞台 + 右上角预设/变量/世界书抽屉 | **左右分栏**：左构思对话 / 右正文与 `canon_sheet.md` 直改（复用 `RightDrawer.tsx` 现有工作区读写逻辑） |
| **提示词与 CoT** | `companion_natural.json` | 模块化预设引擎 + ST JSON 导入 + `<thinking>`/`<cot>` **仅剥离清洗** | `writing_coauthor.json` |
| **对话与状态** | 防抖连发 + 分条气泡 + 内置情感状态/阻力 + 生活 MCP | **多开场白切换 + Swipe 重生成 + 编辑楼层 + 对话树分支与状态同步回滚** + MVU 变量 | 章节草稿管理 + **默认单步改稿（选段→修订稿→词级 Diff→采纳）** + **按需开启深度审稿（Critic→Rewriter）** + 设定同步与一致性检查 |
| **世界书与渲染** | 仅轻量背景，纯文本气泡 | 完整 Lorebook + 双视图正则 + DOMPurify 纯 HTML/CSS 状态栏与声明式快捷选项 | 设定集与世界书联动引用，Markdown 直改 |
| **安全隔离** | 读写现实 `USER.md`/`MEMORY.md` | 严守 G2：RP 变量/世界书/剧情 **0% 污染** 现实记忆，禁用生活 MCP | 严守 G2：草稿/设定集 **0% 污染** 现实记忆，禁用生活 MCP |

---

## 4. 分阶段实施规范与硬性 Exit Gate

### 阶段 `v03_s1`：模块化预设引擎 + 对话树（含分支状态回滚）+ 多开场白

- **后端交付**：
  1. `src/companion_core/presets/`（`schema.py`, `builtin_presets.py`, `st_importer.py`, `compiler.py`, `cot_cleaner.py`）与 `global/presets/*.json` 3 套内置预设初始化逻辑：
     - `PresetBundle` / `PresetEntry`（`entry_id`, `name`, `role`, `placement: static_prefix | dynamic_inject | depth_message`, `depth`, `order`, `enabled`, `mode_scope`, `content`）；
     - 标准 ST Completion Preset JSON 导入器（解析 `prompts[]` / `prompt_order[]` / 采样参数 / 条目开关 / `depth`）与白名单宏替换（`{{char}}`, `{{user}}`, `{{date}}`, `{{time}}`；含时间宏自动归位动态段防破坏缓存）；
     - 激活自定义/导入预设时接管框架提示词段，不再硬塞旧 `_MODE_GUIDELINES`；
     - `router.py` 支持 `ContextBundle.depth_injections` 按 `depth` 精准插楼及可选 `assistant` prefill 兼容转换；
     - `<thinking>` / `<cot>` 仅剥离清洗（不存 `cot_content`，0 残留于正文、库与记忆）。
  2. **精确 Prefix Diff 诊断**：在 `ContextBundle` / X-Ray Trace 中记录 Segment 1 / Segment 2 条目级哈希，若相邻轮次发生字节变动，直接报告**哪一段、哪一个条目**导致变动（不做模糊评分）。
  3. **对话树（DAG）+ 分支状态强一致回滚 + 客观事件表**：
     - 保持 `raw_messages` 原表 Append-Only 不动，在 `sqlite_store.py` 增量新增 `conversation_nodes`（含 `node_id`, `parent_node_id`, `session_id`, `scope`, `role`, `content`, `swipe_group_id`, `swipe_index`, `is_active`, `state_version`, `created_at`）与 `user_action_events`（仅客观记录 `swipe_switched` / `rewrite_accepted` / `rewrite_rejected` / `memory_retracted`，不做 Reward 解释与在线 RL）；
     - 支持多开场白（`first_mes` + `alternate_greetings`）、Swipe 重生成、编辑任意楼层与切换分支；
     - **核心硬性要求**：每个助手节点绑定提交后的 `state_version`；切换 Swipe 或切回旧分支时，同步调用 `StateManager.rollback()` 精准恢复该分支时刻的 `state.json`。
  4. `card_importer.py` 保留并暴露 `first_mes` 与 `alternate_greetings`；新增 `companions/examples/theater_showcase` 基础卡（含 3 个开场白）。
  5. REST / WS API：预设列表/导入/切换/条目开关 API、开场白列表与切换 API、对话树查询/Swipe/编辑/分支切换 API。
- **前端交付**：
  - `PresetDrawer.tsx`（仅 `rp` 模式或手动展开时显示，陪伴模式保持极简隐藏）：切换预设、导入 ST JSON、勾选条目开关；
  - `ChatStage.tsx`：多开场白左右切换、消息楼层 Swipe 重生成/切换、编辑楼层与分支回溯；
  - `XRayModal.tsx`：展示精确 **Prefix Diff** 诊断定位；
  - 运行前端构建确保静态资源同步无报错。
- **Exit Gate（全部必须实测通过）**：
  1. `uv run ruff check .` 0 错误；
  2. `uv run pytest -v`（含 `tests/v03/test_s1_presets_and_tree.py` 及原有 Phase 0–5 全量测试）100% 通过；
  3. 前端 `npm run build` / TypeScript 类型检查通过；
  4. 专项断言通过：2 类 ST 预设 JSON 导入生效、段 1/段 2 字节稳定且 Prefix Diff 精确报出人为改动条目、`<thinking>`/`<cot>` 0 残留、**切换旧分支后 `state.json` 精准回滚到该分支版本**、多开场白切换生效。

---

### 阶段 `v03_s2`：剧场核心（双视图正则 + DOMPurify 纯 HTML 状态栏 + MVU 双轨状态机 + 高阶世界书）

- **后端交付**：
  1. `src/companion_core/character/regex_pipeline.py`：提取并执行 CCv2/CCv3 `extensions.regex_scripts`（强制 ReDoS 防护），实现 `raw_content`（发模型/存库）与 `display_content`（前端展示）双视图。
  2. `StateManager` 双轨 MVU 状态机：在 `CompanionState` 向后兼容新增 `workspace_vars` 与 `var_schemas`（按 `workspace:<id>` 隔离）；`StateChangeProposal` 新增 `var_patches`，经 `propose_and_commit()` 做 JSON Schema 校验、边界检查、事务快照与分支回滚联动；严守 G2 隔离 0% 污染现实 `USER.md`/`MEMORY.md`。
  3. `LorebookEngine` 高阶增强：递归触发（`max_recursion_depth=3` 防环）、Sticky / Cooldown / Delay / Probability、受控 AST 表达式条件求值器（基于 `workspace_vars`，**禁用 `eval()`**）、精确 `depth` 插楼（不破坏段 1/段 2 缓存）。
  4. 完善 `companions/examples/theater_showcase`（补全递归/条件世界书、MVU Schema 变量、双视图正则纯 HTML/CSS 状态栏与声明式快捷选项）及 3 类目标样卡测试夹具。
- **前端交付**：
  - `RichMessageRenderer.tsx`：`rp` 模式支持 Markdown + **DOMPurify 严格白名单纯 HTML/CSS 状态栏渲染（禁 `<script>`、`on*`、`javascript:`、外联请求）** + 声明式快捷选项按钮；陪伴模式保持简洁气泡；
  - `VarsPanel.tsx`（MVU 变量查看与手动调试修正）与 `LorebookManager.tsx`（世界书条目管理、启停、分组与缓存提示）。
- **Exit Gate**：
  1. `uv run ruff check .`、`uv run pytest -v`（含 `tests/v03/test_s2_theater_mvu_lorebook.py` 与全量历史回归）与前端构建 100% 通过；
  2. 3 类目标样卡端到端导入并在 `rp` 模式跑通；
  3. XSS 与 `eval()` 逃逸对抗测试拦截率 100%；
  4. RP 变量 0% 污染现实 `USER.md`/`MEMORY.md`（G2），切对话分支时 MVU 变量精确回滚；`depth` 插楼不破坏前两段 Prefix Cache。

---

### 阶段 `v03_s3`：写作工坊重构（左右分栏 + 单步/深度改稿 Diff 台 + 设定一致性）

- **后端交付**：
  1. `src/companion_core/writing/`（`rewriter.py`, `canon_sync.py`, `consistency.py`）：
     - **默认单步极速改稿**：选段 + 指令 → 1 次 LLM 调用（`writing` 槽位）产出修订稿 + 中英文词级 Diff 数据；
     - **可选深度审稿开关（Critic → Rewriter）**：用户显式勾选后先由 Critic 按结构化 Rubric 检查 OOC / 设定矛盾 / 节奏问题，再产出修订稿；
     - **设定集一键同步提案**：从对话/章节抽取新人物/规则/地点提案，经用户确认后写入 `canon_sheet.md`；
     - **章节一致性检查**：对照 `canon_sheet.md` 扫描正文冲突点；
     - 采纳/拒绝改稿客观写入 `user_action_events`。
  2. REST API：`/api/v1/companions/{id}/workspaces/{ws_id}/rewrite`、`sync-canon`、`check-consistency`。
- **前端交付**：
  - `WritingStudio.tsx`：切换至 `writing` 模式自动呈现**左右分栏工作台**（左侧协作编剧对话，右侧复用现有工作区读写逻辑直改章节与 `canon_sheet.md`）；
  - `RewriteDiffModal.tsx`：选中段落呼出改稿、切换单步/深度审稿、查看词级 Diff 高亮、一键采纳写回右侧草稿。
- **Exit Gate**：
  1. `uv run ruff check .`、`uv run pytest -v`（含 `tests/v03/test_s3_writing_studio.py` 与全量历史回归）与前端构建 100% 通过；
  2. `writing` 与 `rp` 在 Prompt 视角、UI 布局与改稿流程上彻底区分；
  3. 默认单步改稿严格仅触发 1 次 LLM 调用并输出有效词级 Diff；开启深度审稿可检出构造的设定矛盾；
  4. 设定同步需人工确认且 0% 污染现实记忆（G2）；
  5. 全部验收通过后更新 `docs/PHASE_STATE.json` 为 `all_completed` 并停止自动交接。

---

## 5. 标准分阶段新对话启动 Prompt 模板（供交接脚本使用）

### `v03_s1` 启动 Prompt
> 请先阅读 `AGENTS.md`、`docs/04_v03_super_fusion_plan.md`、`docs/PHASE_STATE.json` 和 `docs/HANDOFF_LOG.md`，确认当前阶段为 `v03_s1`（模块化预设引擎 + 对话树含分支状态回滚 + 多开场白）。严格遵守 `AGENTS.md` 的 7 条架构红线与 `docs/04_v03_super_fusion_plan.md` 中 `v03_s1` 的范围与 Exit Gate，完成前后端编码、测试（含 `tests/v03/test_s1_presets_and_tree.py` 及原有全量回归）与前端构建。全部 Exit Gate 通过后，激活 `.agents/skills/phase-handoff/SKILL.md` 完成本地提交并自动交接至 `v03_s2`。

### `v03_s2` 启动 Prompt
> 请先阅读 `AGENTS.md`、`docs/04_v03_super_fusion_plan.md`、`docs/PHASE_STATE.json` 和 `docs/HANDOFF_LOG.md`，确认当前阶段为 `v03_s2`（双视图正则 + DOMPurify 纯 HTML 状态栏 + MVU 双轨状态机 + 高阶世界书）。严格遵守 `AGENTS.md` 红线与 `v03_s2` Exit Gate，完成前后端编码、安全对抗测试、全量回归与前端构建。全部 Exit Gate 通过后，激活 `.agents/skills/phase-handoff/SKILL.md` 完成本地提交并自动交接至 `v03_s3`。

### `v03_s3` 启动 Prompt
> 请先阅读 `AGENTS.md`、`docs/04_v03_super_fusion_plan.md`、`docs/PHASE_STATE.json` 和 `docs/HANDOFF_LOG.md`，确认当前阶段为 `v03_s3`（写作工坊左右分栏 + 单步/深度改稿 Diff 台 + 设定同步与一致性检查）。严格遵守 `AGENTS.md` 红线与 `v03_s3` Exit Gate，完成前后端编码、全量回归与前端构建。全部 Exit Gate 通过后，激活 `.agents/skills/phase-handoff/SKILL.md` 完成本地提交、将 `docs/PHASE_STATE.json` 标记为 `all_completed` 并终止自动交接，向用户输出完整 v0.3 交付总结。
