# Companion Core（暂定名）

> 开源、本地优先（Local-First）、可自托管的情感陪伴与创作 Agent 框架（Companion Cognitive Core / Soul Engine）。

## 核心定位

- **GitHub 开源框架**：单命令零运维启动（Markdown 真相源 + 本地 SQLite），不强制外部数据库。
- **锁定技术栈**：Python 3.11+ / `uv` / FastAPI / Pydantic v2 / asyncio / SQLite（WAL + FTS5 + Jieba + 可选 `sqlite-vec`）。
- **认知与记忆内核**：聚焦长期记忆（热/温/冷三层认知记忆）、去 AI 味人格表达、关系连续性、写作/RP 物理隔离与标准 MCP 工具扩展。
- **开放互操作**：向下兼容任意云端与本地大模型（OpenAI 兼容 / Anthropic / Gemini / Ollama / DeepSeek / Kimi / GLM）；向上兼容 CCv2/CCv3 角色卡与 Lorebook，并对外提供标准 OpenAI 兼容端点，可独立使用或驱动 SillyTavern / Open WebUI / IM 桥接 / Live2D 外壳。

## 当前规范与规划文档

1. [Agent 根规范与分阶段约束（AGENTS.md）](./AGENTS.md) — 每次对话自动加载的红线边界、技术栈与自动交接规则。
2. [决策基线清单（00_DECISIONS_LOG.md）](./docs/00_DECISIONS_LOG.md) — 已拍板的产品定位、核心开关与关键技术取舍汇总。
3. [总体架构设计方案 V1.1（01_master_architecture_design_V1.1.md）](./docs/01_master_architecture_design_V1.1.md) — 分层架构、Portable Soul Bundle 规范、三层认知记忆引擎、SQLite 核心 Schema 与去 AI 味方案。
4. [接口规范、验收标准与分阶段开发计划 V1.0（02_interfaces_acceptance_and_phases_V1.0.md）](./docs/02_interfaces_acceptance_and_phases_V1.0.md) — HTTP/WS/OpenAI 兼容接口、内核 Protocol 契约、CLI 规范、P0/P1 验收门禁及 Phase 0~4 路线图。
5. [Agent 开发规范与分阶段约束手册（03_AGENT_RULES_AND_PHASE_CONSTRAINTS.md）](./docs/03_AGENT_RULES_AND_PHASE_CONSTRAINTS.md) — Phase 0~4 详细边界、准出核验命令、熔断策略与交接 Prompt 模板。
6. [阶段状态机（PHASE_STATE.json）](./docs/PHASE_STATE.json) & [阶段交接日志（HANDOFF_LOG.md）](./docs/HANDOFF_LOG.md) — 自动分阶段开发的进度真相源。
7. [自动阶段交接 Skill（.agents/skills/phase-handoff/SKILL.md）](./.agents/skills/phase-handoff/SKILL.md) — 各阶段收尾验收与自动开启下一阶段新对话的标准 Runbook。

## 自动分阶段开发前置设置（一次性）

为了实现 **Phase 0 → Phase 4 每阶段完成后自动开启新对话并保持 Turbo 权限**：
1. 在 Antigravity 中将 `D:\companion-core` 添加/打开为当前 **Project（工作区）**。
2. 打开 **Settings → Projects → `companion-core` → Auto-Execution Policy**，将其设为 **Turbo / Always Proceed**（新对话在同一项目下创建时将自动合法继承该权限）。
