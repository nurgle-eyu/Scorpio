# 项目决策基线清单（Decisions Log）

> 记录本项目截至目前的全部已确认决策，作为后续 Phase 0~4 开发的唯一约束基线。

## 1. 项目定位与产品边界

| 决策编号 | 决策项 | 已确认结论 |
|---|---|---|
| **D-01** | 项目形态 | GitHub **开源、本地优先、可自托管的情感陪伴与创作 Agent 框架**，非中心化商业运营软件。 |
| **D-02** | 生态定位 | 做**情感陪伴与创作的认知内核（Cognitive Core / Soul Engine）**，既可独立开箱运行，也可通过标准 OpenAI 兼容接口与通道插件驱动外部前端/IM/桌面宠。 |
| **D-03** | 核心用途 | 第一用途为**情感、恋爱、日常聊天陪伴**；第二用途为**角色扮演（RP）与小说写作**；后续通过 MCP 与通道扩展接入现实生活（IM、听歌、日程、硬件等）。 |
| **D-04** | 第一阶段核心 | 聚焦 **Memory & Context Engine** 与 **Character & Expression Engine**，以**关系连续性**作为两者联合验收目标；总链路与扩展边界先行设计并预留。 |
| **D-05** | 原著处理原则 | 不内置重型原著还原框架；原著/世界观来自用户输入、可选导入 Lorebook 或联网搜索，由系统严格隔离“参考设定 / 当前采用设定 / 实际发生事件”。 |

## 2. 体验与功能开关决策

| 决策编号 | 决策项 | 已确认结论 |
|---|---|---|
| **D-06** | 时间感知与聊天节奏 | **第一阶段必做**：真实时间差感知 + 连续短消息防抖聚合（Debounce）+ 日常陪伴自然分条气泡输出（写作模式整段流式）。 |
| **D-07** | 关系阶段与演化阻力 | **可开关模块（Feature Toggle）**：开启时启用非对称关系阻力防“秒表白/秒原谅”；关闭时自由响应适配沙盒与直球玩法。 |
| **D-08** | 叙事中心与角色背景 | **以用户的事为主**（`USER.md` 独立成一等公民）；不强行塞入角色日常戏；支持用户按需导入角色背景/Lorebook（原生兼容 CCv2/CCv3）。 |
| **D-09** | 心理安全与工作区隔离 | **第一阶段纳入**：透明可审阅的心理危机温和破壁护栏（不推进恋爱数值）+ Global / Character / Workspace 三层记忆物理隔离。 |

## 3. 核心架构、技术栈与自动化开发决策

| 决策编号 | 决策项 | 已确认结论 |
|---|---|---|
| **D-10** | 记忆范式 | **拒绝纯传统 RAG**，采用融合 OpenClaw / Claude Code / DSH 精华的**热 / 温 / 冷三层认知记忆架构**，检索退居冷层按需回查。 |
| **D-11** | 默认本地存储 | **零运维本地优先**：人类可读 Markdown（`SOUL.md` / `USER.md` / 薄 `MEMORY.md` / `journal/`）为真相源 + 单文件嵌入式 SQLite（Jieba 中文分词 FTS5 + 可选 `sqlite-vec` + `memory_edges` 1~2 跳关联 + 双时间失效）。 |
| **D-12** | 记忆卫生与防漂移 | 纳入 **Anti-Junk 反垃圾门控**、**Pre-Compaction Memory Flush（压缩前静默落盘）**、**Auto Dream（离线做梦整合）**、**三级清晰度退化与召回再巩固**、**Memory-as-Data 防注入包裹**。 |
| **D-13** | 状态单一写入入口 | 情绪依据、承诺、关系状态严格归口 `StateManager` 单一正式写入入口（Single Write Entry），带会话锁与版本回滚。 |
| **D-14** | 模型无关与异构槽位 | 不绑定特定厂商，全面兼容 OpenAI 兼容 / Anthropic / Gemini / Ollama / vLLM 等；按 `chat` / `memory` / `writing` / `embedding` 分槽路由；Prompt 严格按 Prefix Cache 稳定性四段排序。 |
| **D-15** | 选型验证方法论 | 排除“全量历史直接注入”；先搭 Phase 0 Mock 闭环，再在 Phase 1 用 Kimi / DeepSeek / GLM（+ 本地 Ollama）对照验证 R1/R2 记忆路线、预检索 vs Agentic、纯客观 vs 第一人称印象双轨，以及去 AI 味方案，拿数据拍板默认配置。 |
| **D-16** | 技术栈锁定 | **已确认**：Python 3.11+ / `uv` / FastAPI / Pydantic v2 / asyncio / SQLite（WAL + FTS5 + Jieba + 可选 `sqlite-vec`）。 |
| **D-17** | 自动分阶段开发 | **已确认**：Phase 0 → Phase 4 按 `AGENTS.md` 与 `docs/PHASE_STATE.json` 分阶段自动开发；每阶段通过 Exit Gate 并本地 commit 后，通过 `ConversationService/CreateConversation`（同 `projectId`）自动开启下一阶段新对话；项目目标权限为 Turbo，创建后保存回执，核实新对话有效权限再推进状态；Phase 4 完成后自动终止。 |

## 4. 桌面客户端与面向普通用户体验重塑决策（v0.2+ / UX Redesign）

> 详细设计方案见 `docs/04_desktop_app_and_ux_redesign_V1.0.md`。

| 决策编号 | 决策项 | 已确认结论 |
|---|---|---|
| **D-18** | 核心不变原则 | 不修改既有去 AI 味策略、三层记忆引擎、写作/RP 物理隔离及 P0 安全红线（G1~G6），不另起语言生成系统；本轮专注面向普通用户的产品形态与界面体验重塑。 |
| **D-19** | Windows 桌面 `.exe` 形态 | 采用 **Vite + React + Tailwind（静态构建产出至 `web/`）+ `pywebview`（Windows 原生 WebView2 窗口）+ `PyInstaller` 打包 `.exe`**；桌面端内置回环服务并自动处理本地鉴权（用户免输 Token、无黑框）；同时兼容浏览器版且保留未来无缝迁移 Tauri 2 的前端复用性。 |
| **D-20** | 视觉与交互风格 | 采用 **Claude Desktop 风格**（默认暖米白纸张浅色主题 + 柔和炭灰深色主题、宽敞留白、左侧可折叠边栏、中间清爽对话主舞台、右侧按需滑出抽屉）。 |
| **D-21** | 极简 API 三项配置 | 图形化模型配置直接给出明确的三项核心输入：**`Base URL`、`Model`、`API Key`**（带连通性测试，Key 仅安全存本地 `.env`，绝不写入明文 `config.yaml`），并兼容本地 Ollama 与离线试玩（Mock）。 |
| **D-22** | 亲切化人设/记忆与开发者模式隐藏 | 将 `SOUL.md` / `USER.md` / `MEMORY.md` 包装为可爱的**「TA 的小档案」（支持本地上传头像、内置预设头像与 PNG/`.charx` 角色卡自动提取头像）、「TA 眼中的你（印象便签墙）」、「我们的回忆本」**；将 Context X-Ray、手动 `Auto Dream`、Time-Travel、原始 Markdown、重建索引与 `state.json` 回滚收纳进默认关闭的**「开发者模式」**。 |

## 5. 待补充确认项（可选）

- [x] 本地仓库目录（已建于 `D:\companion-core`）
- [x] 默认技术栈（Python 3.11+ / `uv` / FastAPI / Pydantic v2 / SQLite）
- [x] 开源协议（MIT，已落盘 `LICENSE`）
- [x] 桌面端与面向普通用户 UX 重塑方案（已落盘 `docs/04_desktop_app_and_ux_redesign_V1.0.md`）
