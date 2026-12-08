# Companion Core 桌面客户端运行与 Windows `.exe` 打包指南

Companion Core 现已支持**温润极简（Claude Desktop 风格）**前端与原生 Windows 桌面窗口（`pywebview` + Windows 内置 Edge WebView2），双击 `CompanionCore.exe` 即可直接开始陪伴与创作，无需打开命令行或手动粘贴 Token。

## 1. 开发环境直接启动桌面窗口

先安装桌面可选依赖：

```powershell
uv pip install pywebview pyinstaller
```

直接启动桌面客户端：

```powershell
uv run --no-sync companion desktop
```

说明：
- 自动绑定本机回环随机空闲端口（`127.0.0.1:<port>`）并生成本次进程独占的一次性随机密钥，通过受限 `pywebview` JS 桥接注入桌面窗口，不向外部浏览器暴露；
- 首次在空目录启动时会自动初始化默认伴侣「林晚」并弹出极简模型配置引导（只需填 `Base URL` / `Model` / `API Key`，或选本地 Ollama / 离线试玩 Mock）；
- 关闭窗口时自动优雅停止后台服务，无残留进程。

## 2. 修改并重新构建前端

前端源码位于 `frontend/`（Vite + React + TypeScript + Tailwind CSS），编译后的静态资源输出至 `web/`：

```powershell
cd frontend
npm install
npm run build
```

普通用户运行 `companion serve` 或 `CompanionCore.exe` 时**完全不需要安装 Node.js**。

## 3. 打包独立 Windows `.exe`、便携版 ZIP 与安装包

默认打包为**便携目录版**（`dist/CompanionCore/CompanionCore.exe`，双击秒开无解压延迟），并支持同时生成不含个人数据的干净发布包：

```powershell
# 打包 + 自检 + 生成干净便携版 ZIP（dist/release/CompanionCore-Portable-Windows-x64.zip）
powershell -ExecutionPolicy Bypass -File packaging/pyinstaller/build_windows.ps1 -SmokeTest -ZipRelease

# 若本机已安装 Inno Setup 6，可同时生成 Windows 安装包（dist/release/CompanionCore-Setup-Windows-x64.exe）
powershell -ExecutionPolicy Bypass -File packaging/pyinstaller/build_windows.ps1 -SmokeTest -ZipRelease -BuildInstaller
```

如不想在本地安装 Inno Setup，直接推送版本标签（如 `git tag v0.1.0 && git push origin v0.1.0`）或在 GitHub 仓库的 **Actions → Release Windows Desktop → Run workflow** 一键触发云端构建，会自动把便携版 ZIP 和 Windows 安装包一起发布到 **GitHub Releases**。

如需打包为单文件 `.exe`（`dist/CompanionCore.exe`）：

```powershell
powershell -ExecutionPolicy Bypass -File packaging/pyinstaller/build_windows.ps1 -OneFile -SmokeTest
```

## 4. 数据持久化与升级说明

- 便携模式下，所有用户数据保存在 `CompanionCore.exe` 同级目录：
  - `companions/`（伴侣人设 `SOUL.md`、印象 `USER.md`、回忆 `MEMORY.md`、头像 `assets/`、本地 SQLite 索引）
  - `config.yaml`（模型地址与功能开关，绝不存明文 API Key）
  - `.env`（仅本地保存 API Key）
- 也可通过环境变量 `COMPANION_USER_HOME` 或命令行 `--data-dir` 指定数据保存位置；升级新版 `.exe` 时覆盖程序文件即可，不会丢失任何伴侣记忆。
