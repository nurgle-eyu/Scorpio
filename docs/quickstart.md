# 3 分钟快速开始指南（Quick Start）

开箱验收目标是从克隆到 Web 调试台收到首条回复少于 **3 分钟**，其中包含项目依赖下载和安装。首次安装耗时取决于 Python 包源的网络吞吐。

---

## 环境要求

- **Python 3.11+**
- **`uv`**（[安装指南](https://docs.astral.sh/uv/getting-started/installation/)）

---

## 第一步：安装运行依赖

```bash
git clone https://github.com/<your-org>/companion-core.git
cd companion-core
uv sync --locked --no-dev
```

开发和测试可用 `uv sync --locked` 安装开发依赖。需要本地向量检索时，可用 `uv sync --locked --no-dev --extra vec` 安装扩展。默认使用 `FTS5(Jieba) + memory_edges`。

### 使用 PyPI 镜像

如果 `files.pythonhosted.org` 下载慢或无法访问，可用可达的 PyPI 镜像获取锁定的运行依赖。以下命令以清华镜像为例，可将地址替换成组织内的 PyPI 镜像。

```bash
uv venv --allow-existing
uv export --quiet --locked --no-dev --no-emit-project --output-file .venv/requirements.lock.txt
uv pip sync --require-hashes --default-index https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple/ .venv/requirements.lock.txt
uv pip install --no-deps --default-index https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple/ -e .
```

镜像安装使用 `uv.lock` 导出的固定版本和分发文件哈希。要加入可选向量依赖，在导出命令中加 `--extra vec`。安装完成后，使用下方的 `uv run --no-sync` 直接运行。

---

## 第二步：配置 `.env` 与 `config.yaml`（约 1 分钟）

### Windows PowerShell

```powershell
Copy-Item config.example.yaml config.yaml
Copy-Item .env.example .env
```

### Linux / macOS

```bash
cp config.example.yaml config.yaml
cp .env.example .env
```

打开 `.env`，填入本地服务鉴权令牌（严禁明文写进 `config.yaml`）：

```env
COMPANION_SERVER_TOKEN=my-local-secret-token
```

### 选择模型运行方式（三选一）

1. **零费用离线试跑（默认开箱）**：保持 `config.yaml` 中 `provider: "mock"` 不动，可直接体验完整多气泡、防抖、三层记忆、X-Ray 透视与 Auto Dream。
2. **接入云端 OpenAI 兼容模型（如 DeepSeek / Kimi / GLM / OpenAI）**：
   - 在 `.env` 填写 `COMPANION_CHAT_API_KEY`（以及可选 `COMPANION_MEMORY_API_KEY`、`COMPANION_WRITING_API_KEY`）；
   - 将 `config.yaml` 对应槽位的 `provider` 改为 `"openai_compatible"` 并核对 `base_url` 与 `model`。
3. **接入本地 Ollama（100% 本地隐私）**：
   - 将 `config.yaml` 中 `chat` / `memory` 的 `provider` 改为 `"ollama"`、`base_url: "http://127.0.0.1:11434"`、`model: "qwen2.5:7b"`（无需填写 API Key）。

---

## 第三步：初始化伴侣并启动调试台（约 30 秒）

使用内置开源模板一键创建伴侣：

```bash
# 日常陪伴模板（林晚）
uv run --no-sync companion init linwan --from-template daily_companion

# 小说与剧情共创模板（沈砚，含 Lorebook 与隔离工作区 demo_story）
uv run --no-sync companion init shenyan --from-template novel_partner
```

也可以直接从社区 CCv2 / CCv3 角色卡初始化：

```bash
uv run --no-sync companion init luna --from-card ./path/to/luna_v3.png
```

启动本地服务（默认仅监听 `127.0.0.1:8000`，Fail-Closed 鉴权）：

```bash
uv run --no-sync companion serve --config config.yaml
```

打开浏览器访问 **`http://127.0.0.1:8000/`**：
1. 在顶部输入框填入 `.env` 中的 `COMPANION_SERVER_TOKEN`，点击 **「连接」**；
2. 在左侧体验 **多气泡聊天**、**模式切换（陪伴 / RP / 写作）** 与连发短句防抖；
3. 点击任意一轮回复下方的 **「🔍 X-Ray」** 查看 Prompt Cache 四段、冷层召回、TTFT/Token 与后台记忆（支持一键驳回与 Append-Only 编辑）；
4. 切换右侧标签可视化编辑 `SOUL.md` / `USER.md` / `MEMORY.md` / `workspace`，或点击顶栏 **Time-Travel（`+3h` / `+1d` / `+3d` / `凌晨 2 点`）** 与 **🌙 Auto Dream**。

---

## 常见问题排查

- **提示 `401 Unauthorized`**：请确认浏览器右上角输入的令牌与 `.env` 中 `COMPANION_SERVER_TOKEN` 一致；若未设置环境变量，服务会自动生成一次性随机临时令牌（请先在 `.env` 中设置固定令牌）。
- **提示 `403 Untrusted browser Origin`**：默认仅信任本机 `http://127.0.0.1:<port>` 与 `http://localhost:<port>`。若通过自定义局域网域名访问，请在 `config.yaml` 的 `server.allowed_origins` 中显式加入该 Origin。
- **删库恢复测试**：删除 `companions/linwan/index.sqlite` 后运行 `uv run companion rebuild-index linwan`，即可从 Markdown 与 Append-Only 归档 100% 恢复索引。
