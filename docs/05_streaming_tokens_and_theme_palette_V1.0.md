# Companion Core 输出额度、实时流式与中性多色主题升级方案（V1.0）

> **文档定位**：承接 [04_desktop_app_and_ux_redesign_V1.0.md](./04_desktop_app_and_ux_redesign_V1.0.md) 落地实测后的体验优化专项，解决思考模型（如 `glm-5.3-flash` / DeepSeek / Qwen）在 RP 与小说写作模式下触发输出截断/空白气泡、等待延迟高，以及默认橙白配色过于接近 Claude 的视觉问题。

---

## 1. 实测问题复盘

在 `CompanionCore.exe` 实机使用 `glm-5.3-flash` 进行聊天与 RP 时，从本地 `traces.jsonl` 定位到四个体验瓶颈：

1. **`max_tokens` 默认过小（1024）导致思考模型空白气泡 / 半途截断**：
   - 带思考链（`reasoning_content`）的模型在回复前会先消耗 400~1000+ 隐藏推理 token；当上限只有 `1024` 时，RP/写作模式经常把 1024 token 全耗在推理里，导致正文 `content` 0 字符（界面呈现空白气泡）或被腰斩。
2. **首字等待过长（15~17 秒）**：
   - 隐藏推理耗时占大头，叠加 WebSocket 端此前等待整轮 `run_turn()` 完成后再统一推送气泡，用户无法实时看到逐字生成。
3. **首次引导保存模型时 `memory` 槽位未同步跟随**：
   - 默认配置下 `chat.model`（`mock-chat`）与 `memory.model`（`mock-memory`）字面不同，导致 `use_same_for_all` 被误判为 `false`，引导保存后 `memory` 仍停留在 `mock`。
4. **视觉配色过于像 Claude**：
   - 暖米白底 + 陶土橙主色与 Claude Desktop 过于相似，缺少干净克制的黑白极简默认观感以及用户自定义配色自由度。

---

## 2. 改造设计方案

### 2.1 输出额度（`max_tokens`）与思考控制（`disable_thinking`）
- **默认上限升级**：`ModelSlotConfig.max_tokens` 默认值由 `1024` 提升为 **`8192`**，范围放宽至 `64 ~ 65536`，同时支持 `null`（**自动/不限制**，请求体不传 `max_tokens`，直接沿用上游模型自身最大输出额度）。
- **前端可视化档位**（设置 → 模型与 API）：
  - `4096`（轻量日常）
  - `8192`（默认推荐，兼容主流 API 且够思考 + 长回复）
  - `16384`（长章节小说与深度 RP）
  - `32768`（超长文本 / 推理模型）
  - `自动不限制`（不传 `max_tokens`）
- **快速响应开关（`disable_thinking`）**：
  - 在模型配置中新增 `disable_thinking: bool`（默认关闭，用户可一键开启）；
  - 开启后，调用 OpenAI 兼容接口时附带 `enable_thinking: false` 与 `thinking: {"type": "disabled"}`，对 GLM / Qwen / DeepSeek 等思考模型跳过冗长隐形思维链，日常陪伴与快节奏 RP 响应速度显著提升。
- **空响应 / 截断安全兜底**：
  - 当上游模型因思考链耗尽 `max_tokens`（`finish_reason == "length"` 且正文为空）或返回空正文时，不再向界面推送空白气泡，而是返回清晰的中文原因提示，引导用户调大输出额度或关闭深度思考。
- **修复 `use_same_for_all` 首次引导判断**：
  - 当 `chat` 与 `memory` 均为 `mock`（初始未配置态）时，默认 `use_same_for_all = true`，首次保存主模型即可自动同步 `chat` 与 `memory` 槽位。

### 2.2 WebSocket 回复分片与输出校验

- `CompanionPipeline` 缓存本轮最终正文，完成 G1 工具回执校验和 G4 整段凭据脱敏后，由 `routes_ws.py` 发送 `bubble_delta`。通过校验的回复保留原分片，发生纠正时发送更正后的气泡。
- 模型生成期间可打断或确认工具调用。`turn_completed` 提供最终 `bubbles` 数组，用于对齐陪伴模式的气泡切分。

### 2.3 中性极简黑白默认主题 + 用户可选多色盘
- **默认外观去 Claude 化**：
  - 默认改为 **「纯净白 + 极简墨黑」** 中性极简视觉（纯白画布 `#FFFFFF`、柔和浅灰边栏 `#F7F7F8`、深墨正文 `#18181B`、黑白高对比按钮 `--accent-fg` 自适应），彻底告别橙白既视感。
  - 深色模式升级为 **「深邃黑」**（`#111113` / `#18181B`），干净利落。
- **开放 6 套用户可选主题强调色**（设置 → 外观与配色，即时切换并本地持久化）：
  1. `graphite` **极简墨黑**（默认，黑白无彩色极简）
  2. `indigo` **晴空靛蓝**
  3. `emerald` **松烟青绿**
  4. `violet` **暮云紫罗**
  5. `rose` **樱绯玫瑰**
  6. `amber` **暖陶琥珀**（仅保留为可选色之一）

### 2.4 `.exe` 重新打包自动保护用户本地数据
- 更新 `packaging/pyinstaller/build_windows.ps1`：重新打包 `dist/CompanionCore/` 前自动暂存已有的 `companions/`、`global/`、`config.yaml`、`.env`，打包完成后无损还原，确保升级 `.exe` 绝不覆盖用户已有的伴侣记忆与 API 密钥。

---

## 3. 验收标准

1. `ModelSlotConfig` 支持 `max_tokens=8192`（及 `None` 自动模式）与 `disable_thinking`，单元测试覆盖请求体序列化、空响应兜底与 `use_same_for_all` 同步；
2. WebSocket 端到端测试验证模型原文须经过 G1/G4，已校验分片与最终气泡使用既有事件协议；
3. 前端默认渲染为纯净白 + 极简墨黑，可在设置中自由切换「纯净白 / 深邃黑 / 跟随系统」与 6 种强调色，且新增 `max_tokens` 与「关闭深度思考」配置项；
4. 重新编译 `web/` 并打包 `dist/CompanionCore/CompanionCore.exe`（无损保留用户本地数据），`ruff`、新增测试及 `.exe --smoke-test` 全绿。
