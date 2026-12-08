# Companion Core

> 开源、本地优先（Local-First）、可自托管的 AI 情感陪伴与小说共创桌面应用及认知记忆内核。
>
> [English README](./README_EN.md) · [快速开始详解](./docs/quickstart.md) · [桌面端与打包指南](./docs/desktop_packaging.md) · [第三方客户端接入](./docs/client_integration.md) · [插件与 MCP 开发](./docs/plugins_and_middleware.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](./pyproject.toml)
[![Local-First](https://img.shields.io/badge/Storage-Markdown%20%2B%20SQLite-22c55e.svg)](#数据与隐私安全)

---

## 这是什么？能帮你做什么？

大多数 AI 聊天工具只把人设塞进一段系统提示词，聊久了就容易忘记昨天的约定、反复车轱辘话、满嘴“AI 说教味”，甚至把你写的小说剧情错当成现实生活。

**Companion Core** 是一个**完全运行在你自己电脑上的轻量级 AI 伴侣与创作内核**——零 Docker、零外部数据库、无需安装 Node.js 即可启动，提供干净克制的原生桌面界面与浏览器界面，把角色记忆、情绪连贯性和创作工作区牢牢掌握在自己手里。

### 核心功能一览

- **桌面端 & 浏览器双形态开箱即用**
  - 原生桌面窗口（`pywebview`），支持在 Windows 上打包为双击即开的便携 `.exe`；也支持直接启动本地 Web 页面访问。
  - 极简中性视觉界面（默认纯净白 + 极简墨黑，支持深邃黑 / 跟随系统及 6 套主题强调色自由切换）。
  - 首次启动自带图形化模型引导，填写 `Base URL`、`Model`、`API Key` 并点击「测试连接」即可开始聊天，也支持零配置离线试玩（Mock 模式）。

- **真正“记得住、可修正”的三层本地记忆**
  - **热 / 温 / 冷三层架构**：核心人设（`SOUL.md`）、对你的印象（`USER.md`）与精选记忆（`MEMORY.md`）常驻不被长对话挤掉；长程历史由本地 SQLite（FTS5 中文分词 + 关联边图谱 + 可选向量检索）按需召回。
  - **自动睡眠整理（Auto Dream）**：闲置后自动消解冲突、合并重复记忆、把“明天/下周”等相对时间转为真实日期，保持记忆库干净清爽。
  - **可视化档案与回忆管理**：无需手写配置文件，在侧边抽屉即可直观编辑伴侣头像、小档案、对你的印象便签与回忆卡片；回复想起旧事时会轻提示，记错了可以当场修正。

- **三种模式切换 + 现实与创作严格隔离**
  - 支持 **`💬 陪伴`**、**`🎭 RP（角色扮演）`**、**`✍️ 写作`** 三种模式一键切换。
  - 小说大纲与剧情草稿存放在独立的 `workspace/` 工作区，**绝不会污染**伴侣对你现实生活的记忆，防止“戏里戏外串台”。

- **更自然的对话体验 & 完整角色卡生态**
  - **去 AI 味交互**：支持日常多气泡分段发送、连发短消息自动防抖合并、近 20 轮反复读抑制、实时流式输出，以及可选的“关系阻力”开关。
  - **角色卡与世界书兼容**：内置两个高质量开箱模板——日常陪伴伴侣 **「林晚」** 与小说共创搭档 **「沈砚」**；同时原生支持导入社区 **CCv2 / CCv3 角色卡（`.png` / `.json` / `.charx`）** 与 **Lorebook 世界书**，并支持一键剥离个人隐私导出分享模板包。

- **自由接入任意大模型与第三方前端**
  - 兼容 **DeepSeek / GLM / Kimi / OpenAI 兼容接口** 与 **本地 Ollama**，可按需为对话、记忆整理、长文写作分别指定不同模型。
  - 针对思考/推理模型专门提供灵活的输出上限档位（默认 `8192`，最高 `32768` 或自动不限制）及「关闭深度思考」快速响应开关，避免长思考导致的等待过久或空白回复。
  - 内置标准 **OpenAI 兼容接口**（`/v1/models`、`/v1/chat/completions`），可直接接入 **SillyTavern、Open WebUI** 或任何 OpenAI SDK 客户端。

- **可扩展工具与安全底线**
  - 内置标准 **MCP Client**（支持工具真实性校验与高危操作卡片确认）、IM 通道适配器骨架（Telegram / Discord / OneBot 等）与外置记忆插件接口。
  - 内置防提示词注入边界与温和心理危机护栏；在设置中开启「开发者模式」还可解锁 **Context X-Ray 上下文透视**、**Time-Travel 时间快进** 与手动触发 `Auto Dream`。

---

## 如何在自己的电脑上运行

### 环境准备

只需要两个基础工具（无需 Docker、无需安装数据库，普通使用也不需要 Node.js）：

1. **Python 3.11 或更高版本**
2. **`uv`**（极速 Python 包管理器，[官方安装方式](https://docs.astral.sh/uv/getting-started/installation/)）：
   - Windows PowerShell：
     ```powershell
     powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
     ```
   - macOS / Linux：
     ```bash
     curl -LsSf https://astral.sh/uv/install.sh | sh
     ```

---

### 方式一：以桌面软件启动（最推荐，省去手动配置 Token）

适合大多数个人电脑用户，打开就是一个独立的桌面应用窗口，自动完成本地安全鉴权。

#### 1. 下载代码并安装依赖（含桌面窗口组件）

```bash
git clone https://github.com/ash/companion-core.git
cd companion-core
uv sync --locked --no-dev --extra desktop
```

> 如在国内网络下载较慢，可参考 [快速开始指南 - 使用 PyPI 镜像](./docs/quickstart.md#使用-pypi-镜像)。

#### 2. 一键启动桌面客户端

```bash
uv run --no-sync companion desktop
```

首次启动会自动初始化默认伴侣 **「林晚」**，并弹出简洁的模型配置引导窗口，按需三选一即可开始聊天：
1. **在线大模型（推荐）**：填写任意 OpenAI 兼容接口的 `Base URL`、`Model`、`API Key`（例如 DeepSeek、智谱 GLM、Kimi、中转站等），点击 **「测试连接」** 保存。
2. **本地 Ollama（完全离线隐私）**：填写本地地址（默认 `http://127.0.0.1:11434`）和模型名（如 `qwen2.5:7b`），无需 Key。
3. **先离线试玩（Mock）**：无需任何密钥，立即体验完整界面、档案卡片、多气泡对话与写作区。

#### （可选）打包为 Windows 独立 `.exe`

如果你想做成双击即开的便携版 Windows 软件（`dist/CompanionCore/CompanionCore.exe`）：

```powershell
powershell -ExecutionPolicy Bypass -File packaging/pyinstaller/build_windows.ps1 -SmokeTest
```

打包脚本会自动保护并保留你已有的 `companions/` 记忆数据与 `.env` 密钥配置。更多说明见 [桌面端与打包指南](./docs/desktop_packaging.md)。

---

### 方式二：在浏览器中运行（Web 服务模式）

适合想在浏览器标签页里使用、或在局域网/个人服务器上自托管的场景。

#### 1. 下载代码并安装基础依赖

```bash
git clone https://github.com/ash/companion-core.git
cd companion-core
uv sync --locked --no-dev
```

#### 2. 创建配置文件

```powershell
# Windows PowerShell
Copy-Item config.example.yaml config.yaml
Copy-Item .env.example .env
```

```bash
# macOS / Linux
cp config.example.yaml config.yaml
cp .env.example .env
```

打开 `.env`，设置一个你自己的本地访问令牌（必填）：

```env
COMPANION_SERVER_TOKEN=my-local-secret-token
# 如需接入在线模型，可在这里填写 API Key，也可以启动后在网页「设置」里填写
COMPANION_CHAT_API_KEY=
```

#### 3. 初始化伴侣并启动服务

```bash
# 从内置模板初始化「林晚」（也可换为 novel_partner 初始化小说搭档「沈砚」）
uv run --no-sync companion init linwan --from-template daily_companion

# 启动本地服务（默认仅监听本机 127.0.0.1:8000）
uv run --no-sync companion serve --config config.yaml
```

打开浏览器访问 **`http://127.0.0.1:8000/`**，输入刚才在 `.env` 设置的 `COMPANION_SERVER_TOKEN` 即可连接使用。

---

### 方式三：作为后台记忆内核接入 SillyTavern / Open WebUI

启动 `companion serve` 后，Companion Core 会同时暴露标准 OpenAI 兼容接口：

- **API Base URL**：`http://127.0.0.1:8000/v1`
- **API Key**：填写你在 `.env` 中设置的 `COMPANION_SERVER_TOKEN`
- **模型名**：从 `/v1/models` 选择你已初始化的伴侣 ID（如 `linwan`）

详细接入步骤见 [第三方客户端接入指南](./docs/client_integration.md)。

---

## 常用命令行工具

```bash
# 启动原生桌面客户端
uv run --no-sync companion desktop

# 启动本地 Web 服务与 OpenAI 兼容 API
uv run --no-sync companion serve --config config.yaml

# 从内置模板创建伴侣（daily_companion | novel_partner）
uv run --no-sync companion init linwan --from-template daily_companion
uv run --no-sync companion init shenyan --from-template novel_partner

# 导入 CCv2 / CCv3 角色卡（.png / .json / .charx）与可选独立世界书
uv run --no-sync companion import ./my_card.png --id luna --lorebook ./world.json

# 导出可分享的角色模板包（--strip-memory 自动清除所有个人记忆与隐私）
uv run --no-sync companion export linwan --strip-memory -o linwan_template.zip

# 手动触发一次 Auto Dream 记忆整理
uv run --no-sync companion dream linwan

# 索引损坏或手动修改 Markdown 后，从真相源一键全量重建 SQLite 索引
uv run --no-sync companion rebuild-index linwan
```

---

## 数据与隐私安全

- **100% 本地存储**：所有伴侣数据都保存在项目目录的 `companions/<伴侣名>/` 下，以人类可读的 Markdown 文件（`SOUL.md`、`USER.md`、`MEMORY.md`、`journal/`、`workspace/`）作为唯一真相源，配合单文件 `index.sqlite` 做高速检索。
- **密钥隔离**：API Key 与访问令牌只保存在本地 `.env` 文件中（已在 `.gitignore` 中忽略），绝不会写入 `config.yaml` 或泄露到对话提示词与日志中。
- **跨模型不丢记忆**：因为记忆全部沉淀在你本地的 Markdown 与 SQLite 里，随时更换 DeepSeek / Kimi / GLM / Ollama，你的伴侣依然记得你们聊过的一切。
- **删库可恢复**：即便误删 `index.sqlite`，执行 `companion rebuild-index <伴侣名>` 即可从 Markdown 和归档日志 100% 重建索引。

---

## 开发者与二次开发

如果你打算修改前端界面、编写扩展插件或运行完整测试与评测：

- **前端开发**：前端源码位于 `frontend/`（Vite + React + TypeScript + Tailwind CSS），进入 `frontend/` 执行 `npm install && npm run build` 会自动将产物编译至 `web/`。
- **运行测试**：`uv sync --locked` 后执行 `uv run pytest`。
- **内置评测套件**：支持 12 项记忆/安全诊断测试、多策略 A/B 对比与长程模拟压测，详见 [评测复现指南](./docs/eval_reproduction.md)。

### 更多文档

- [快速开始与国内镜像安装指南](./docs/quickstart.md)
- [桌面客户端运行与 Windows `.exe` 打包指南](./docs/desktop_packaging.md)
- [SillyTavern / Open WebUI / OpenAI SDK 接入指南](./docs/client_integration.md)
- [插件、8 阶段中间件与 MCP 开发指南](./docs/plugins_and_middleware.md)
- [完整配置项参考（config.example.yaml）](./config.example.yaml)
- [总体架构设计与实测报告（docs/）](./docs/01_master_architecture_design_V1.1.md)

---

## License

本项目基于 [MIT License](./LICENSE) 开源。
