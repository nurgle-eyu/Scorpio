# Companion Core

> 开源、纯本地运行的 AI 情感陪伴与小说共创桌面软件。
> 不需要懂代码、不需要搭服务器，下载打开就能拥有一个**真正记得住事、不串台、可随时换大模型**的本地伴侣。
>
> [立即下载最新版（Releases）](https://github.com/nurgle-eyu/Scorpio/releases/latest) · [English README](./README_EN.md) · [详细文档导航](#更多文档)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Windows Desktop](https://img.shields.io/badge/Windows-安装包%20%2F%20便携版-0078D6.svg)](https://github.com/nurgle-eyu/Scorpio/releases/latest)
[![Local-First](https://img.shields.io/badge/数据存储-100%25%20本地隐私-22c55e.svg)](#数据与隐私安全)

---

## 两步开始使用（无需安装 Python / 命令行）

Windows 用户直接从 [Releases 页面](https://github.com/nurgle-eyu/Scorpio/releases/latest) 下载成品，**任选下面一种方式，最多两步就能打开软件**：

### 方式一：安装包版（最省事，推荐）
1. 下载 **`CompanionCore-Setup-Windows-x64.exe`**，双击一路点「下一步」完成安装（无需管理员权限，自动在桌面创建快捷方式）；
2. 安装结束自动启动软件（以后直接双击桌面 **Companion Core** 图标即可）。

### 方式二：免安装便携版（解压即用）
1. 下载 **`CompanionCore-Portable-Windows-x64.zip`** 并解压到任意文件夹；
2. 打开文件夹，双击 **`CompanionCore.exe`** 直接启动。

> **打开软件后怎么连大模型？**
> 首次启动会自动准备好默认伴侣 **「林晚」** 并弹出极简配置窗口，三选一即可开始聊天：
> - **在线大模型（推荐）**：填入任意 OpenAI 兼容接口的地址、模型名与 API Key（如 DeepSeek、智谱 GLM、Kimi 等），点「测试连接」并保存；
> - **本地 Ollama**：填入本机地址与模型名，全程断网离线运行；
> - **先离线试玩**：不填任何密钥，直接体验全部界面、人设卡片和写作区。

---

## 这个项目能做什么？

- **真正“记得住、还能纠正”的长期记忆**
  - 伴侣的人设、对你的印象和重要回忆会自动沉淀在本地，不会聊久了就失忆；
  - 闲置时自动整理回忆（合并重复、把“明天/下周”自动转成具体日期），回复想起旧事时会轻轻提示，**记错了可以当场点一下修正**。

- **日常陪伴 / 剧场 RP / 写作工坊，三态合一且互不串台**
  - 顶部一键切换 **`💬 陪伴`**、**`🎭 RP`**、**`✍️ 写作`** 三种模式；
  - **RP 剧场模式**：支持双视图正则与安全纯 HTML/CSS 状态栏、快捷选项、工作区 MVU 变量状态机，以及递归 / Sticky / Cooldown / AST 条件 / 精确 `depth` 插楼高阶世界书；
  - **写作工坊模式**：自动切换左右分栏（左构思对话 / 右正文与 `canon_sheet.md` 直改），支持选段单步/深度改稿中英文词级 Diff、人工确认同步设定集与章节一致性检查；
  - 小说与 RP 草稿、变量和大纲全部隔离在独立工作区，**绝不会污染**伴侣对你现实生活的记忆。

- **模块化预设 + 对话树回溯 + 极简外观**
  - 内置三套官方模式预设并支持一键导入社区 **SillyTavern 预设 JSON**；支持多开场白切换、消息楼层 Swipe 重生成与分支回溯（自动联动回滚状态快照）；
  - 默认纯净白 + 极简墨黑，支持深邃黑及 6 种强调色自由切换；支持自然多气泡节奏、连发短句合并、流式输出与反复读抑制；
  - 专门优化了思考/推理模型的输出额度（默认 `8192`，最高不限制）并自带「关闭深度思考」快速响应开关，聊天不卡顿。

- **开箱模板 + 兼容主流角色卡**
  - 内置日常陪伴模板 **「林晚」**、小说搭档模板 **「沈砚」** 与剧场展示模板 **「雾港剧场」**；
  - 支持直接导入社区 **CCv2 / CCv3 角色卡（`.png` / `.json` / `.charx`）** 与 **Lorebook 世界书**；
  - 侧边抽屉可视化编辑头像、小档案、印象便签和回忆卡片，不用碰代码文件；也支持一键清除个人隐私导出分享包。

- **不绑定单一模型，扩展性强**
  - 兼容 DeepSeek、GLM、Kimi、OpenAI 兼容中转站及本地 Ollama，随时换模型不丢记忆；
  - 支持标准 MCP 外部工具调用（带安全确认卡片），也兼容作为后台记忆内核接入 **SillyTavern / Open WebUI**。

---

## 数据与隐私安全

- **100% 存在你自己的电脑里**：所有伴侣档案与记忆以普通 Markdown 文件 + 单文件 SQLite 保存在软件目录（`companions/`）下，没有云端账号、不上传聊天记录。
- **密钥只留本地**：填写的 API Key 仅写入本地 `.env` 文件，绝不上传或暴露。
- **升级覆盖不丢记忆**：以后下载新版安装包或便携版覆盖程序文件，已有的伴侣和回忆都会完整保留。

---

## 开发者与进阶使用

> 普通用户看到这里就够用了。如果你是开发者、macOS/Linux 用户，或者想从源码运行、接入 SillyTavern、自行打包发布，请展开或查看下方说明。

<details>
<summary><strong>1. 从源码运行桌面端 / 浏览器 Web 模式（Windows / macOS / Linux）</strong></summary>

前置要求：Python **3.11+** 与 [`uv`](https://docs.astral.sh/uv/getting-started/installation/)。

```bash
# 克隆仓库
git clone https://github.com/nurgle-eyu/Scorpio.git
cd Scorpio

# 方式 A：源码直接启动原生桌面窗口（自动完成本地鉴权，免填 Token）
uv sync --locked --no-dev --extra desktop
uv run --no-sync companion desktop

# 方式 B：浏览器 Web 服务模式（默认监听 http://127.0.0.1:8000/）
uv sync --locked --no-dev
cp config.example.yaml config.yaml   # Windows 用 Copy-Item
cp .env.example .env                 # 在 .env 中设置 COMPANION_SERVER_TOKEN
uv run --no-sync companion init linwan --from-template daily_companion
uv run --no-sync companion serve --config config.yaml
```

国内网络镜像安装见 [快速开始详解](./docs/quickstart.md#使用-pypi-镜像)。

</details>

<details>
<summary><strong>2. 接入 SillyTavern / Open WebUI（OpenAI 兼容接口）</strong></summary>

运行 `companion serve` 后会自动提供标准 OpenAI 兼容接口：
- **API Base URL**：`http://127.0.0.1:8000/v1`
- **API Key**：你在 `.env` 中设置的 `COMPANION_SERVER_TOKEN`
- **Model**：选择已初始化的伴侣 ID（例如 `linwan`）

完整图文说明见 [第三方客户端接入指南](./docs/client_integration.md)。

</details>

<details>
<summary><strong>3. 常用 CLI 命令与前端二次开发</strong></summary>

```bash
# 初始化伴侣 / 导入 CCv2 & CCv3 角色卡 / 脱敏导出分享包
uv run --no-sync companion init shenyan --from-template novel_partner
uv run --no-sync companion import ./card.png --id luna --lorebook ./world.json
uv run --no-sync companion export linwan --strip-memory -o linwan_template.zip

# 手动触发 Auto Dream 整理记忆 / 从 Markdown 全量重建 SQLite 索引
uv run --no-sync companion dream linwan
uv run --no-sync companion rebuild-index linwan

# 运行自动化测试
uv sync --locked
uv run pytest
```

- 前端源码位于 `frontend/`（Vite + React + TypeScript + Tailwind CSS），进入 `frontend/` 执行 `npm install && npm run build` 即可重新编译输出至 `web/`。
- 在软件「设置 → 高级与实验室」中开启**开发者模式**可解锁 Context X-Ray 透视、Time-Travel 时间快进与手动触发 Auto Dream。

</details>

<details>
<summary><strong>4. 打包 Windows 便携版 ZIP 与安装包（本地 / GitHub Actions 自动发布）</strong></summary>

- **GitHub 云端一键发布**：仓库已配置 `.github/workflows/release-windows.yml`。推送版本标签（如 `git tag v0.3.0 && git push origin v0.3.0`）或在 GitHub 的 **Actions → Release Windows Desktop** 点击 **Run workflow**，即可自动构建并通过自检，将 `CompanionCore-Portable-Windows-x64.zip` 与 `CompanionCore-Setup-Windows-x64.exe` 发布到 Releases 页面。
- **本机打包命令**：
  ```powershell
  # 打包便携版 + 干净发布 ZIP（若本机已安装 Inno Setup 6，可再加 -BuildInstaller 生成安装包）
  powershell -ExecutionPolicy Bypass -File packaging/pyinstaller/build_windows.ps1 -SmokeTest -ZipRelease
  ```

详见 [桌面端运行与打包指南](./docs/desktop_packaging.md)。

</details>

### 更多文档

- [快速开始与国内镜像安装指南](./docs/quickstart.md)
- [桌面端运行与 Windows 安装包/便携版打包指南](./docs/desktop_packaging.md)
- [SillyTavern / Open WebUI / OpenAI SDK 接入指南](./docs/client_integration.md)
- [插件、8 阶段中间件与 MCP 开发指南](./docs/plugins_and_middleware.md)
- [评测套件与盲评复现说明](./docs/eval_reproduction.md)
- [完整配置项参考（config.example.yaml）](./config.example.yaml)

---

## License

本项目基于 [MIT License](./LICENSE) 开源。
