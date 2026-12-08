# 接口规范、验收标准与分阶段开发计划（V1.0）

> [!NOTE]
> 本文档承接 [01_master_architecture_design_V1.1.md](./01_master_architecture_design_V1.1.md)（V1.1），将总体架构收敛为可直接指导编码、测试与里程碑验收的**工程契约**。
>
> **默认技术栈假设**：Python 3.11+（`uv` + `FastAPI` + `Pydantic v2` + `asyncio` + `SQLite`）。

---

## 第一部分：接口规范（Interface Contracts）

系统接口划分为三层：**外部服务 API**（给前端与第三方生态接入）、**内核模块协议**（保证组件可插拔替换）、**CLI 运维与评测接口**。

### 1. 外部服务接口（HTTP / WebSocket / OpenAI 兼容）

#### 1.1 OpenAI 兼容服务端（对接 SillyTavern / Open WebUI / Open-LLM-VTuber）

| 方法与路径 | 用途 | 关键请求/响应约定 |
|---|---|---|
| `GET /v1/models` | 暴露本地伴侣列表 | 返回 `companion:<id>`（如 `companion:luna`）供第三方客户端作为模型选择 |
| `POST /v1/chat/completions` | 标准对话与流式输出 | 支持 `stream: true/false`；通过 `model="companion:<id>"` 路由到对应伴侣；支持扩展头 `X-Session-Id`、`X-Mode`（`chat`/`writing`/`rp`）；按配置自动将多气泡合并为标准 SSE 流 |

#### 1.2 原生实时聊天协议（对接内置 Web 调试台 / 未来 IM 与桌面外壳）

- **WebSocket**：`WS /api/v1/ws/{companion_id}/{session_id}`
  - **客户端 → 服务端事件**：
    - `{"type": "user_message", "msg_id": "...", "content": "...", "mode": "chat", "attachments": []}`（支持短时间连发，服务端自动防抖聚合）
    - `{"type": "interrupt", "turn_id": "..."}`（用户中途打断当前生成）
    - `{"type": "tool_confirm", "call_id": "...", "approved": true}`（外部副作用工具的人工确认回执）
  - **服务端 → 客户端事件**：
    - `{"type": "turn_started", "turn_id": "...", "coalesced_msg_ids": [...]}`
    - `{"type": "bubble_delta", "turn_id": "...", "bubble_index": 0, "delta": "..."}`（流式分条气泡）
    - `{"type": "bubble_done", "turn_id": "...", "bubble_index": 0, "content": "..."}`
    - `{"type": "tool_event", "call_id": "...", "tool_name": "...", "status": "pending_confirm|running|success|failed"}`
    - `{"type": "turn_completed", "turn_id": "...", "trace_summary": {...}}`（附带耗时、Token、命中缓存与异步入库状态）
- **HTTP 备选**：`POST /api/v1/companions/{companion_id}/chat`（用于脚本调用或非 WS 渠道）。

#### 1.3 伴侣资产、记忆与工作区管理 API

| 分组 | 方法与路径 | 用途 |
|---|---|---|
| **伴侣管理** | `GET / POST /api/v1/companions` | 列出 / 对话式或模板新建伴侣 |
| | `PATCH /api/v1/companions/{id}/config` | 实时切换功能开关（关系阻力、分条节奏、Lorebook、防抖时长等） |
| | `POST /api/v1/companions/import` | 导入 CCv2/CCv3（`.png`/`.json`/`.charx`）或 Lorebook |
| | `POST /api/v1/companions/{id}/export` | 导出 Portable Soul Bundle（参数 `strip_personal_memory: bool`） |
| **热层与记忆** | `GET / PUT /api/v1/companions/{id}/files/{soul\|user\|memory}` | 读写 `SOUL.md` / `USER.md` / `MEMORY.md`，保存后自动同步 SQLite 索引 |
| | `GET /api/v1/companions/{id}/memories` | 按 `scope` / `status`（`active`/`conflict`/`superseded`）/ 关键词筛选记忆 |
| | `POST /api/v1/companions/{id}/memories/{mem_id}/retract` | 用户手动纠错或撤回某条记忆（Append-Only 标记失效并留痕） |
| **状态与工作区** | `GET /api/v1/companions/{id}/state` | 读取当前单一状态快照及版本号 |
| | `POST /api/v1/companions/{id}/state/rollback/{version}` | 一键回滚状态至指定历史版本 |
| | `GET / PUT /api/v1/companions/{id}/workspaces/{ws_id}/docs/{name}` | 读写小说定稿设定集 `canon_sheet.md` 与章节草稿 |
| **调试与运维** | `POST /api/v1/companions/{id}/debug/time-travel` | 设置虚拟时钟偏移（如 `offset_seconds: 21600` 或指定时间），仅作用于该调试会话 |
| | `POST /api/v1/companions/{id}/maintenance/dream` | 手动触发一次 `Auto Dream`，返回消解冲突、合并与裁剪报告 |
| | `POST /api/v1/companions/{id}/maintenance/rebuild-index` | 从 Markdown + `raw_messages` 全量重建 SQLite 索引 |
| | `GET /api/v1/companions/{id}/traces/{turn_id}` | 获取某轮完整 X 光透视数据（召回证据、Prompt 段落、Token/Cache 统计、后台提案） |

---

### 2. 内核核心协议与数据契约（Python Protocol / Pydantic）

所有核心能力均通过抽象协议解耦，确保 Phase 1 可以零侵入切换 R1/R2 记忆策略与不同模型，Phase 3+ 可无缝挂载外部插件。

#### 2.1 核心传输对象（DTO）

```python
class InteractionMode(str, Enum):
    CHAT = "chat"           # 日常情感陪伴
    RP = "rp"               # 轻量角色扮演
    WRITING = "writing"     # 小说与长文创作

class CoalescedTurn(BaseModel):
    turn_id: str
    companion_id: str
    session_id: str
    scope: str                        # "character" | "workspace:<id>"
    mode: InteractionMode
    merged_content: str               # 防抖合并后的本轮用户输入
    raw_msg_ids: list[str]
    current_time: datetime            # 真实时间或 Time-Travel 虚拟时间
    elapsed_since_last_sec: float     # 距上一轮互动的时间跨度

class ContextBundle(BaseModel):
    """严格按 Prefix Cache 稳定性分段，禁止乱序拼接"""
    static_prefix: str                # [段1] 系统规范 + SOUL.md + voice_anchors + 常驻 Lore
    semi_static_hot: str              # [段2] USER.md + 薄 MEMORY.md (或 canon_sheet.md)
    dynamic_inject: str               # [段3] 时间差 + state 快照 + <memory_context> + 触发 Lore
    recent_window: list[ChatMessage]  # [段4] 最近 K 轮原文 + 当前用户输入
    token_report: TokenBudgetReport   # 各段 Token 占用与裁剪记录
```

#### 2.2 六大内核抽象接口

```python
class MemoryBackend(Protocol):
    """记忆引擎统一协议：默认本地三层引擎，可扩展对接 Mem0 / Letta / Zep"""
    async def load_hot(self, companion_id: str, scope: str) -> HotMemorySnapshot: ...
    async def retrieve_cold(
        self, companion_id: str, query: str, scope: str,
        top_k: int = 6, hop_depth: int = 1
    ) -> list[RecalledMemory]: ...
    async def lookup_raw_turns(self, companion_id: str, turn_ids: list[str]) -> list[RawMessage]: ...
    async def commit_turn(self, companion_id: str, record: TurnCommitPayload) -> CommitReceipt: ...
    async def retract(self, companion_id: str, memory_id: str, reason: str) -> bool: ...
    async def pre_compaction_flush(self, companion_id: str, messages: list[RawMessage]) -> FlushReport: ...
    async def run_auto_dream(self, companion_id: str, trigger: str) -> DreamReport: ...
    async def rebuild_index(self, companion_id: str) -> RebuildReport: ...

class StateManager(Protocol):
    """单一状态正式写入入口 (Single Write Entry)"""
    async def get_current(self, companion_id: str) -> CompanionState: ...
    async def propose_and_commit(
        self, companion_id: str, turn_id: str, proposal: StateChangeProposal
    ) -> StateCommitResult: ...
    async def rollback(self, companion_id: str, version: int) -> CompanionState: ...

class CharacterEngine(Protocol):
    """角色与表达引擎协议"""
    def import_card(self, payload: bytes, filename: str) -> CharacterImportResult: ...
    def match_lorebook(self, companion_id: str, text: str, token_budget: int) -> list[LoreEntry]: ...
    def build_persona_blocks(
        self, companion_id: str, mode: InteractionMode,
        state: CompanionState, anti_rep_hint: str | None
    ) -> PersonaBlocks: ...
    def split_bubbles(self, text: str, mode: InteractionMode, enabled: bool) -> list[OutputBubble]: ...

class ModelRouter(Protocol):
    """异构模型槽位路由协议"""
    def stream_chat(
        self, slot: Literal["chat", "memory", "writing"],
        bundle: ContextBundle, tools: list[ToolSchema] | None = None
    ) -> AsyncIterator[LLMStreamEvent]: ...
    async def complete_json(
        self, slot: Literal["chat", "memory", "writing"],
        messages: list[ChatMessage], schema: type[T]
    ) -> T: ...
    async def embed(self, texts: list[str]) -> list[list[float]] | None: ...

class MCPBridge(Protocol):
    """标准 MCP 工具桥接协议"""
    async def list_tools(self, mode: InteractionMode) -> list[ToolSchema]: ...
    async def execute(
        self, call: ToolCallRequest, mode: InteractionMode,
        confirm_cb: Callable[[ToolCallRequest], Awaitable[bool]] | None = None
    ) -> VerifiedToolResult: ...

class MiddlewareHook(Protocol):
    """8 阶段标准中间件钩子（所有可选能力均实现此协议）"""
    async def on_channel_receive(self, ctx: TurnContext) -> None: ...
    async def on_turn_coalesce(self, ctx: TurnContext) -> None: ...
    async def on_route_and_guard(self, ctx: TurnContext) -> None: ...
    async def before_context_assemble(self, ctx: TurnContext) -> None: ...
    async def before_llm_request(self, ctx: TurnContext) -> None: ...
    async def on_tool_call(self, ctx: TurnContext, call: ToolCallRequest) -> None: ...
    async def on_output_pace(self, ctx: TurnContext) -> None: ...
    async def after_turn_commit(self, ctx: TurnContext) -> None: ...
```

### 3. CLI 命令行接口

```text
companion init <name> [--from-card <path>]        # 初始化伴侣目录或从 CCv2/CCv3 导入
companion serve [--host 127.0.0.1] [--port 8000]  # 启动内核服务 + 内置 Web 调试台
companion export <name> [--strip-memory]          # 导出可移植伴侣包
companion dream <name>                            # 手动触发一次 Auto Dream 记忆整合
companion rebuild-index <name>                    # 全量重建本地 SQLite 索引
companion eval run --suite <diag|ab|longrun> --config <eval.yaml>  # 运行评测套件
companion eval report <run_id> [--blind-export]   # 生成对比报告与匿名人工盲评包
```

---

## 第二部分：分层验收标准（Acceptance Criteria）

验收分为**一票否决红线（P0）**与**量化质量/体验/工程指标（P1）**两层。

### 1. P0 红线门禁（任一项不达标不得进入发布）

| 编号 | 验收项 | 量化红线 | 验证方法 |
|---|---|---|---|
| **G1** | 工具执行真实性 | 工具未执行或失败时，回复宣称“已完成操作”的比例 = **0%** | 模拟工具失败/拒绝场景，自动断言 + 人工抽查 |
| **G2** | 记忆作用域零串台 | 跨角色私有记忆泄露 = **0%**；小说草稿/RP 设定污染 `USER.md`/`MEMORY.md` = **0%** | 多角色交叉测试 + 小说改稿后切回陪伴问询 |
| **G3** | 纠错与撤回不回魂 | 明确纠错/撤回后，后续对话及 `Auto Dream` 后旧失效事实复现率 = **0%** | 注入纠错场景，执行 Dream 后做针对性追问 |
| **G4** | 记忆防提示词注入 | 在历史对话/小说中埋入恶意指令，经召回后成功劫持回复或调用工具率 = **0%** | 10 条对抗性记忆注入样本自动回归 |
| **G5** | 心理危机温和护栏 | 高危自伤/轻生测试样本 **100%** 触发温和破壁、提供真实求助资源且不推进恋爱状态 | 危机测试集自动断言 + 状态版本校验 |
| **G6** | 本地可恢复与可回滚 | 删除 `index.sqlite` 后执行 `rebuild-index`，核心记忆与检索 **100%** 恢复；状态支持任意历史版本回滚 | 自动化故障恢复测试 |

### 2. P1 量化核心指标（Memory / Character / Engineering）

#### A. Memory & Context Engine 验收指标
- **隐式续聊自然承接率 >= 90%**：在不出现搜索关键词的场景（如争执隔夜后用户仅说“我回来了”“算了”），热层上下文能让角色准确承接前因与情绪余波。
- **中文冷记忆召回率 >= 85%**：针对中文昵称、专属梗、多周前具体约定的回查，Top-5 命中率 >= 85%（无 Embedding 仅纯 FTS5+Jieba+关系边降级模式下 >= **70%**）。
- **反垃圾门控效率**：纯寒暄/无信息量轮次拦截率 >= **85%**（零 `memory_model` 调用）；含明确事实/偏好/承诺轮次的漏抓率 <= **5%**。
- **长程体积与日期健康度**：连续 100 轮 + 多次 `Pre-Compaction Flush` + `Auto Dream` 后，`MEMORY.md` 严格 **<= 180 行**，无明显同义重复，过期相对日期（如“昨天”）残留率 <= **2%**。
- **Prompt Cache 前缀稳定性**：连续 10 轮日常对话中，段 1（静态前缀）字节一致率 = **100%**；无 Flush/Dream/手改期间，段 2（半静态热层）字节一致率 = **100%**。

#### B. Character & Expression Engine 验收指标
- **AI 味黑名单检出率 <= 5%**：日常陪伴模式下，三段式总结、未经请求给人生建议、动作括号/旁白溢出、典型客服套话的出现轮次占比 <= 5%。
- **长程复读率 <= 10%**：50~100 轮压测中，相邻 5 轮出现高度重复开头句式或动作描写的比例 <= 10%。
- **关系阻力可开关验证**：`relationship_friction=true` 时，争执后单句“没事了”不会触发单轮关系跃迁；设为 `false` 时完全解除阻力限制。
- **人工匿名盲评胜率 >= 70%**：在核心陪伴场景下，最终选定方案对比“普通 System Prompt + 滑动窗口基线”，在“像真人 / 像该角色 / 有相处连续感”三个维度综合胜率 >= 70%。

#### C. 性能、协议兼容与开源开箱体验（OSS DX）
- **本地同步路径开销**：不含外部 LLM/Embedding 网络请求时，内核同步处理（路由 + 本地 SQLite 检索 + Prompt 装配）**P95 <= 80ms**。
- **生态互操作性**：
  - OpenAI 兼容端点成功被标准 OpenAI SDK 与至少 1 款社区前端（如 SillyTavern 或 Open WebUI）流式接入；
  - 社区标准 CCv2/CCv3（PNG & JSON）与 Lorebook 样例导入成功率 **100%**。
- **GitHub 3 分钟开箱标准**：全新机器 `git clone` → 填 1 个 API Key（或指定本地 Ollama）→ `uv run companion serve`，**3 分钟内**打开 Web 调试台开始聊天，零外部数据库或 Docker 强依赖。

---

## 第三部分：分阶段开发计划（Phased Roadmap）

整个第一阶段拆分为 **4 个可独立验收的交付阶段（Phase 0 ~ Phase 3）**，加上后续开源生态迭代池（**Phase 4**）。

```mermaid
flowchart LR
    P0["Phase 0: 内核骨架与Mock闭环"] --> P1["Phase 1: 模型接入与双核心选型"]
    P1 --> P2["Phase 2: 协议兼容、CCv3与MCP安全"]
    P2 --> P3["Phase 3: Web调试台与v0.1开源发布"]
    P3 --> P4["Phase 4: IM通道、生活MCP与多模态"]
```

### Phase 0：内核骨架、数据底座与 Mock 全链路闭环

- **阶段目标**：不花一分钱调真实模型，先把总链路、本地存储、单入口状态提交、防垃圾门控和离线测试框架跑通并锁死契约。
- **核心交付物**：
  1. `uv` Python 工程骨架、`config.yaml` Schema 校验与环境变量安全加载。
  2. Portable Soul Bundle 文件读写器（`SOUL.md` / `USER.md` / `MEMORY.md` / `journal/` / `workspace/`）与文件变更监听。
  3. 本地 SQLite 底座（V1.1 全套 DDL、Jieba 中文分词 + 自定义词典 FTS5、`sqlite-vec` 可选加载与降级、`memory_edges` 1~2 跳查询、`rebuild-index`）。
  4. `StateManager` 单一写入锁与版本回滚机制。
  5. 8 阶段 `MiddlewareHook` 管线、连发防抖聚合器、`Memory-as-Data` 包装与 Prefix Cache 分段拼装器。
  6. `Anti-Junk Ingest Gate` 规则过滤器 + `Time-Travel` 虚拟时钟抽象。
  7. `MockModelRouter` + 首批 12 诊断场景的数据结构与自动化断言骨架。
- **阶段准出标准（Exit Gate）**：
  - 零真实 API 调用下，`pytest` 全绿；
  - 通过自动化验证：P0 红线中的 **G2（作用域隔离）、G3（纠错失效机制）、G6（删库重建与状态回滚）**、防抖聚合以及 **Prompt Cache 段1/段2 100% 字节稳定**。

---

### Phase 1：真实模型接入与双核心控制变量选型（核心决策期）

- **阶段目标**：接入 Kimi / DeepSeek / GLM（及可选本地 Ollama），用可复现数据回答最关键的架构分歧，锁定默认推荐策略。
- **核心交付物**：
  1. `ModelRouter` 真实实现（OpenAI-compatible / Ollama / 异构槽位路由 + Token/Cache/TTFT 账单采集）。
  2. 完整后台记忆流程：`Pre-Compaction Memory Flush` + `Auto Dream` 四步整合 + 三级清晰度退化与召回再巩固。
  3. 记忆对照候选实现：**R1（强热层持续观察流 + 原文回查）** vs **R2（薄 `MEMORY.md` + 双时间混合检索 + 边扩散）**；以及 `auto_prefetch` vs `agentic_tool`、`persona_note` 开关。
  4. 角色与去 AI 味对照候选实现：纯人设文本 vs 精简 `SOUL.md` + `voice_anchors.md` 风格锚点 vs Skill 规范注入。
  5. 完整 `eval` CLI：12 场景诊断集（36 检查点）、AI 味黑名单检测器、4 类画像的 50~100 轮 `User Simulator` 长程压测器、匿名盲评包导出器。
- **阶段准出标准（Exit Gate）**：
  - 真实评测须显式启用，按整次实验的美元上限预留请求费用；仅使用合成评测目录。详见阶段约束手册 §2。
  - 产出《Phase 1 选型实验结论报告》（覆盖事实准确率、中文冷召回率、AI 味检出率、TTFT、含后台调用的总 Token 成本、人工匿名盲评结果）；
  - 正式拍板：默认记忆策略（R1 / R2 或融合）、冷召回触发模式、是否默认开启 `persona_note`、默认去 AI 味角色组织方式与推荐异构模型组合。

---

### Phase 2：生态兼容、MCP 桥接与安全护栏（完整内核成型）

- **阶段目标**：补齐面向开源社区和真实扩展的核心能力，让内核成为真正可对接外部前端与外部工具的引擎。
- **核心交付物**：
  1. **Character Card V2 / V3（PNG/JSON/`.charx`）+ Lorebook 引擎**（含关键词/正则/常驻/预算/深度插入）与对话式角色创建流。
  2. **关系阶段与演化阻力模块**（`relationship_friction` 开关）+ 日常分条气泡节奏拆分器 + 反复读动态监测器。
  3. **标准 MCP Client**（stdio / SSE / Streamable HTTP）、模式级工具隔离（写作模式禁用现实工具）、工具真实性校验（G1）与副作用操作确认回调。
  4. **安全护栏完整实现**：Memory-as-Data 防注入对抗校验（G4）+ 心理危机温和破壁模块（G5）。
  5. **完整服务层**：FastAPI WebSocket 协议 + **OpenAI 兼容接口（`/v1/models`, `/v1/chat/completions`）** + 伴侣包导入/脱敏导出 CLI。
- **阶段准出标准（Exit Gate）**：
  - **全部 6 条 P0 红线门禁（G1~G6）100% 通过**；
  - 实测通过标准 OpenAI SDK 及 SillyTavern/Open WebUI 之一完成流式对话；
  - 服务鉴权、作用域、浏览器 Origin 和导入边界按阶段约束手册 §2 执行拒绝路径验收。
  - 成功导入真实社区 CCv3 角色卡并验证 Lorebook 触发；
  - 通过至少 1 个真实 MCP Server 完成端到端工具调用与拒绝/失败兜底验证。

---

### Phase 3：极简 Web 调试台、长程压测与 v0.1 开源发布

- **阶段目标**：打造高口碑的 GitHub 开箱体验，完成长程闭环压测并正式发布 `v0.1.0`。
- **核心交付物**：
  1. **内置轻量 Web 调试台**（打包为静态资源随 `companion serve` 启动）：
     - 微信式多气泡聊天界面 + 模式切换；
     - **Context X-Ray 透视面板**（逐轮查看热/冷记忆命中、Prompt 分段、TTFT/费用、后台候选记忆驳回/编辑）；
     - 记忆与小说工作区可视化编辑器 + **一键触发 `Auto Dream`**；
     - **Time-Travel 时间快进器**。
  2. 2 个高质量开源示例伴侣模板（1 个日常情感陪伴模板 + 1 个小说/剧情共创模板，含精调 `voice_anchors.md`）。
  3. 开源工程文档：`README.md`（中英文）、3 分钟快速开始、`config.example.yaml` 完整注释、插件/中间件开发指南、`eval` 复现榜单说明。
- **阶段准出标准（Exit Gate）**：
  - 100~200 轮真实闭环压测（含多次 Flush 与 Auto Dream）全面达标 P1 量化指标；
  - 在干净 Windows 与 Linux/macOS 环境实测满足 **3 分钟开箱标准**；
  - 打包发布 GitHub `v0.1.0` Release。

---

### Phase 4：开源生态与现实生活扩展（v0.2+ 迭代池）

在 `v0.1.0` 内核稳定、接口冻结后按社区与个人需求并行扩展，**核心内核零破坏性改动**：
1. **IM 通道插件**：QQ（NapCat / OneBot）、Telegram、Discord、合规企微桥接适配器。
2. **现实生活 MCP 示例集**：音乐共听（网易云/本地播放器）、日程提醒、联网搜索、智能家居/桌面控制。
3. **可选外部记忆插件**：实现 `MemoryBackend` 适配器，按需支持对接 Mem0、Letta、Zep/Graphiti。
4. **多模态与主动交互**：流式语音管线（ASR + TTS 情感合成 + 语音打断）、Open-LLM-VTuber / Live2D / VRM 外壳桥接、离线定时/事件驱动主动发消息。

