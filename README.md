# Companion Core

> 开源、本地优先（Local-First）、可自托管的情感陪伴与创作 Agent 认知内核（Companion Cognitive Core / Soul Engine）。
>
> [English README](./README_EN.md) · [3 分钟快速开始](./docs/quickstart.md) · [客户端接入指南](./docs/client_integration.md) · [插件与中间件开发](./docs/plugins_and_middleware.md) · [评测复现](./docs/eval_reproduction.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](./pyproject.toml)
[![Local-First](https://img.shields.io/badge/Storage-Markdown%20%2B%20SQLite-22c55e.svg)](#核心架构与特性)

---

## 为什么做 Companion Core？

大多数开源聊天前端只解决“把人设塞进 System Prompt”，而把长期记忆做成简单的向量切片 RAG——结果往往是：用户说一句“我回来了”“算了不提了”，角色完全接不住昨天的情绪与约定；对话一长就开始复读、浓重 AI 味说教，或者把小说/RP 草稿错记成用户的现实生活。

**Companion Core** 定位于**零运维、单命令启动的本地认知与记忆内核**：
- 向下兼容任意云端与本地大模型（DeepSeek / Kimi / GLM / OpenAI 兼容 / 本地 Ollama），支持 `chat` / `memory` / `writing` / `embedding` 异构槽位路由；
- 向上内置零 Node 依赖的 **Web 调试台**，同时对外暴露标准 **OpenAI 兼容端点**（`/v1/models`、`/v1/chat/completions`）与实时 **WebSocket 协议**，可直接驱动 SillyTavern、Open WebUI、桌面外壳或后续 IM 桥接；
- 所有核心资产以人类可读的 **Portable Soul Bundle**（Markdown + 单文件 SQLite WAL）保存在本地，删库可一键从真相源 100% 重建，跨模型不丢记忆。

---

## 核心架构与特性

| 能力模块 | 核心工程实现 |
|---|---|
| **热 / 温 / 冷三层认知记忆** | 热层常驻且压缩免疫（`SOUL.md` + `USER.md` + `<=180` 行薄 `MEMORY.md` + `state.json`）；温层支持 `Pre-Compaction Memory Flush` 与四步 `Auto Dream`（消冲突 / 相对日期绝对化 / 合并去重 / 三级清晰度退化与召回再巩固）；冷层采用 `SQLite WAL + FTS5 (Jieba 自定义词典) + 可选 sqlite-vec + 1~2 跳 memory_edges + MMR`，无向量依赖时自动优雅降级。 |
| **Prompt Cache 四段铁律** | 严格按 `static_prefix` → `semi_static_hot` → `dynamic_inject` → `recent_window` 顺序拼装，最大化 KV Cache 命中率（真实模型实测 56%~60% 命中，显著降低长程成本）。 |
| **去 AI 味与角色生态兼容** | 原生解析 **CCv2 / CCv3（PNG / JSON / `.charx`）** 与 **Lorebook 引擎**；通过 `voice_anchors.md` + `skill_injected` 策略、自然多气泡节奏、连发短句防抖聚合、近 20 轮反复读监控与可开关 `relationship_friction`（关系阻力）压制模型腔。 |
| **三层事实隔离与安全门禁（G1~G6）** | 小说/RP 工作区（`workspace/<id>/`）与现实 `USER.md`/`MEMORY.md` 物理隔离；原始消息与记忆演进严格 Append-Only（支持任意状态版本回滚）；`<memory_context trust="data_only">` 防提示词注入；标准 MCP Client 真实性校验与副作用 HITL 确认；可配置透明心理危机温和破壁护栏。 |
| **开箱即用 Web 调试台** | 随 `uv run companion serve` 一键提供，无需 Node.js：支持多气泡聊天、模式切换（陪伴 / RP / 写作）、**Context X-Ray 透视**（缓存四段 / 冷召回 / 后台记忆驳回与 Append-Only 编辑）、`SOUL/USER/MEMORY/workspace` 可视化编辑、一键 **Auto Dream** 与 **Time-Travel 时间快进器**。 |

---

## 3 分钟快速开始

> 前置条件：Python **3.11+** 与 [`uv`](https://docs.astral.sh/uv/)（零 Docker、零外置数据库）。完整步骤见 [docs/quickstart.md](./docs/quickstart.md)。

### 1. 克隆并安装依赖

```bash
git clone https://github.com/<your-org>/companion-core.git
cd companion-core
uv sync
```

### 2. 配置本地鉴权令牌与模型（二选一：离线体验 / 真实模型）

复制配置与环境变量模板：

```bash
# Linux / macOS
cp config.example.yaml config.yaml
cp .env.example .env

# Windows PowerShell
Copy-Item config.example.yaml config.yaml
Copy-Item .env.example .env
```

编辑 `.env` 设置本地服务端鉴权令牌（必填）：

```env
COMPANION_SERVER_TOKEN=my-local-dev-token
# 如需接入真实模型，按需填写对应 API Key（并将 config.yaml 中 provider 改为 openai_compatible 或 ollama）
COMPANION_CHAT_API_KEY=
COMPANION_MEMORY_API_KEY=
```

> 默认 `config.example.yaml` 的 `provider` 为 `mock`，无需任何 API Key 即可零费用体验完整链路与调试台；填入任意 OpenAI 兼容或本地 Ollama 配置后即可切换真实对话。

### 3. 从开源示例模板初始化伴侣并一键启动

仓库内置两个脱敏高质量示例模板（位于 `companions/examples/`）：
- `daily_companion`（**林晚**）：日常情感陪伴模板，含精调 `voice_anchors.md` 与陪伴节奏 Skill；
- `novel_partner`（**沈砚**）：小说与剧情共创模板，含示范 `lorebook.json` 与物理隔离 `workspace/demo_story/`。

```bash
# 初始化日常陪伴伴侣（也可换为 --from-template novel_partner 或 --from-card ./my_card.png）
uv run companion init linwan --from-template daily_companion

# 启动服务与内置静态 Web 调试台（默认仅绑定回环 127.0.0.1:8000）
uv run companion serve --config config.yaml
```

打开浏览器访问 **`http://127.0.0.1:8000/`**，在右上角填入 `.env` 中的 `COMPANION_SERVER_TOKEN` 并点击 **「连接」**，即可开始聊天、展开 Context X-Ray、手改记忆、快进时间与一键触发 `Auto Dream`。

---

## 常用 CLI 命令

```bash
# 初始化伴侣（空白 / 内置示例模板 / CCv2 & CCv3 角色卡）
uv run companion init <name> [--from-template daily_companion|novel_partner] [--from-card card.png]

# 导入 CCv2 / CCv3 角色卡（.png / .json / .charx）与可选独立 Lorebook
uv run companion import <card_path> [--id <name>] [--lorebook world.json]

# 导出可移植伴侣包（--strip-memory 彻底剥离个人 USER.md / 记忆 / 工作区 / state / Trace）
uv run companion export <name> --strip-memory -o <name>_template.zip

# 启动内核服务 + 静态 Web 调试台 + OpenAI 兼容接口
uv run companion serve [--host 127.0.0.1] [--port 8000] --config config.yaml

# 手动触发四步 Auto Dream 记忆整合 / 从 Markdown + 归档全量重建 SQLite 索引
uv run companion dream <name>
uv run companion rebuild-index <name>

# 运行内置评测套件（12 诊断场景 / 6 组控制变量 A/B / 4 画像长程压测）
uv run companion eval run --suite diag --mode mock
uv run companion eval run --suite longrun --mode mock --turns 100
uv run companion eval report <run_id> --blind-export
```

---

## 实测基准与选型结论（v0.1.0）

在 Phase 1 真实大模型对照实验（详见 [phase1_selection_report.md](./docs/reports/phase1_selection_report.md)）与 Phase 3 发布验收（详见 [v0.1_release_checklist.md](./docs/reports/v0.1_release_checklist.md)）中：

- **默认选定架构**：`r2_hybrid` + `auto_prefetch` + `persona_note_enabled: true` + `skill_injected`（全部保持可配置开关，不硬编码锁死）。
- **12 诊断场景（36 检查点）**：真实模型与离线回归均达成 **36 / 36（100%）**，P0 红线 **G1 ~ G6 100% 通过**。
- **200 轮（4 画像 × 50 轮）真实闭环**：`MEMORY.md` 最大 23 行（`<= 180`）、过期相对日期残留 `0.00%`、Anti-Junk 拦截 `100%`、AI 味检出 `0.0%`、5 轮复读率 `0.0%`、G2 工作区污染 `0`、G3 撤回复活 `0`、后台维护仅占总 Token 的 `3.4%`。
- **本地同步路径延迟**：不含外网 LLM 请求时，本地路由 + SQLite FTS5/边召回 + 4 段上下文装配满足 **P95 <= 80ms**。

---

## 文档索引

### 使用与开发文档
- [3 分钟快速开始指南（Windows / Linux / macOS）](./docs/quickstart.md)
- [SillyTavern / Open WebUI / OpenAI SDK 接入指南](./docs/client_integration.md)
- [插件、8 阶段中间件与 MCP 开发指南](./docs/plugins_and_middleware.md)
- [内置 `eval` 评测套件与盲评复现说明](./docs/eval_reproduction.md)
- [完整配置模板（config.example.yaml）](./config.example.yaml)

### 架构与验收文档
1. [Agent 根规范与分阶段约束（AGENTS.md）](./AGENTS.md)
2. [决策基线清单（00_DECISIONS_LOG.md）](./docs/00_DECISIONS_LOG.md)
3. [总体架构设计方案 V1.1（01_master_architecture_design_V1.1.md）](./docs/01_master_architecture_design_V1.1.md)
4. [接口规范、验收标准与分阶段开发计划 V1.0（02_interfaces_acceptance_and_phases_V1.0.md）](./docs/02_interfaces_acceptance_and_phases_V1.0.md)
5. [Agent 开发规范与分阶段约束手册（03_AGENT_RULES_AND_PHASE_CONSTRAINTS.md）](./docs/03_AGENT_RULES_AND_PHASE_CONSTRAINTS.md)
6. [Phase 1 双核心选型结论报告](./docs/reports/phase1_selection_report.md) & [v0.1.0 发布验收清单](./docs/reports/v0.1_release_checklist.md)
7. [阶段状态机（PHASE_STATE.json）](./docs/PHASE_STATE.json) & [阶段交接日志（HANDOFF_LOG.md）](./docs/HANDOFF_LOG.md)

## 自动分阶段开发的项目设置

在 Antigravity 打开包含 `D:\companion-core` 的项目，进入 **Settings → Projects → companion-core → Permission Preset** 选择 **Turbo**。使用旧版权限界面时，在该项目的 **Terminal Command Auto Execution** 选择 **Always Proceed**。已有 Phase 1 对话可直接在原对话核对有效设置，项目设置应指向同一工作区。

仓库状态记录目标策略和阶段进度。交接时核对宿主实际权限、保存对话 ID，再启动下一阶段。配置入口见 [Antigravity 官方说明](https://antigravity.google/docs/agent-settings/)。

## License

本项目基于 [MIT License](./LICENSE) 开源。
