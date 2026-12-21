# 本地启动与配置

## 后端

从仓库根目录启动：

Windows 使用 PowerShell / VS Developer PowerShell（Git Bash 的 `link.exe` 可能覆盖 MSVC 链接器）：

```powershell
cd backend/rust_api
$env:RUST_API_BIND_HOST = "0.0.0.0"
$env:RUST_API_DATA_ROOT = [IO.Path]::GetFullPath("../../data")
$env:RUST_API_SCRIPTS_DIR = [IO.Path]::GetFullPath("../scripts")
cargo run
```

Linux 服务器可使用 shell 环境变量前缀启动同一服务；`RUST_API_DATA_ROOT` 与 `RUST_API_SCRIPTS_DIR` 建议用绝对路径。

默认监听：

- 完整 API：`http://127.0.0.1:41000`
- multipart 异步提交 API：`http://127.0.0.1:42000`

## 前端

```bash
npm --prefix frontend run build
cd frontend
python -m http.server 40001 --bind 0.0.0.0
```

前端 API base 规则：

- 优先读取 `window.__FRONT_RUNTIME_CONFIG__.apiBase`。
- 如果没有配置，回落到当前 host 的 `41000`。
- Docker 交付默认 `FRONT_API_BASE=` 为空，由 Nginx 同源 `/api/` 代理到后端。

## 鉴权

除 `GET /health` 外，其余 API 默认需要：

```http
X-API-Key: your-rust-api-key
```

`X-API-Key` 是访问 Rust API 的后端白名单 key，不是 DeepSeek / MinerU / Paddle 的模型或 OCR key。

本地 key 来源：

- `backend/rust_api/auth.local.json`
- 环境变量 `RUST_API_KEYS`

Docker 中 `docker/delivery/docker/auth.local.json` 的 `api_keys` 必须和 `docker/delivery/docker/web.env` 里的 `FRONT_X_API_KEY` 对上。

桌面端动态端口（v4.3.8 起）：

- 主 API、multipart、AI 服务三个端口都由桌面端在启动时按候选顺序做真实 bind 探测，取第一个可绑定端口，而不是钉死固定值。这是为了应对 Windows 上 Hyper-V/WSL2/Docker Desktop 的 HNS 开机成块保留动态端口（被保留的端口 bind 报 10048 但 netstat 查不到占用，connect 探测会误判为空闲）。
- 候选顺序：主 API `41000 → 上次成功端口 → 41200-41203`；multipart `42000 → 41001-41004`；AI `41100 → 41300-41302`。
- 显式固定：`RETAINPDF_DESKTOP_API_PORT` / `RETAINPDF_DESKTOP_SIMPLE_PORT` / `RETAINPDF_DESKTOP_AI_PORT`（设置后只试该端口，失败即报错）。
- 实际端口写入 `userData/runtime-ports.json`（Windows 为 `%APPDATA%\retain-pdf-desktop\runtime-ports.json`，Electron userData 取 package.json 的 name；MCP 同时兼容 `RetainPDF` 目录名），桌面端退出时删除；MCP 桥与任何外部消费者都应读该文件并自行 `/health` 验证，而不是硬编码端口。
- 前端 apiBase 由主进程在运行时注入（`desktop-config.js` → IPC → `setRuntimeConfig`），无需跟随端口变化。

其他常用环境变量：

- `RUST_API_ROOT`：Rust API 根目录。
- `RUST_API_PROJECT_ROOT`：项目根目录。
- `RUST_API_BIND_HOST`：监听地址，默认 `0.0.0.0`。
- `RUST_API_PORT`：完整 API 端口，默认 `41000`（桌面端动态解析后通过该变量注入实际值）。
- `RUST_API_SIMPLE_PORT`：multipart 异步提交端口，默认 `42000`（同上）。
- `RETAINPDF_DESKTOP_SIMPLE_PORT`：仅桌面端使用，显式固定 multipart 提交端口；不设置时按上方候选顺序解析。
- `RUST_API_DATA_ROOT`：运行时数据根目录。
- `RUST_API_DATA_DIR`：旧别名，仅在 `RUST_API_DATA_ROOT` 未设置时使用。
- `RUST_API_SCRIPTS_DIR`：Python 脚本目录。
- `PYTHON_BIN`：Python 可执行文件。
- `RUST_API_UPLOAD_MAX_BYTES`：普通上传大小限制，`0` 表示不限制。
- `RUST_API_UPLOAD_MAX_PAGES`：普通上传页数限制，`0` 表示不限制。
- `RUST_API_MAX_RUNNING_JOBS`：最大并发任务数。
- `RUST_API_MINERU_MAX_BYTES` / `RUST_API_MINERU_MAX_PAGES`：默认 209715200 字节 / 600 页。
- `RUST_API_PADDLE_MAX_BYTES` / `RUST_API_PADDLE_MAX_PAGES`：默认 104857600 字节 / 999 页；符合条件的 Paddle 本地上传可自动分片，豁免整文件字节限制。
- `RETAIN_PDF_RUNTIME_ASSETS=download`：显式允许按清单下载缺失核心资产（字体 / Typst）；未开启时不因能力查询、启动或渲染等待发起下载。
- `RETAIN_PDF_OPTIONAL_ASSETS=on_demand`：允许通过 `POST /api/v1/runtime-assets/download` 按需手动安装可选运行资产（`rpr_fit`、`scan_ocr`）；桌面端 `backend-env.js` 默认设为 `on_demand`。
- `RETAIN_PDF_SCAN_OCR_ARCHIVE_URL`：可选，覆盖 `scan_ocr` 离线归档下载地址（默认使用 `backend/config/runtime_assets.json` 中当前平台的校验清单）。
- `RETAIN_PADDLE_API_TOKEN` / `RETAIN_MINERU_API_TOKEN` / `RETAIN_TRANSLATION_API_KEY`：供白名单 `credential_ref`（`env:...`）及脱敏任务重试解析的运行时凭证环境变量；桌面端由 `desktop-config.js` 自动注入内置后端。
- `RETAIN_TRANSLATION_SSE_READER=legacy`：可选回滚开关，仅在排障时将翻译流式读取切回旧行切分器（默认使用 UTF-8 原始字节帧读取器）。

### 运行能力、资产与设置生效范围

客户端先查询 `GET /api/v1/capabilities` 取得 `desktop_credentials`（脱敏凭证就绪摘要）、`rpr_fit`、扫描 OCR 依赖与诊断原因、Provider 生效限额和运行资产状态。核心资产（字体 / Typst）由 `downloads_enabled` 控制，可选资产（`rpr_fit`、`scan_ocr`）由 `asset.downloadable` 控制并通过 `/runtime-assets/download` 按 `asset_ids` 触发后台安装。

「渲染与排版」中的 `toc_mode`、`symbol_replace`、`rpr_font_weight` 支持每任务覆写，缺省继承 `RETAIN_TOC_MODE`、`RETAIN_SYMBOL_REPLACE`、`RETAIN_RPR_PDF_FONT_WEIGHT`；`translation.options.repair_profile` 缺省继承 `RETAIN_TRANSLATION_REPAIR_PROFILE`。这些请求参数可在新任务或阶段重试生效。

「运行与存储」的六项桌面设置保存后需要重启本地服务：信任环境代理、翻译流式传输、允许本地/私网服务、最大并发任务、派生缓存天数、翻译与 Agent 缓存保留天数（TTL）。它们保存在桌面配置顶层，通过固定环境变量白名单注入；Web 不显示桌面控件，`restart_backend` 只重启本实例持有的服务，不能重启复用的外部后端。桌面凭证在 `desktop-config.json` 中经 Electron `safeStorage` 加密存盘，变更时若自有后端空闲则自动热重启使其生效（详见 [前端设置说明](../frontend/README.md) 与 [ADR-0008](../../adr/0008-credential-redaction-and-allowlisted-credential-ref.md)）。

首页和阅读器问答使用 Rust `/api/v1/ai/ask` 代理；独立 AI 模型与 Full URL 可按请求覆盖，`force_compress` 控制本轮记忆压缩。详见 [Reader AI API](./reader-ai-chat.md)。

## Docker 配置位置

Compose 实际读取的是：

- `docker/delivery/docker/app.env`
- `docker/delivery/docker/web.env`
- `docker/delivery/docker/auth.local.json`

不是仓库根目录下的 `docker/*.env`。
