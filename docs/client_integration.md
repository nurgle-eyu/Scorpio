# 客户端与生态接入指南（SillyTavern / Open WebUI / OpenAI SDK）

`Companion Core` 对外提供标准 **OpenAI 兼容服务端**（`/v1/models`、`/v1/chat/completions`）以及原生 **WebSocket 双向协议**，可无缝作为“长期记忆与认知内核”接入社区主流前端。

---

## 1. 端点与鉴权约定

默认服务监听回环地址：`http://127.0.0.1:8000`。

- **鉴权方式**：`Authorization: Bearer <COMPANION_SERVER_TOKEN>`（或 `X-API-Key: <token>`），对应 OpenAI SDK 的 `api_key` 字段。
- **模型命名规则**：`GET /v1/models` 会把当前令牌有权访问的本地伴侣暴露为 `companion:<companion_id>`（例如 `companion:linwan`）。
- **可选扩展请求头**：
  - `X-Session-Id`：会话隔离 ID（若省略则回退至请求体 `user` 字段或 `openai_default`）。
  - `X-Mode`：交互模式，可选 `chat`（默认）/ `rp` / `writing`。
  - `X-Workspace-Id`：写作或 RP 模式下绑定的隔离工作区 ID（如 `demo_story`），严禁污染现实 `USER.md` / `MEMORY.md`。
- **多气泡自动合并**：`config.yaml` 中 `server.openai_merge_bubbles: true`（默认开启）会自动把日常陪伴模式切分出的多条短气泡平滑合并为标准 SSE 文本流，确保第三方客户端显示自然。

---

## 2. 官方 OpenAI Python SDK 接入示例

```python
import os
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8000/v1",
    api_key=os.environ["COMPANION_SERVER_TOKEN"],
)

# 1. 查看本地伴侣列表
models = client.models.list()
print([m.id for m in models.data])  # e.g. ['companion:linwan', 'companion:shenyan']

# 2. 流式对话（日常陪伴模式）
stream = client.chat.completions.create(
    model="companion:linwan",
    messages=[{"role": "user", "content": "刚忙完回家，今天累坏了"}],
    stream=True,
    extra_headers={
        "X-Session-Id": "desktop_main",
        "X-Mode": "chat",
    },
)
for chunk in stream:
    delta = chunk.choices[0].delta.content
    if delta:
        print(delta, end="", flush=True)
print()
```

---

## 3. SillyTavern 接入步骤

1. 启动本地 Companion Core 服务：
   ```bash
   uv run companion serve --config config.yaml
   ```
2. 打开 SillyTavern → **API Connections** → 选择 **Chat Completion** → **Custom (OpenAI-compatible)**：
   - **Custom Endpoint (Base URL)**：`http://127.0.0.1:8000/v1`
   - **API Key**：填入 `.env` 中的 `COMPANION_SERVER_TOKEN`
3. 点击 **Connect** 后，在模型下拉框中选择 **`companion:<id>`**（如 `companion:linwan`）。
4. 若 SillyTavern 运行在独立端口（例如 `http://127.0.0.1:8001`）且从浏览器直连，请在 `config.yaml` 中将该地址加入 `server.allowed_origins`：
   ```yaml
   server:
     allowed_origins:
       - "http://127.0.0.1:8000"
       - "http://localhost:8000"
       - "http://127.0.0.1:8001"
   ```

> **提示**：Companion Core 内部已经负责装载 `SOUL.md`、`USER.md`、`MEMORY.md` 与 `lorebook.json`，接入 SillyTavern 时只需传入用户输入即可，无需在前端重复堆叠超长背景提示词。

---

## 4. Open WebUI 接入步骤

1. 在 Open WebUI 管理后台进入 **Settings → Connections → OpenAI API**。
2. 新增一条 OpenAI 兼容连接：
   - **URL**：`http://127.0.0.1:8000/v1`（若 Open WebUI 运行在容器内，按宿主网桥地址替换并在 `config.yaml` 显式配置绑定与 Origin 白名单）
   - **API Key**：填入 `COMPANION_SERVER_TOKEN`
3. 保存后刷新模型列表，即可在对话顶部直接选择 `companion:linwan` 或 `companion:shenyan` 开始流式聊天。

---

## 5. 原生 WebSocket 协议（桌面外壳 / Live2D / 自定义前端）

连接地址：`WS ws://127.0.0.1:8000/api/v1/ws/{companion_id}/{session_id}`

- **推荐浏览器鉴权方式**：通过 WebSocket 子协议 `Sec-WebSocket-Protocol: companion.bearer.<token>` 传递令牌，避免令牌出现在 URL 查询参数日志中。
- **客户端上行事件**：
  - `{"type": "user_message", "msg_id": "m1", "content": "...", "mode": "chat", "workspace_id": null}`
  - `{"type": "interrupt", "turn_id": "turn_xxx"}`
  - `{"type": "tool_confirm", "call_id": "call_xxx", "approved": true}`
- **服务端下行事件**：`turn_started` → `tool_event`（如有） → `bubble_delta` / `bubble_done` → `turn_completed`（附带 `trace_summary`）。
