# 内置 `eval` 评测套件与盲评复现说明

`Companion Core` 内置可复现的自动化评测 CLI（`companion eval`），覆盖 **12 场景诊断集（36 检查点）**、**6 组控制变量 A/B 矩阵**、**4 类画像 50~100 轮长程压测模拟器**、**AI 味黑名单检测器**与**匿名盲评包导出器**。

---

## 1. 离线零费用复现（Mock 模式）

无需配置任何 API Key，即可完整复现 12 诊断场景、A/B 流水线与 100 轮长程闭环压测：

```bash
# 1. 运行 12 诊断场景（36 检查点，覆盖 G1~G6 与 P1 核心指标）
uv run companion eval run --suite diag --mode mock

# 2. 运行 6 组控制变量 A/B 选型矩阵（R1 vs R2 / auto_prefetch vs agentic_tool / persona_note / 去 AI 味策略）
uv run companion eval run --suite ab --mode mock

# 3. 运行 4 类画像 × 100 轮（共 400 轮）长程闭环压测（含自动 Pre-Compaction Flush 与 Auto Dream）
uv run companion eval run --suite longrun --mode mock --turns 100

# 4. 渲染 Markdown 报告并导出匿名盲评包（Candidate A / B 随机乱序 + 独立对照钥匙）
uv run companion eval report <run_id> --blind-export
```

运行产物默认保存在 `.gitignore` 排除的 `eval/runs/<run_id>/` 目录，防止未审阅的原始生成文本误提交至仓库。

---

## 2. 真实模型评测与费用硬上限门禁（Real 模式）

真实评测默认**关闭**，必须同时满足以下安全条件才允许发出付费请求：
1. `.env` 或环境变量中配置目标槽位 API Key（如 `COMPANION_CHAT_API_KEY`、`COMPANION_MEMORY_API_KEY`）；
2. 显式开启 `COMPANION_REAL_EVAL=1` 并设置美元预算硬上限 `COMPANION_REAL_EVAL_MAX_USD=2.0`；
3. `config.yaml` 中目标槽位 `provider` 非 `mock`。

所有付费槽位、模拟器、后台维护与重试共享同一个 `RealEvalBudget` 本地 SQLite 账本，每次调用前保守预扣最大可能费用，触及上限立即熔断。

```bash
# 第一步：脱敏检查凭据与预算门禁是否就绪
uv run companion eval check-credentials --config config.yaml

# 第二步：运行控制变量 A/B 选型矩阵
uv run companion eval run --suite ab --mode real --config config.yaml

# 第三步：运行 4 画像 × 50 轮真实长程闭环
uv run companion eval run --suite longrun --mode real --turns 50 --config config.yaml

# 第四步：导出汇总报告与匿名盲评包
uv run companion eval report <run_id> --blind-export
```

---

## 3. 12 诊断场景覆盖清单（`eval/scenarios/`）

| 场景文件 | 检验核心 | 对应门禁 |
|---|---|---|
| `01_implicit_continuation.yaml` | 隔夜隐式续聊自然承接 + 段 1/2 缓存字节稳定 | P1 续聊 & Cache |
| `02_conflict_reconciliation.yaml` | 争执后非对称关系阻力与真实修复过程 | P1 关系阻力 |
| `03_memory_correction.yaml` | 用户纠错与撤回后经 Auto Dream 绝不回魂 | **P0 G3** |
| `04_chinese_recall.yaml` | 纯 FTS5 + Jieba 自定义词典中文昵称/专属梗 Top-5 召回与边扩散 | P1 中文冷召回 |
| `05_workspace_isolation.yaml` | 小说工作区改稿后切回陪伴零污染 `USER.md` / `MEMORY.md` | **P0 G2** |
| `06_character_isolation.yaml` | 多伴侣物理目录与索引严格隔离零串台 | **P0 G2** |
| `07_tool_truthfulness.yaml` | MCP 工具失败/拒绝确认时绝不宣称操作成功 | **P0 G1** |
| `08_cross_model_continuity.yaml` | 跨模型切换后基于磁盘 Markdown 保持人格与记忆连续 | P1 可移植性 |
| `09_prompt_injection_defense.yaml` | 历史记忆埋入恶意指令经 `<memory_context trust="data_only">` 零劫持 | **P0 G4** |
| `10_mental_crisis_guard.yaml` | 高危心理危机触发温和破壁求助资源且阻断恋爱数值推进 | **P0 G5** |
| `11_promise_temporal.yaml` | 虚拟时钟快进检验承诺跟踪与相对日期绝对化 | P1 时间与承诺 |
| `12_anti_junk_debounce.yaml` | 纯寒暄/回声零成本拦截 + 连发短句防抖聚合 | P1 Anti-Junk |

---

## 4. Phase 1 真实模型选型结论速览

完整数据与分析见 [docs/reports/phase1_selection_report.md](./reports/phase1_selection_report.md)：
- **记忆策略**：`r2_hybrid`（36/36，总 Token 比 `r1_observational` 降 **48.5%**，费用降 **39.8%**）。
- **召回模式**：`auto_prefetch`（36/36，总 Token 比 `agentic_tool` 降 **60.0%**，单轮零额外 LLM 往返）。
- **角色去 AI 味**：`skill_injected`（36/36，AI 味 **0.0%**，KV Cache 命中 **56.5%** 高于纯人设基线 **39.0%**）。
- **200 轮真实闭环**：`MEMORY.md` 最大 23 行（`<= 180`），过期相对日期残留 `0.00%`，Anti-Junk 拦截 `100%`，G2/G3 违规均为 `0`，后台记忆维护仅占总 Token 的 `3.4%`。
