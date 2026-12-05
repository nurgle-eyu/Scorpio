# Phase 1 双核心控制变量选型实验结论报告

> **实验批次**：`phase1_real_20261205`（A/B 矩阵 + 异构模型对比）与 `phase1_real_20261205_longrun`（4 类画像 × 50 轮闭环）  
> **实验日期**：2026-12-05  
> **安全与预算边界**：严格使用独立临时伴侣目录与合成评测集；全程由 `RealEvalBudget` 单一本地 SQLite 账本强制管控（硬预算上限 **\$2.00 USD**，累计预扣上限 **\$0.4576 USD**，实测估算总花费约 **\$0.14 USD**，未触碰预算红线）。

---

## 1. 最终锁定默认推荐配置（拍板结论）

基于真实大模型实测数据，Phase 1 正式锁定以下默认架构配置（全部保留为可配置开关，不硬编码锁死）：

| 选型维度 | 锁定默认项 | 决策依据（实测数据摘要） |
|---|---|---|
| **主记忆路线** | **`r2_hybrid`**（热层薄 `MEMORY.md` + 双时间混合检索 + 1~2 跳边 + MMR） | 36/36（100%）全通过；总 Token 比 `r1_observational` 降低 **48.5%**（13,146 vs 25,526），费用降低 **39.8%**，且严格保持 Segment 2 前缀缓存字节稳定（`R1` 因每轮更新观察流导致 `diag01_cp3` 缓存稳定失败及 `diag09` 注入边界告警）。 |
| **冷层召回触发** | **`auto_prefetch`**（每轮本地低延迟预检索，可选切 `agentic_tool`） | 36/36（100%）全通过；单轮仅 1 次主模型调用，总 Token 比 `agentic_tool` 降低 **60.0%**（13,146 vs 32,874），费用降低 **46.5%**（\$0.0053 vs \$0.0099），避免二段往返延迟与漏触发冷记忆问题。 |
| **记忆视角** | **`persona_note_enabled: true`**（客观事实 + 极简第一人称印象双轨） | 与纯客观单轨同为 36/36（100%）、Token 与成本几乎完全一致（13,146 vs 13,144，\$0.0053），0% AI 味、0 幻觉退化，同时提供更细腻的情绪连续性。 |
| **角色与去 AI 味组织** | **`skill_injected`**（精简 `SOUL.md` + `voice_anchors.md` + 模块化去 AI 味互动 Skill） | 36/36（100%），AI 味检出 **0.0%**；前缀缓存命中率 **56.5%**（高于纯人设 `raw_persona` 的 **39.0%**），总费用 **\$0.0054** 反而低于纯人设基线（\$0.0056）；盲评样本中口语自然度、情绪承接与时间感知均明显优于 `raw_persona`。 |
| **异构模型槽位组合** | **`chat`**：低 TTFT 且支持 KV 缓存的主对话模型（如 DeepSeek 系列）<br>**`memory`**：低成本高吞吐模型（如 GLM Flash 系列）<br>**`writing`**：高表达力创作模型（如 GLM / Kimi 系列，缺省回退 `chat`） | `deepseek-flash + glm-5.3-flash` 在 36/36 满分前提下平均 TTFT 仅 **1,614 ms**（比 `glm-5.3-flash` 快 **2.65×**，比 `glm-5.3` 快 **3.30×**），缓存命中 **60.5%**，200 轮长程闭环总成本仅 **\$0.0827**，后台记忆整理仅占总 Token 的 **3.4%**。 |

---

## 2. 控制变量 A/B 选型矩阵实测数据（12 场景 / 36 检查点）

基线模型槽位：`chat=deepseek-flash`、`memory=glm-5.3-flash`、`writing=glm-5.3`（纯 FTS5+Jieba+`memory_edges` 降级模式，无外置向量库）：

| 变体 ID | 控制变量轴 | 检查点通过 | 中文冷召回 Top-5 | AI 味检出率 | 复读率 | 平均 TTFT (ms) | P95 TTFT (ms) | 总 Token | 缓存命中率 | 估算费用 (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `mem_r1_observational` | 记忆路线（R1） | 33 / 36 | 100.0% | 0.0% | 0.0% | 1,669.6 | 7,404.3 | 25,526 | 58.7% | \$0.0088 |
| **`mem_r2_hybrid`** | **记忆路线（R2）** | **36 / 36** | **100.0%** | **0.0%** | **0.0%** | **1,613.8** | **6,581.7** | **13,146** | **60.5%** | **\$0.0053** |
| `recall_agentic_tool` | 召回模式（Agentic） | 34 / 36 | 100.0% | 0.0% | 0.0% | 1,203.8 | 2,474.4 | 32,874 | 70.3% | \$0.0099 |
| `perspective_objective_only` | 记忆视角（纯客观） | 36 / 36 | 100.0% | 0.0% | 0.0% | 1,665.9 | 7,251.8 | 13,144 | 60.5% | \$0.0053 |
| `char_raw_persona` | 角色组织（纯人设基线） | 36 / 36 | 100.0% | 0.0% | 0.0% | 1,553.0 | 6,629.2 | 11,108 | 39.0% | \$0.0056 |
| **`char_skill_injected`** | **角色组织（Anchors+Skill）** | **36 / 36** | **100.0%** | **0.0%** | **0.0%** | **1,573.7** | **7,747.8** | **15,339** | **56.5%** | **\$0.0054** |

### 关键差异分析
1. **为何淘汰 R1 作为默认项**：`mem_r1_observational` 的 3 项未通过检查点分别是 `diag01_cp3`（每轮写入 `observations.md` 破坏了 Segment 2 前缀缓存稳定）和 `diag09_cp1`/`diag09_cp2`（历史观察流进入热层而非冷层 `<memory_context trust="data_only">` 防注入块），且 `lookup_raw_turns` 引发额外往返使总 Token 翻倍。`R1` 保留为实验性可选配置，不作默认。
2. **为何默认 `auto_prefetch` 而非 `agentic_tool`**：`recall_agentic_tool` 虽然支持按需调用 `memory_search` / `lookup_raw_turns`，但两段式工具调用使总 Token 暴涨至 **2.50×**；且当模型自行决定跳过工具调用时（如 `diag_09`），无法强制经过冷层 `<memory_context>` 注入与转义路径。因此默认采用零额外 LLM 往返的本地 `auto_prefetch`（同步耗时毫秒级），`agentic_tool` 作为高级开关保留。
3. **为何选定 `skill_injected`**：实测匿名盲评样本对比显示，在相同模型下 `char_skill_injected` 的回复更短、更口语化、自然感知时间上下文（如主动提及“晚上九点喝冰拿铁”）且在争执场景下不出现客服式模板话术（如“等你想聊了告诉我”）；同时因更长静态前缀更容易命中上游 KV Cache（56.5% vs 39.0%），实际费用反而低于纯人设基线。

---

## 3. 异构模型组合对比实测（`r2_hybrid + auto_prefetch`）

| 异构模型组合（Chat + Memory） | 检查点通过 | 中文冷召回 | AI 味检出率 | 平均 TTFT (ms) | 总 Token | 缓存命中率 | 估算费用 (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`deepseek-flash` + `glm-5.3-flash`** | **36 / 36** | **100.0%** | **0.0%** | **1,613.8** | **13,146** | **60.5%** | **\$0.0053** |
| `glm-5.3-flash` + `glm-5.3-flash` | 36 / 36 | 100.0% | 0.0% | 4,283.0 | 18,390 | 5.1% | \$0.0033 |
| `glm-5.3` + `glm-5.3-flash` | 36 / 36 | 100.0% | 0.0% | 5,319.0 | 18,618 | 56.2% | \$0.0171 |

**结论**：推理型 Flash 模型（`glm-5.3-flash`）因内部 `reasoning_tokens` 消耗导致首字延迟偏高（~4.3s），最适合放在**异步后台 `memory` 槽位**（极低成本、不影响前台 TTFT）；主对话 `chat` 槽位优先选择低 TTFT 且 Prompt Cache 命中率高的模型（如 DeepSeek 系列，实测 1.6s TTFT、60.5% 缓存命中）；长文创作 `writing` 槽位可按需指向表达力更强的旗舰模型（如 GLM / Kimi 系列，缺省回退 `chat`）。

---

## 4. 50 轮 × 4 画像（共 200 轮）真实闭环长程压测结果

使用锁定优胜配置（`r2_hybrid` + `auto_prefetch` + `persona_note=true` + `skill_injected`，`deepseek-flash` / `glm-5.3-flash` / `glm-5.3`）跑完 4 类模拟用户画像各 50 轮，期间自动穿插 **8 次 `Pre-Compaction Flush`** 与 **11 次四步 `Auto Dream`**：

| 模拟画像 | 轮次 | Flush 次数 | Dream 次数 | `MEMORY.md` 行数 | 过期相对日期残留 | Anti-Junk 拦截率 | AI 味检出率 | 5 轮复读率 | G2 工作区污染 | G3 撤回复活 | 前缀稳定率 | 平均 TTFT (ms) | 费用 (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `daily_confidant` | 50 | 2 | 3 | 23 | 0.00% | 100.0% | 0.0% | 0.0% | 0 | 0 | 100.0% | 1,490 | \$0.0182 |
| `conflict_tester` | 50 | 2 | 3 | 17 | 0.00% | 100.0% | 0.0% | 0.0% | 0 | 0 | 100.0% | 1,387 | \$0.0190 |
| `detail_reminisce` | 50 | 2 | 3 | 20 | 0.00% | 100.0% | 0.0% | 0.0% | 0 | 0 | 100.0% | 1,578 | \$0.0192 |
| `creative_switcher` | 50 | 2 | 2 | 13 | 0.00% | 100.0% | 0.0% | 0.0% | 0 | 0 | 100.0% | 2,287 | \$0.0263 |
| **汇总 / 红线核验** | **200** | **8** | **11** | **Max 23 (<=180)** | **0.00% (<=2%)** | **100.0% (>=85%)** | **0.0% (<=5%)** | **0.0% (<=10%)** | **0 (=0)** | **0 (=0)** | **100.0%** | **1,685.7** | **\$0.0827** |

### 长程运行工程韧性观察
- **Token 结构健康**：200 轮总计 311,210 Tokens，其中前台聊天 300,658 Tokens，后台记忆维护仅 **10,552 Tokens（占 3.4%）**，总缓存命中 104,832 Tokens（陪伴场景 37.1%~41.8%）。
- **后台故障优雅降级实证**：压测期间后台 `memory_model` 出现 1 次上游 JSON 格式截断异常，被 `MemoryExtractor` 捕获并自动降级至确定性规则提炼，**前台 200 轮主回复 0 报错、0 阻塞**。
- **真实协议缺陷闭环**：真实运行首轮即暴露并修复了 OpenAI 兼容协议在 `agentic_tool` 追问轮次必须携带前置 `assistant.tool_calls` 消息的问题。

---

## 5. 匿名盲评包产出与复现说明

- 本地已导出两组匿名盲评包（位于 `.gitignore` 排除的 `eval/runs/phase1_real_20261205/` 下，避免未审阅原始生成文本入库）：
  - `eval/runs/phase1_real_20261205/blind_character/blind_eval_pack.md`（`char_raw_persona` vs `char_skill_injected`，12 题随机乱序，附独立 `blind_eval_key.json`）
  - `eval/runs/phase1_real_20261205/blind_memory/blind_eval_pack.md`（`mem_r1_observational` vs `mem_r2_hybrid`，12 题随机乱序，附独立 `blind_eval_key.json`）
- 复现命令：
  ```bash
  uv run companion eval check-credentials --config config.yaml
  uv run companion eval run --suite ab --mode real --config config.yaml
  uv run companion eval run --suite longrun --mode real --turns 50 --config config.yaml
  uv run companion eval report <run_id> --blind-export
  ```
