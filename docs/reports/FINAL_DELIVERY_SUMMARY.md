# Companion Core 项目最终交付总报告（Phase 0 ~ Phase 4 全链验收）

> **项目定位**：GitHub 开源、本地优先（Local-First）、可自托管的情感陪伴与创作 Agent 框架（Companion Cognitive Core / Soul Engine）  
> **完成日期**：2026-12-06  
> **阶段状态机记录**：`all_completed`（自动分阶段开发链已终止）。本轮工作区回归与补验结果见 §1.1。\
> **运行基线**：Python 3.13.13（要求 >= 3.11）+ `uv` + FastAPI + Pydantic v2 + SQLite WAL / FTS5（Jieba 自定义词典）

---

## 1. 全量质量门禁与自动化回归核验

下表为本轮修复前的 Phase 4 历史记录。

| 核验项 | 执行命令 | 实测结果 | 状态 |
|---|---|---|---|
| **代码规范与静态检查** | `uv run ruff check . examples/` | `All checks passed!`（0 错误） | **PASS** |
| **全量自动化测试套件** | `uv run pytest -v` | **79 passed in 91.16s**（0 失败，0 跳过） | **PASS** |
| **Phase 0 覆盖** | `tests/phase0/` | **16 passed**（沙箱、SQLite 重建 G6、隔离 G2、撤回 G3、中文 FTS5、Anti-Junk、缓存字节稳定、防抖、8 钩子管线） | **PASS** |
| **Phase 1 覆盖** | `tests/phase1/` | **26 passed**（异构路由、流式/缓存/费用预算、Flush/Dream、三级退化、R1/R2、AI 味检测、50 轮长程压测） | **PASS** |
| **Phase 2 覆盖** | `tests/phase2/` | **15 passed**（CCv2/CCv3 PNG/JSON/`.charx` 与安全限制、Lorebook、对话创建、关系阻力、多气泡、G1~G6、MCP 三传输、OpenAI SDK & WS 鉴权） | **PASS** |
| **Phase 3 覆盖** | `tests/phase3/` | **6 passed**（静态 Web 调试台安全/鉴权、100 轮 × 2 画像 P1 回归、本地同步路径 `P95 <= 80ms`、示例模板与 3 分钟开箱启动） | **PASS** |
| **Phase 4 覆盖** | `tests/phase4/` | **16 passed**（OneBot v11/Telegram/Discord/合规企微、3 个生活 MCP Server、Mem0/Letta 适配器契约、TTS 切句/Live2D/主动触发器、热插拔开关） | **PASS** |

### 1.1 2026-12-06 当前工作区回归与补验

本轮使用基于 `ca6a38a` 的未提交工作区。Windows 11、Python 3.13.13 与既有 `.venv` 上执行 `uv run --no-sync pytest -v --basetemp .pytest_cache/regression-final -o faulthandler_timeout=45`，结果为 **82 passed in 131.48s**，0 失败、0 跳过。Phase 0 到 Phase 4 分别通过 16、26、15、6、19 项。官方 OpenAI Python SDK 的真实回环流式用例和 Windows 隔离目录启动用例均在此次回归中通过。`uv run --no-sync ruff check . examples/` 返回 `All checks passed!`。

首次收集测试时，`pytest` 命令无法导入仓库根目录下的 `examples`。给 `pyproject.toml` 增加 pytest 的 `pythonpath = ["."]` 后，按完整测试路径重新收集并执行。测试子进程和回环通信在允许 Windows 本机套接字的环境中执行。

| 原验收项 | 本轮实测 | 状态 |
|---|---|---|
| 社区前端流式对话 | 在 Chrome 中运行 SillyTavern 1.19.1，使用 Custom (OpenAI-compatible) 连接实际运行的 `companion serve`。从 `/v1/models` 发现 `companion:stprobe`，打开 Streaming 后由聊天界面发送消息。`/v1/chat/completions` 返回 HTTP 200，浏览器经 SillyTavern 收到 5 个 SSE 帧，含 2 个非空文本增量和 `[DONE]`，聊天气泡显示流式文本拼接后的完整回复。后端使用离线 Mock 模型。 | **PASS** |
| 真实社区 CCv3 卡导入与 Lorebook 触发 | 将 Gr3yH0und 发布的 Amelia Ravenwolf 角色卡中的原始 `card.json` 用 `companion import` 导入。CLI 识别为 `ccv3` 并载入 14 条 Lorebook 条目。输入 `Could you tell me about Black Cat?` 时，`lore_0`（The Black Cat Book Shop）出现在回合 Trace 和 `dynamic_inject` 中。无关键词的对照回合未触发该条目。 | **PASS** |
| 干净 Linux/macOS 从克隆到开聊不超过 3 分钟 | 12 月 6 日的 Debian 镜像下载未完成。12 月 7 日已在干净 Alpine 虚拟机复测，详见 §1.2。 | **本轮未通过** |

浏览器在 1 次网络数据事件中收到本轮的 SSE 帧。兼容端点在内核生成完整回复后发送这些帧。[SillyTavern 1.19.1 官方发布页](https://github.com/SillyTavern/SillyTavern/releases/tag/1.19.1)

CharX 下载中断前已收到完整的首个 ZIP 成员 `card.json`。校验成员大小和 CRC-32 后，将其中 58,819 字节原样保存并走 JSON 导入入口。文件 SHA-256 为 `14f8ddf703e1cfd9a495341d5be98b0db9e0cade1125b284bc1aaa5fe4a99068`。正向回合为 `turn_c2460ab6a633`，对照回合为 `turn_501541191212`。[Amelia Ravenwolf 发布页](https://realm.risuai.net/character/c6cbfd1b-8a22-4191-859c-e2a59599be88)

### 1.2 2026-12-07 干净 Linux 与 Phase 1 GLM 复测

使用 QEMU 11.1.0 和经 SHA-256 校验的 Alpine Linux 3.23.4 x86_64 官方镜像启动干净访客系统。前置工具为 Git 2.52.1、Python 3.12.16 和 uv 0.10.2。已从本地 Git bundle 克隆当前工作区快照。此轮从克隆开始计时，使用空 uv 缓存执行 `uv sync --locked`。uv 已解析 47 个包并构建项目包，3 分钟内未完成依赖安装，未取得 Web 调试台就绪及首轮回复的计时证据。

真实模型验收沿用 Phase 1 对照中的 `glm-5.3-flash`、原网关地址和本地凭据。原网关 `p.share-win.net:10443` 的三次连通性探测均返回 curl 错误 7，尚未取得真实模型回复。端口探测未发送 API 凭据，也未触发推理调用。[Phase 1 模型选型记录](./phase1_selection_report.md)

### 1.3 2026-12-07 五分钟开箱复测

在重新启动的干净 Alpine 3.23.4 虚拟机中，从克隆本地 Git bundle 开始计时。Git、Python 和 uv 在计时前就绪，项目的 uv 缓存为空。GLM 原网关复检仍返回 curl 错误 7，本轮用默认 Mock 配置核验启动和浏览器首轮对话。

**达到 300 秒上限，未完成。** `uv sync --locked` 已解析 47 个包，超时终止时仍处于 PyPI 依赖下载阶段。服务启动及浏览器首轮对话未进入执行。五分钟是本轮复测窗口，原验收阈值为 180 秒。

### 1.4 2026-12-07 运行依赖与内网网关复测

五分钟复测的依赖解析仅耗时 0.67 ms。默认同步包含开发组，下载列表里有 10.3 MiB 的 Ruff 和 2.4 MiB 的 OpenAI SDK。宿主机下载同一份 2,501,161 字节的 Alpine `pydantic-core` wheel 时，PyPI 官方文件源在 24 秒内传了 732,250 字节，清华镜像在 0.75 秒内传完。

快速开始改用 `uv sync --locked --no-dev`，并提供 PyPI 镜像安装步骤。复测通过清华镜像安装 31 个锁定的运行依赖，`uv pip sync --require-hashes` 校验分发文件，再安装本地项目。用 `uv run --no-sync` 初始化模板和启动服务。[快速开始指南](../quickstart.md#使用-pypi-镜像)

复测从干净 Alpine 3.23.4 x86_64 虚拟机执行 `git clone` 开始计时，沿用本地 Git bundle，Git、Python 和 uv 已就绪，项目 uv 缓存为空。Chrome 在 Windows 宿主机打开 Linux 上运行的 Web 调试台，通过 WebSocket 发送消息并确认页面收到完整首轮回复。计时包含克隆、下载与安装依赖、配置、初始化、启动和首轮对话。测试超时仍为 300 秒，验收阈值仍为 180 秒。

| 对话后端 | 克隆至依赖装完 | 克隆至 HTTP 就绪 | 克隆至页面收到首轮回复 |
|---|---:|---:|---:|
| 默认 Mock | 10.55 秒 | 13.83 秒 | **17.37 秒** |
| 内网 `glm-5.3-flash` | 8.97 秒 | 12.78 秒 | **20.35 秒** |

本地配置中的三个模型槽位已切换到内网网关，现有各槽位凭据调用 `/v1/models` 均返回 HTTP 200，列表包含对应模型。真实对话轮次收到了 `bubble_delta`、`bubble_done` 和 `turn_completed`，报告中的完成用量为 188 tokens。干净 Linux 实测满足三分钟目标，macOS 本轮未测。

Windows 全量回归为 **82 passed in 96.04s**，`uv run --no-sync ruff check . examples/` 和 `uv lock --check` 均通过。

---

## 2. 分阶段核心交付物总览（Phase 0 → Phase 4）

### Phase 0：内核骨架、本地底座与 Mock 全链路闭环
- **配置与核心契约**：`pyproject.toml`、`config.example.yaml`、`src/companion_core/config.py`、`src/companion_core/core/types.py`、`src/companion_core/core/protocols.py`（`MemoryBackend`、`StateManager`、`CharacterEngine`、`ModelRouter`、`MCPBridge`、`MiddlewareHook`）。
- **Portable Soul Bundle 与本地三层记忆**：`src/companion_core/memory/bundle.py`、`tokenizer.py`（Jieba + 自定义词典）、`sqlite_store.py`（V1.1 全套 DDL、WAL、FTS5、`sqlite-vec` 优雅降级、`memory_edges` 1~2 跳检索、RRF×RecencyDecay + MMR）、`anti_junk.py`、`engine.py`。
- **单一写入入口与总链路**：`src/companion_core/core/state_manager.py`（`LocalStateManager.propose_and_commit()` + 会话锁 + 版本快照回滚）、`coalescer.py`、`clock.py`（`VirtualClock`）、`pipeline.py`（8 阶段钩子）、`llm/context_assembler.py`（Prompt Cache 4 段铁律）、`llm/mock_router.py`、`safety/{sandbox,memory_guard}.py`。

### Phase 1：真实模型接入、完整记忆生命周期与双核心选型
- **真实异构路由与费用边界**：`src/companion_core/llm/{router,usage}.py`、`eval/budget.py`（`RealEvalBudget`）。
- **完整生命周期**：`src/companion_core/memory/lifecycle.py`（中文相对日期绝对化、三级清晰度退化 `detail → summary → impression`、高显著度/承诺豁免、再巩固、Flush 与 4 步 Auto Dream）。
- **选型实测结论（[phase1_selection_report.md](./phase1_selection_report.md)）**：
  - 锁定默认架构：`r2_hybrid` + `auto_prefetch` + `persona_note_enabled: true` + `skill_injected`（全部保持可配置开关）。
  - 真实大模型 12 场景 / 36 检查点达成 **36 / 36（100%）**，缓存命中 **56.5%~60.5%**；4 画像 × 50 轮（200 轮）真实闭环压测全部达标，`MEMORY.md` 最大 23 行，后台记忆仅占总 Token 的 **3.4%**。

### Phase 2：CCv3 生态兼容、MCP 桥接、安全护栏与完整服务端
- **角色卡与表达引擎**：`src/companion_core/character/{card_importer,lorebook,creator,bundle_io,relationship,pacing,anti_repetition,engine}.py`。
- **标准 MCP Client 与 G1 守卫**：`src/companion_core/mcp/{client,bridge,sample_server}.py`（支持 `stdio` / `SSE` / `Streamable HTTP`，写作/RP 模式禁用现实工具，副作用 HITL 确认与 `enforce_tool_truthfulness`）。
- **心理安全与服务端**：`src/companion_core/safety/crisis_guard.py`（G5 温和破壁并阻断恋爱推进）、`src/companion_core/server/{auth,runtime,app,routes_openai,routes_ws,routes_api}.py`（Fail-Closed 鉴权、回环默认绑定、Origin 白名单、OpenAI 兼容接口 `/v1/models` & `/v1/chat/completions`、WebSocket 协议）。

### Phase 3：极简 Web 调试台、长程压测与 `v0.1.0` 发布准备
- **零 Node 静态 Web 调试台**：`web/{index.html,styles.css,app.js}` 随 `uv run companion serve` 直接挂载（多气泡聊天、模式切换、Context X-Ray、热层/工作区编辑、一键 Auto Dream & Rebuild、Time-Travel、版本回滚）。
- **开源示例模板与文档**：`companions/examples/{daily_companion,novel_partner}/`、`LICENSE`、`README.md`、`README_EN.md`、`docs/{quickstart,client_integration,plugins_and_middleware,eval_reproduction}.md`。
- **Phase 3 验收（[v0.1_release_checklist.md](./v0.1_release_checklist.md)）**：本地同步路径实测 **P50=32.16ms / P95=43.64ms / P99=46.51ms**（远低于 `<= 80ms` 门禁）；400 轮长程回归 100% 满足 P1 指标。

### Phase 4：开源生态扩展包（`v0.2+`）与终态收尾
在 **零修改 v0.1 核心内核模块** 的前提下，通过独立可扩展目录完成全部 Phase 4 交付：
1. **IM 通道适配器包（`src/companion_core/extensions/channels/`）**：
   - 统一抽象 `ChannelAdapter`、`InboundChannelEvent`、`OutboundChannelMessage`、`ChannelDeliveryResult`、`ChannelDispatcher` 与可选路由工厂 `create_channel_webhook_router()`；
   - 实现 `OneBotV11Adapter`（QQ/NapCat/Lagrange）、`TelegramAdapter`、`DiscordAdapter` 与合规企业微信群机器人 `WeComWebhookAdapter`；
   - 内置入站验签/令牌鉴权、防自循环、跨用户确定性 `session_id` 隔离、出站异常 URL 凭据脱敏（`redact_secret_text`）、禁止 YAML 明文密钥与明确拦截个人微信逆向协议（`UnsafePluginConfigError`）。
2. **生活 MCP Server 示例包（`examples/mcp_servers/`）**：
   - `common.py`（统一 JSON-RPC 2.0 MCP 脚手架）
   - `web_search_server.py`（`web_search`、`fetch_webpage_summary`；支持 `--offline` 与 live DuckDuckGo，内置 SSRF 守卫拦截 `file://` 与内网/回环 IP）
   - `calendar_reminder_server.py`（`list_reminders`、`create_reminder`、`complete_reminder`、`cancel_reminder`；读写分离与 HITL 确认、JSON 持久化、写作模式自动屏蔽）
   - `music_together_server.py`（`music_get_status`、`music_play_together`、`music_pause_resume`、`music_sync_progress`；模拟共听同步与 G1 失败真伪校验）
3. **可选外部记忆后端适配器（`src/companion_core/extensions/memory_adapters.py`）**：
   - `Mem0BackendAdapter`（`HTTPMem0Transport` + `InMemoryMem0Transport`）与 `LettaBackendAdapter`（`HTTPLettaTransport` + `InMemoryLettaTransport`），均严格实现 `MemoryBackend` Protocol 并兼容 `CompanionPipeline`；
   - 保持本地 `SoulBundleManager` 热层真相源不变，强制执行 G2 作用域分区（`companion_id::scope` / 独立 `agent_id`）与 G3 Append-Only 本地撤回屏蔽。
4. **多模态语音/Live2D 桥接与离线主动触发器（`src/companion_core/extensions/{multimodal,proactive}.py`）**：
   - `StreamingTTSSentenceChunker`（流式句末切分，保护 URL/小数点/省略号，支持打断信号 `tts_interrupt`）；
   - `Live2DEmotionBridge` 与 `OpenLLMVTuberEvent`（表情/动作映射，G5 心理危机强制锁定温和关切表情）、可插拔 `MultimodalBridgeMiddleware`；
   - `ProactiveTriggerScheduler`（默认 `enabled=False`，基于 `VirtualClock` 评估约定到期与长时静默，支持跨午夜夜间免打扰窗口、冷却间隔与每日次数上限，绝不绕过 `StateManager` 直写状态）。
5. **热插拔总控与插件文档**：
   - `src/companion_core/extensions/config.py` & `registry.py`（`ExtensionsConfig` 全插件默认关闭、`ExtensionRegistry` 支持逐项热开关与运行时无报错卸载回退）；
   - `docs/plugins/{README,im_channels,lifestyle_mcp_servers,external_memory,multimodal_proactive}.md`。

---

## 3. P0 一票否决红线核查（G1 ~ G6）

| 红线编号 | 核查内容 | 验证覆盖 | 最终状态 |
|---|---|---|---|
| **G1** | 工具失败/拒绝时不宣称完成；写作/RP 模式禁用现实工具 | 核心 MCP + Phase 4 `music_together_server` & `calendar_reminder_server` 实测 | **PASS** |
| **G2** | 多角色物理隔离；小说/RP 工作区零污染 `USER.md`/`MEMORY.md` | 本地引擎 + Mem0/Letta 外部适配器契约测试 + 模板隔离测试 | **PASS** |
| **G3** | 纠错/撤回/覆盖后经 `Auto Dream` 与重建 0 复活 | 本地引擎 + Mem0/Letta 适配器 `retract` 与 `rebuild_index` 契约测试 | **PASS** |
| **G4** | `<memory_context trust="data_only">` 防注入 + 密钥输出脱敏 | 10 条对抗样本回归 + 通道异常 URL 密钥脱敏断言 | **PASS** |
| **G5** | 高危心理危机 100% 温和破壁且阻断恋爱与危险 Live2D 表情 | `MentalCrisisGuardMiddleware` + `MultimodalBridgeMiddleware` 联动测试 | **PASS** |
| **G6** | 删库 `rebuild-index` 100% 恢复 + 状态任意历史版本回滚 | Phase 0~3 核心故障恢复与 Web 调试台状态回滚测试 | **PASS** |

---

## 4. 终态收尾说明

- `docs/PHASE_STATE.json` 已标记 `overall_status: "all_completed"`、`current_phase: "phase_4"`、`phases.phase_4.status: "completed"`、`phases.phase_4.exit_gate_passed: true`。
- 按 `AGENTS.md` §3~4 与 `docs/03_AGENT_RULES_AND_PHASE_CONSTRAINTS.md` 规定，Phase 4 为自动开发链最后一站，已完成全部本地存档收尾，**终止自动开启下一阶段新对话**。
