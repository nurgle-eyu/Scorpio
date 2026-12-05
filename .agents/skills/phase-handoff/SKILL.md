---
name: phase-handoff
description: >-
  Runbook for verifying a completed Companion Core development phase (Phase 0 to Phase 4),
  updating PHASE_STATE.json and HANDOFF_LOG.md, creating a local git commit, and
  automatically spawning the next phase in a new Antigravity conversation via ConversationService.
---

# Phase Handoff Runbook（自动阶段验收与新对话交接）

仅在**当前阶段所有代码实现完成、准备收尾交接下一阶段**时激活并严格按顺序执行本 Runbook。

## Step 1：Exit Gate 硬性验证

1. 对照 `docs/03_AGENT_RULES_AND_PHASE_CONSTRAINTS.md` 中本阶段的强制准出核验命令，逐项实际执行：
   - 代码规范检查：`uv run ruff check .`
   - 全部回归测试与本阶段测试：`uv run pytest -v`
   - 本阶段专属核验（如 Phase 1 选型报告、Phase 2 P0 G1~G6 与 OpenAI SDK 联调、Phase 3 性能 P95 <= 80ms 与 Web 调试台探测）。
2. 若有任何测试失败或未达标，**禁止继续交接**，必须先修复。同一错误连续修复 3 次失败则将 `docs/PHASE_STATE.json` 置为 `"overall_status": "blocked"` 并停止汇报用户。

## Step 2：检查熔断与终止条件

读取 `docs/PHASE_STATE.json` 并判断：
1. 若当前阶段为 `phase_4`（或等于 `stop_after_phase`）：
   - 将 `phase_4.status` 置为 `"completed"`、`exit_gate_passed: true`、`overall_status: "all_completed"`。
   - 追加 `docs/HANDOFF_LOG.md` 与 `docs/reports/FINAL_DELIVERY_SUMMARY.md`，执行本地 `git commit`。
   - **直接结束并向用户汇报全部 Phase 0~4 开发完成，禁止调用 `CreateConversation`。**
2. 若当前阶段需要人工输入却缺失（如 Phase 1 缺少真实模型 API Key 无法运行真实选型对照）：
   - 将 `overall_status` 置为 `"waiting_for_user"`，在 `HANDOFF_LOG.md` 写明所需凭据与恢复命令。
   - **暂停并汇报用户，禁止跳过实验强行开新对话。**
3. 检查防重字段：若当前阶段的 `handoff_conversation_id` 已非空，说明已经开启过下一阶段对话，**禁止重复创建**。

## Step 3：更新状态机、交接日志与本地 Commit

1. 在 `docs/HANDOFF_LOG.md` 追加本阶段记录：
   - 完成交付物清单与关键文件路径
   - 实际运行的测试与验收指标结果
   - 已知边界与下一阶段重点提醒
2. 更新 `docs/PHASE_STATE.json`：
   - 当前阶段 `status = "completed"`, `exit_gate_passed = true`
   - 下一阶段 `status = "in_progress"`
   - `current_phase = <next_phase>`, `overall_status = "running"`, `last_updated = <ISO8601>`
3. 若仓库存在 `.git`，执行本地 `git add -A` 与 `git commit -m "feat(<phase>): complete <phase> and pass exit gates"`（**严禁 `git push`**），并将最新 commit SHA 回填到 `docs/PHASE_STATE.json`。

## Step 4：调用 Antigravity `ConversationService/CreateConversation` 自动开启下一阶段

> **权限说明**：`CreateConversation` 不含权限模式参数，严禁篡改宿主配置。新对话通过传入 `"projectId": "$ANTIGRAVITY_PROJECT_ID"` 自动继承用户在 Antigravity Project Settings 中为本项目配置的 Turbo / Always-Proceed 权限。

先确认环境变量 `ANTIGRAVITY_LS_ADDRESS`、`ANTIGRAVITY_CSRF_TOKEN`、`ANTIGRAVITY_PROJECT_ID` 是否存在，随后用 PowerShell 发送请求（若终端沙箱拦截本地端口，按沙箱规范仅对该单条命令使用 `BypassSandbox: true` 重试）：

```powershell
$body = @{
    projectId = $env:ANTIGRAVITY_PROJECT_ID
    title     = "[Companion Core] <NEXT_PHASE_LABEL>: <NEXT_PHASE_TITLE>"
    model     = "pro"
    tags      = @("companion-core", "auto-dev", "<next_phase>")
    prompt    = @(
        @{
            text = "你是 Companion Core 项目的自动化阶段开发 Agent。请立即按以下顺序开工：1. 读取根目录 AGENTS.md、docs/PHASE_STATE.json 和 docs/HANDOFF_LOG.md，确认当前阶段为 <next_phase> 并了解上一阶段产出；2. 读取 docs/01_master_architecture_design_V1.1.md、docs/02_interfaces_acceptance_and_phases_V1.0.md 与 docs/03_AGENT_RULES_AND_PHASE_CONSTRAINTS.md 中本阶段的交付清单、开发边界和准出标准；3. 严格在 <next_phase> 范围内完成全部实现与自动化验证；4. 全部 Exit Gate 通过后，激活 .agents/skills/phase-handoff/SKILL.md，更新状态与日志、执行本地 git commit，并自动开启下一阶段新对话（Phase 4 完成或遇阻断项则停止汇报）。"
        }
    )
} | ConvertTo-Json -Depth 6

$resp = Invoke-RestMethod `
    -Uri "http://$env:ANTIGRAVITY_LS_ADDRESS/product.v1.ConversationService/CreateConversation" `
    -Method Post `
    -ContentType "application/json; charset=utf-8" `
    -Headers @{
        "Connect-Protocol-Version" = "1"
        "x-antigravity-csrf-token" = $env:ANTIGRAVITY_CSRF_TOKEN
    } `
    -Body ([System.Text.Encoding]::UTF8.GetBytes($body))

$resp.conversation.id
```

1. 将返回的 `conversation.id` 回填写入 `docs/PHASE_STATE.json` 中本阶段的 `handoff_conversation_id`，并做一次轻量的 state 落盘。
2. 在当前对话输出简明收尾汇报（含本阶段验收摘要与已自动开启的新对话 ID/链接 `[<NEXT_PHASE_LABEL>](conversation://<new-conversation-id>)`），随后结束本对话。
