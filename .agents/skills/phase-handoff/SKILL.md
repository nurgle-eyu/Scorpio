---
name: phase-handoff
description: Verify Companion Core phase exit gates, commit scoped deliverables locally, and hand off to the next phase in the user's Antigravity project.
---

# Companion Core 阶段交接

1. 读取 `docs/PHASE_STATE.json` 和 `docs/HANDOFF_LOG.md`（若处于 `v03_s*` 阶段同时读取 `docs/04_v03_super_fusion_plan.md`）。在当前阶段执行 `uv run ruff check .`、`uv run pytest -v` 和阶段文档规定的专属验收（含前端构建检查）。连续三次修复同一错误仍失败时记录上下文，将状态置为 `blocked`。Phase 1 按阶段手册显式启用真实评测和费用上限，凭据或实验条件不足时设为 `waiting_for_user`，只记录缺少的变量名。
2. 验收通过后追加交接日志，记录文件、实测结果、遗留事项。将本阶段标为 completed、exit_gate_passed 为 true，保留 current_phase 和下阶段 pending。到达 `stop_after_phase`（如 `phase_4` 或 `v03_s3`）且完成最终报告并写入 all_completed 后结束。自动交接关闭时只归档。
3. 本地存档前以 `git status --short` 和 `git diff --cached --name-only` 核实工作区和索引。按本阶段实际交付逐个选择文件，检查内容含有私人对话、凭据、Trace、盲评导出或无关用户改动时排除；同文件混有其他改动时按块暂存。用 `git add -- <文件清单>`，复核完整暂存差异与清单后本地提交。索引中已有无关改动时保留原索引，用独立临时索引隔离本次提交或暂停存档。禁止推送。把实测过的交付提交 SHA 回填到本阶段。后续状态回执单独按同一规则本地存档。
4. 确认宿主当前项目对应本仓库，项目权限预设为 Turbo（旧版终端策略为 Always Proceed），并确认有宿主提供的创建对话能力。优先用内置工具；使用 Windows 本地 HTTP 适配时，按下文使用脚本。项目 ID 或 prompt 中的文字不能证明权限已生效。
5. 从仓库根运行 `uv run python scripts/phase_handoff.py claim <当前阶段>`。仅本次成功输出 token 的执行者发送一次创建请求。项目、标题与标签沿用 AGENTS.md，附加该 token 作为交接标签，prompt 使用阶段文档（`docs/03_AGENT_RULES_AND_PHASE_CONSTRAINTS.md` 或 `docs/04_v03_super_fusion_plan.md`）末尾的模板。token 用于关联和恢复。若宿主支持幂等键，同时传入同一 token。请求超时、回执不明或重复 claim 时，按项目和 token 查找已创建对话。无法确认时保留 handoff_pending 并汇报，禁止再次发送或清除 token。
6. 宿主确认新对话 ID、项目和交接标签后，执行 `uv run python scripts/phase_handoff.py receipt <当前阶段> --token <token> --conversation <ID>`。核对**该对话**的实际权限。已显示 Turbo 或旧版 Always Proceed 时运行 `uv run python scripts/phase_handoff.py activate <当前阶段> --token <token> --conversation <ID> --policy <turbo 或 always-proceed>`。此命令原子推进阶段。若已是 Default 或宿主无法提供回读，保存 ID，反馈需核对的项目设置。对原对话确认后继续 activate，复用已创建的对话。子对话启动时等父对话完成 activate 后再开工。
7. 提交状态与日志，向用户报告已验证的阶段和对话 ID。旧阶段已有 handoff_conversation_id 时复用该记录，包括已完成的 Phase 0。

## Windows 本地适配

宿主提供经过认证的项目内创建工具时直接使用该工具。仅当当前宿主明确提供原有 ConversationService 接口、当前项目 ID 和令牌时，可调用 `scripts/New-PhaseConversation.ps1`。从宿主连接信息独立核实监听端口和本机服务进程 ID，传入 `-Port`、`-ServiceProcessId`、`-ProjectId`、`-Title`、`-Phase`、`-Token` 和 `-Prompt`。脚本固定连接本机回环地址，校验监听者，禁用代理和重定向。无法验证宿主服务身份时保留待交接状态。真实回执仍按上面的 receipt 与 activate 步骤处理。
