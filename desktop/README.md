> Status: Canonical | Scope: Windows Electron 桌面端前端同步、动态端口、测试与打包操作手册 | Code Truth: `desktop/package.json`

# RetainPDF Lite Windows 桌面端（`desktop/`）

本目录为 **RetainPDF Lite（纯翻译精简版）** 的 Electron 桌面端运行壳与打包工程。

## 平台与发布边界

- **唯一发布目标**：Windows 10/11 x64（NSIS 安装包 `RetainPDF-Lite-Windows-<version>-Setup.exe`）。
- **独立身份与零覆盖**：应用 ID 为 `com.dongyurocket.retainpdf.lite`，数据目录隔离在 `%APPDATA%\retain-pdf-lite-desktop`，与老版含知识库/问答的 `RetainPDF Classic v5.2.0`（`%APPDATA%\retain-pdf-desktop`）完全独立、支持同机并存。
- 本仓库不提供 macOS / Linux 桌面客户端打包；Linux 服务端 Web 交付见 [docker/delivery/README.md](../docker/delivery/README.md)。
- 当前桌面端版本号以 [desktop/package.json](./package.json) 为准。

## 常用操作（How-to）

所有命令在仓库根目录或 `desktop/` 目录下执行（Windows PowerShell）：

### 1. 修改网页前端后同步桌面端 bundle

修改 `frontend/src/**` 后，先同步再做 bundle 验收，防止 Electron 继续加载旧页面：

```powershell
npm --prefix desktop run sync-frontend
npm --prefix desktop run verify-frontend-sync
```

> 说明：`desktop/app/frontend/` 为同步生成的构建副本，不直接编辑，也不纳入源码文档治理。

### 2. 运行桌面端主进程测试

桌面端测试尚未接入 CI，改动 `desktop/src/**` 后本地必跑：

```powershell
cd desktop
npm test
```

### 3. 准备应用目录与 Windows 打包

前置条件：备齐本机 Rust 构建产物、嵌入式 Python runtime 与 Typst 二进制（路径约定见 [backend/README.md](../backend/README.md)）。

```powershell
npm --prefix desktop run prepare-app
npm --prefix desktop run dist:win32-installer
```

## 动态端口、凭证加密与运行配置

- **动态端口**：桌面端启动主 API 与 multipart 两个本地服务端口时按候选顺序执行真实 bind 探测，规避 Windows Hyper-V/WSL2 HNS 动态端口保留冲突。实际绑定端口写入 `%APPDATA%\retain-pdf-lite-desktop\runtime-ports.json`（含 `edition: "lite"` 与 `mcp_compatible: true`，退出时删除）；MCP 桥与 PaperQuay 等外部进程应读取该文件并验证 `/health`，不要硬编码 `41000`。
- **凭证安全与空闲热重启**：`desktop-config.json` 中的 OCR / 翻译凭证（`RETAIN_PADDLE_API_TOKEN`、`RETAIN_MINERU_API_TOKEN`、`RETAIN_TRANSLATION_API_KEY`）使用 Electron `safeStorage` 加密存储（`safe:v1:` 前缀），并在启动及保存配置时以环境变量形式注入内置后端，供白名单 `credential_ref` 与脱敏重试解析；保存凭证变更时若自有后端空闲则自动热重启使其生效，忙碌或外部后端则返回 `backendRestartRequired: true` 提示用户重启。
- **按需可选资产**：`desktop/src/main/backend-env.js` 默认设置 `RETAIN_PDF_OPTIONAL_ASSETS=on_demand`，使前端可按需安装 `rpr_fit`（精准排版引擎）与 `scan_ocr`（扫描件公式编号识别）离线包，避免扩大基础安装包体积。
- **六项桌面运行设置**：保存在桌面配置顶层，修改后需通过 `restart_backend` 重启本实例持有的后端进程生效。

## 相关权威文档

- **动态端口候选顺序与环境变量完整参考** → [doc/core/api/local-dev.md](../doc/core/api/local-dev.md)
- **桌面运行设置项与前端设置中心联动契约** → [doc/core/frontend/README.md](../doc/core/frontend/README.md)
- **MCP 桥接读取 `runtime-ports.json` 约定** → [mcp/README.md](../mcp/README.md)
- **Windows-only 与动态端口决策理由** → [ADR-0006](../doc/adr/0006-windows-only-desktop-and-dynamic-port-binding.md)
- **凭证零明文落盘与白名单 `credential_ref` 契约** → [ADR-0008](../doc/adr/0008-credential-redaction-and-allowlisted-credential-ref.md)
