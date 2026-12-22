> Status: Archived (Implemented — Batch 1–5 ALL complete & independently verified; released in v5.2.0) | Scope: 外部 Agent 调用 RetainPDF 的全能力 MCP 升级与 Skills 体系建设方案 | Code Truth: `mcp/retainpdf_mcp/`, `mcp/retainpdf_mcp.py`, `mcp/node/`, `skills/retainpdf-*`, `backend/rust_api/src/services/capabilities.rs`, `desktop/main.js`, `desktop/src/main/mcp-integration.js`, `frontend/src/pages/home/features/settings/McpIntegrationPanel.tsx`

# RetainPDF 面向外部 Agent 的全权 MCP 与 Skills 开放方案

> **实施与验收摘要（Batch 1–5 已全部完成并通过独立核验，随 `v5.2.0` 发布）**：
> - **Batch 1（后端/桌面端 P0+P1 补口）**：已打通 `RETAIN_AI_LLM_API_KEY` 桌面凭证发布与 `RETAIN_TRANSLATION_API_KEY` 回退、`GET /api/v1/capabilities` 非敏感 `defaults`/`ai_service` 元信息及 `runtime-ports.json` `app_version`/`data_root`/`mcp_compatible` 字段（严格遵守 ADR-0008，零密钥泄露）。验收：`cargo test` **492 passed**、`check_architecture.py` 通过、`desktop npm test` **50 passed**（含 Batch 5 新增 5 项）、`backend/ai_service` pytest **42 passed**。
> - **Batch 2 & 3（Python MCP Server v2 全能力包化 + 实机 E2E）**：已拆分为 `mcp/retainpdf_mcp/` 模块包并保留 `mcp/retainpdf_mcp.py` 兼容入口；实现零配置端口发现、`credential_ref` 自动优先、三级权限 Profile（`full` **49** 核心工具 / `full --allow-raw-api` **50** / `standard` **47** / `readonly` **34**）、`ToolAnnotations`、`confirm=true` 防误删闸门、**4** 个 MCP Resources 与 **3** 个 MCP Prompts。验收：`pytest mcp/test_retainpdf_mcp.py -v` **19 passed**；隔离 Rust API 真实 stdio JSON-RPC E2E（**36 次工具调用**、2 次 Resource 读取、1 次 Prompt 获取）零失败、零密钥泄露。
> - **Batch 4（外部 Agent Skills 套件与校验脚本）**：已落地 `skills/retainpdf-{translate,quality-and-rerender,library-and-qa,ops-and-glossary}/`、`skills/README.md` 与 `mcp/install_skills.py`。验收：`python mcp/install_skills.py --verify` **PASSED**（4 个 Skills、50/50 实时 MCP 工具名精确对齐，frontmatter 与内部链接全绿）。
> - **Batch 5（Phase 2：零依赖单文件 Node `server.cjs` 打包 + 桌面设置中心「MCP 与 Skills」面板）**：已落地纯 Node 20+ 零外部依赖 `mcp/node/` 并通过 `esbuild` 打包为 **197.1 KB** 单文件 `server.cjs`，接入 `desktop/scripts/prepare-app.mjs` 与 `extraResources`（同步打包 `retainpdf-mcp/` 与 `skills/`）；落地设置中心「MCP 与 Skills」面板（`McpIntegrationPanel.tsx`、`mcp-config-builder.ts`、`desktop/src/main/mcp-integration.js`）。验收：`node --test mcp/node/test/node-mcp.test.mjs` **8 passed**（50/50 契约对齐）；`ELECTRON_RUN_AS_NODE=1` 真实 stdio E2E（4 会话 **43 次工具调用**、2 次 Resource、1 次 Prompt）零失败；`frontend` `typecheck`、`test` **884 passed**、`visual:check` **27/27（0.000% 差异，含 `settings-mcp`）** 与 `desktop verify-frontend-sync`（`APP_VERSION = "5.2.0"`）全绿，随 **`v5.2.0`** 正式发布。

---

## 一、现状盘点与核心结论

### 1.1 直接回答：当前项目有没有 MCP 和 Skills？

| 能力 | 现状结论 | 源码事实 |
| :--- | :--- | :--- |
| **MCP Server** | **有，但仅为早期最小桥接版** | [mcp/retainpdf_mcp.py](../../mcp/retainpdf_mcp.py)（711 行单文件，Python `FastMCP` + `httpx`），仅暴露 **18 个工具**，需要手工维护明文密钥配置文件 `secrets/retainpdf-mcp.json`，且未随桌面安装包分发。 |
| **面向外部 Agent 的 Skills** | **没有** | 仓库中 `.claude/skills/*` 为 6 个前端动画/UI 设计开发辅助技能；[doc/core/ai-runtime/SKILLS.md](../core/ai-runtime/SKILLS.md) 为内部 `retainpdf-ai` 阅读器问答草案，**均不是**供外部 Agent（Antigravity / Claude Code / Codex / Proma / Cursor）调用 RetainPDF 翻译的 Skills。 |

### 1.2 现有 MCP 与 Rust API 全量能力的差距体检

按路由真源 [router.rs](../../backend/rust_api/src/app/router.rs) 统计，主服务 `build_app` 共暴露 **95 个 HTTP 方法×路径端点**（含 `build_simple_app` 的 `/api/v1/translate/bundle` 共 **96 个**）。现有 `mcp/retainpdf_mcp.py` 仅覆盖基础子集，存在 **6 大核心缺口**：

1. **后端接口覆盖严重不足（仅 ~22% 路由可达）**：
   - 缺失能力探测与运行时资产管理（`/capabilities`、`/runtime-assets`、`download`）
   - 缺失 Provider Token 校验与 DeepSeek 余额查询
   - 缺失阶段恢复与原地重渲染（`stage-actions`、`retry-stage`、`resume-plan`、`resume`、`rerun`）
   - 缺失翻译失败诊断、逐块译文检查与单块重放（`diagnostics`、`translation/diagnostics`、`translation/items`、`replay`）
   - 缺失 OCR-only 独立任务全套接口（10 个端点）
   - 缺失双语对照 PDF（`pdf/side-by-side`）、页级预览 JPEG（`preview/pages/:page`）、结构化 Markdown 文档（`markdown/document`）、阅读器原文/译文 bbox 映射（`reader/regions`、`reader/metadata`）
   - 缺失术语表全部写能力与 CSV/XLSX 解析导入导出（仅剩只读 list/get）
   - 缺失文档库写操作与直译（`PATCH`/`DELETE /documents/:id`、`/documents/:id/translate`、`/source.pdf`）、书籍删除/批删、合集 CRUD、跨书全文 FTS5 检索（`/search`）、收藏 CRUD、图片资产、AI 多轮会话 CRUD
2. **翻译与渲染高级参数被大量截断，且存在过时默认值**：
   - 现有 `retainpdf_translate_pdf` / `retainpdf_create_job`（`mcp/retainpdf_mcp.py:420-513`）无法传入：`render.engine`（无法切换 `rpr_fit`）、`translation.options`（`engine=agent`、`tables`、`toc`、`toc_context`、`read_first`、`review`、`repair_profile`、`allow_partial_export`、`bypass_cache`）、`translation.glossary_entries`（内联术语）、`rule_profile_name`、`custom_rules_text`、`skip_title_translation`、`context_mode`/`glossary_mode`/`memory_mode`、`temperature`/`top_p`/`reasoning_effort`/`max_retries`、`start_page`/`end_page`、全套 `render` 排版参数（`typst_font_family`、`body_font_size_factor`、`body_leading_factor`、`source_cleanup_strategy`、`toc_mode`、`symbol_replace`、`rpr_font_weight`、`pdf_compress_dpi`）及 `ocr` 扩展选项（如 `no_cache`、VL-1.8 开关、自定义 URL）。
   - 现有 `workers` 默认硬编码 `50`（主线已统一为 `0` 自动并发：官方 DeepSeek 64 / 第三方 16 / 本地 4），仍默认透传已退场的 `compile_workers=8`。
3. **接入体验繁琐，未复用桌面端既有零明文凭证机制**：
   - `mcp/retainpdf_mcp.py:145-169` 强制要求 `--config` 或 `RETAINPDF_MCP_CONFIG` 并把 `paddle_token`/`mineru_token`/`deepseek_api_key` 明文再存一份到 JSON。
   - 实际上，桌面端早已通过 [ADR-0008](../adr/0008-credential-redaction-and-allowlisted-credential-ref.md) 将用户加密存储的密钥注入内置 Rust 后端环境变量（`RETAIN_PADDLE_API_TOKEN`、`RETAIN_MINERU_API_TOKEN`、`RETAIN_TRANSLATION_API_KEY`），并通过 `GET /api/v1/capabilities` 返回 `desktop_credentials` 就绪状态与白名单 `env:` 引用；桌面端默认本地 `X-API-Key` 固定为 `retain-pdf-desktop`（[desktop/main.js:61](../../desktop/main.js#L61)）。MCP 完全可以实现**零配置、免明文密钥直连桌面端**。
4. **跨层隐性缺口：`retainpdf-ai` 未继承桌面翻译凭证**：
   - [desktop/src/main/desktop-config.js:29](../../desktop/src/main/desktop-config.js) 中独立 AI 密钥未绑定 `envName`，且 [backend/ai_service/retainpdf_ai/config.py:55](../../backend/ai_service/retainpdf_ai/config.py) 仅读取 `RETAIN_AI_LLM_API_KEY`，导致外部 MCP 若不传明文 `llm_api_key` 调用 `/api/v1/ai/ask` 会触发 400 缺 Key。
5. **打包分发断层**：
   - [desktop/package.json](../../desktop/package.json) 与 [desktop/scripts/prepare-app.mjs](../../desktop/scripts/prepare-app.mjs) 未打包 `mcp/`，且桌面嵌入式 Python（[desktop/requirements-desktop-windows.txt](../../desktop/requirements-desktop-windows.txt)）仅含 6 个基础包，不含 `mcp`/`httpx`。安装版用户无法开箱拉起 MCP。
6. **缺少权限分层、破坏性操作护栏与上下文防爆保护**：
   - 开放全量写/删能力后，需要通过 MCP `ToolAnnotations`、权限 Profile、确认闸门（`confirm=true`）与大响应分页/落盘保护，避免外部 Agent 误删书库或撑爆上下文窗口。

---

## 二、总体目标架构

```mermaid
flowchart TB
  subgraph ExternalAgents["外部 Agent 生态 (Antigravity / Claude Code / Codex / Proma / Cursor)"]
    Skills["Agent Skills 套件 (4 个分场景剧本)\nretainpdf-translate | quality-and-rerender\nlibrary-and-qa | ops-and-glossary"]
    Client["MCP Client (stdio)"]
  end

  subgraph RetainPDF_MCP["RetainPDF MCP Server v2 (分层全权开放)"]
    Config["零配置发现层\nruntime-ports.json + /health 自动重探\ncapabilities 凭证自检 -> credential_ref"]
    Guard["权限与安全护栏\nProfile: full / standard / readonly\nToolAnnotations + confirm 闸门 + 脱敏"]
    Tools["49 + 1 个分域全能力 MCP Tools\n(覆盖 ~95% Rust HTTP 路由 + 100% 旧工具兼容)"]
    ResPrompts["MCP Resources (只读快照 URI)\n& MCP Prompts (工作流模板)"]
  end

  subgraph RetainPDF_Local["本地 RetainPDF 服务 (桌面端 / 自建 Docker)"]
    Desktop["Electron 桌面端 (可选增强)\n动态端口 / safeStorage 密钥注入\n设置页「MCP 与 Skills」一键复制"]
    RustAPI["Rust API (:41000 动态端口)\n95 个 /api/v1/* 端点 + 幂等中间件"]
    AISvc["retainpdf-ai (:41100 动态端口)\nAgentic 检索 + 多轮记忆压缩"]
    Pipe["Python 流水线\nOCR -> Normalize -> Translate -> Render"]
  end

  Skills --> Client
  Client <-->|"JSON-RPC over stdio\n(含 Progress 进度推送)"| RetainPDF_MCP
  Config --> Guard --> Tools
  Tools -->|"X-API-Key + Idempotency-Key\n白名单 credential_ref (零明文)"| RustAPI
  ResPrompts --> RustAPI
  Desktop -. "写 runtime-ports.json\n注入 RETAIN_* 环境变量" .-> RustAPI
  RustAPI --> Pipe
  RustAPI <--> AISvc
```

### 核心设计原则

1. **零配置优先，显式覆盖兜底**：默认不强制要求 `--config` 文件。启动时自动探测 `%APPDATA%\retain-pdf-desktop\runtime-ports.json` 并 `/health` 验活；`X-API-Key` 默认依次读 `--config` → `RETAINPDF_API_KEY` → 桌面默认值 `retain-pdf-desktop`；OCR/翻译凭证优先探测 `capabilities.desktop_credentials` 自动填入白名单 `credential_ref`（`env:RETAIN_*`），仅在用户显式配置或覆盖时发送自定义 Key/Endpoint。
2. **全能力开放，但不做 1:1 路由爆炸**：将 95 个 HTTP 端点领域化聚合为 **49 个语义清晰的核心工具**（域 A–H：6+12+4+4+6+5+8+4，外加 1 个显式开关的原始 API 逃生舱，共 50 上限；`standard` 暴露 47 个，`readonly` 暴露 34 个），避免近百个碎片工具污染外部 Agent 上下文，同时通过 `ocr_options` / `translation_options` / `render_options` 结构化透传完整保留后端全部高级参数。
3. **100% 向后兼容现有 18 个工具名**：保留全部旧 `retainpdf_*` 工具名与基本返回值，不破坏已配置该 MCP 的外部工作区（如 Proma）。
4. **长任务异步优先 + 防超时**：大文档翻译动辄 10–30 分钟，容易触发外部 Agent 单次工具调用超时。默认 `wait_for_completion=false`，提供分段短轮询 + 规范化进度视图（严格消费 `display_stage` 与 `lane="main"`），并在支持时通过 MCP `ctx.report_progress` 推送实时进度。
5. **大结果防撑爆上下文**：`markdown`、`normalized-document`、`reader/regions`、`translation/items` 强制支持分页、页码过滤、字符上限或直接写盘返回文件路径。

---

## 三、全量能力映射与 MCP 工具设计（49 + 1 个工具，上限 50）

### 3.1 权限分级策略（`--permission-profile` / `RETAINPDF_MCP_PROFILE`）

| Profile | 定位 | 开放范围 | 破坏性操作规则 |
| :--- | :--- | :--- | :--- |
| **`full`**（默认） | 本地个人主力 Agent，最大化权限 | 全部读写、任务创建/取消/重跑/单块重放、术语表/文档/合集/收藏/会话完整 CRUD、资产下载、删除接口 | 所有不可逆删除（删书/删文档/删术语表/删合集/删会话、`force=true`）强制要求显式 `confirm=true`，且支持返回预检摘要 |
| **`standard`** | 常规协作 Agent（允许产出，禁删资产） | 上传、翻译、OCR、阶段重试/重渲染、术语表新增/更新、收藏/合集写操作、检索、AI 问答 | 禁用所有 `DELETE` 类工具、禁用 `force=true` 删运行中任务、禁用原始 API 逃生舱 |
| **`readonly`** | 纯检索/审计/阅读型 Agent | 健康检查、能力探测、任务/诊断/译文/事件查询、文档/书籍/术语表/合集/收藏/会话只读、全文检索、产物下载与预览、AI 问答 | 禁止一切写入与任务创建 |

每个工具注册标准 MCP `ToolAnnotations`（`readOnlyHint`、`destructiveHint`、`idempotentHint`、`openWorldHint`），便于宿主 Agent 按风险分层提示或自动放行。

### 3.2 分域工具清单与后端路由映射

> 标记说明：`[已有/升级]` = 兼容保留现有 18 个工具名并补全参数；`[新增]` = 本次新增；`[R]`/`[W]`/`[D]` = 只读 / 可逆写 / 破坏性操作。

#### 域 A：系统状态、能力探测、凭据校验与运行资产（6 个）

| 工具名 | 状态 | 权限 | 对应 Rust HTTP 端点 | 关键能力说明 |
| :--- | :---: | :---: | :--- | :--- |
| `retainpdf_health` | 已有/升级 | R | `GET /health` | 返回健康状态、当前命中的动态 `api_base` 与 `ai_service` 探测摘要 |
| `retainpdf_get_capabilities` | 新增 | R | `GET /api/v1/capabilities` | 返回 `desktop_credentials` 就绪态与 `env:` 引用、`rpr_fit`/`scan_ocr` 可用性、Provider 限额与自动分片策略、运行资产概览 |
| `retainpdf_list_ocr_providers` | 已有 | R | `GET /api/v1/providers/ocr` | 列出所有可用 OCR Provider（含插件扩展定义） |
| `retainpdf_validate_provider` | 新增 | R | `POST /api/v1/providers/{paddle\|mineru\|deepseek}/validate-token`<br>`POST /api/v1/providers/deepseek/balance` | 合并 4 个 Provider 校验端点：`provider` + `action="validate"\|"balance"`，支持验证配置或桌面凭据并查询 DeepSeek 余额 |
| `retainpdf_list_runtime_assets` | 新增 | R | `GET /api/v1/runtime-assets` | 查询 `fonts`/`typst`/`rpr_fit`/`scan_ocr` 状态（`bundled`/`ready`/`missing`/`downloading`/`failed`） |
| `retainpdf_download_runtime_assets` | 新增 | W | `POST /api/v1/runtime-assets/download` | 按需触发服务端固定清单下载（如 `asset_ids=["rpr_fit", "scan_ocr"]`） |

#### 域 B：上传、任务编排与阶段控制（12 个）

| 工具名 | 状态 | 权限 | 对应 Rust HTTP 端点 | 关键能力说明 |
| :--- | :---: | :---: | :--- | :--- |
| `retainpdf_upload_pdf` | 已有 | W | `POST /api/v1/uploads` | 上传本地 PDF，返回 `upload_id`、页数、字节数 |
| `retainpdf_translate_pdf` | 已有/大幅升级 | W | `POST /uploads` + `POST /jobs` (+可选等待与下载) | **主力一键翻译工具**：默认 `workers=0`（自动）、自动优先使用桌面 `credential_ref`；新增完整参数：`render_engine` (`typst`\|`rpr_fit`)、`translation_engine` (`classic`\|`agent`)、`glossary_entries`（内联术语）、`rule_profile_name`、`custom_rules_text`、`skip_title_translation`、`reasoning_effort`、`ocr_options`、`translation_options`、`render_options`、`idempotency_key`、`download_artifacts`（如 `["pdf","side_by_side_pdf","markdown"]`） |
| `retainpdf_create_job` | 已有/大幅升级 | W | `POST /api/v1/jobs` | 从 `upload_id` 或 `artifact_job_id` 创建 `book`/`translate`/`render` 任务，开放全部 `ocr`/`translation`/`render`/`runtime` 嵌套配置与 `idempotency_key` |
| `retainpdf_batch_translate_pdfs` | 新增 | W | 复用 `uploads` + `jobs`（支持幂等键） | 批量提交多个本地 PDF 或目录下匹配 glob 的 PDF，按序建任务并返回 `[{file_path, upload_id, job_id, error}]` 清单，避免 Agent 循环拼参 |
| `retainpdf_list_jobs` | 已有 | R | `GET /api/v1/jobs` | 按 `status`/`workflow`/`provider` 分页查任务 |
| `retainpdf_get_job` | 已有/升级 | R | `GET /api/v1/jobs/:job_id` | 新增 `compact: bool = True` 选项（默认过滤超长 `log_tail`/冗余字段，提供标准化进度摘要；`compact=False` 返回完整原始快照） |
| `retainpdf_wait_for_job` | 已有/升级 | R | `GET /api/v1/jobs/:job_id` + `events` | 支持分段等待（默认单次上限建议 `120–300s` 防宿主超时，可设更大值）、通过 MCP progress 推送 `display_stage`/`progress.percent`，返回 `timed_out` 时附当前最新进度供继续轮询 |
| `retainpdf_get_job_events` | 已有/升级 | R | `GET /api/v1/jobs/:job_id/events` | 新增可选 `lane` 过滤（如仅看 `main` 主进度线，过滤噪音事件） |
| `retainpdf_cancel_job` | 已有 | W | `POST /api/v1/jobs/:job_id/cancel` | 取消排队/运行中任务并传播至 OCR 子任务 |
| `retainpdf_get_stage_actions` | 新增 | R | `GET /api/v1/jobs/:job_id/stage-actions`<br>`GET /api/v1/jobs/:job_id/resume-plan` | 一次返回阶段重试可执行动作清单与断点恢复计划（含可复用产物判定） |
| `retainpdf_retry_stage` | 新增 | W | `POST /api/v1/jobs/:job_id/retry-stage` | **核心低成本调优工具**：支持原地重渲染（`stage="render", create_new_job=false` + `overrides.render`，自动备份 `.previous.pdf`）、跳过缓存重翻（`stage="translate", bypass_cache=true`）、彻底重跑（`stage="ocr", force_full_reprocess=true`, `mode="from_stage"\|"current_settings"`） |
| `retainpdf_resume_or_rerun_job` | 新增 | W | `POST /api/v1/jobs/:job_id/resume`<br>`POST /api/v1/jobs/:job_id/rerun` | 按断点恢复（`action="resume"`）或按原快照重跑（`action="rerun"`） |

#### 域 C：诊断、逐块译文检查与单块重放（4 个）

| 工具名 | 状态 | 权限 | 对应 Rust HTTP 端点 | 关键能力说明 |
| :--- | :---: | :---: | :--- | :--- |
| `retainpdf_get_job_diagnostics` | 新增 | R | `GET /api/v1/jobs/:job_id/diagnostics`<br>`GET /api/v1/jobs/:job_id/translation/diagnostics` | 合并任务失败结构化诊断、渲染兜底诊断与翻译质量/未译块诊断 |
| `retainpdf_list_translation_items` | 新增 | R | `GET /api/v1/jobs/:job_id/translation/items` | 分页筛选译文块（按页码、状态、未译/失败标记等），用于 Agent 质量抽检 |
| `retainpdf_get_translation_item` | 新增 | R | `GET /api/v1/jobs/:job_id/translation/items/:item_id` | 读取单个译文块的原文、译文、提示/修复记录与上下文细节 |
| `retainpdf_replay_translation_item` | 新增 | W | `POST /api/v1/jobs/:job_id/translation/items/:item_id/replay` | 针对单个坏块/漏译块精准重放翻译，无需重翻整本书 |

#### 域 D：OCR-only 流水线（4 个）

| 工具名 | 状态 | 权限 | 对应 Rust HTTP 端点 | 关键能力说明 |
| :--- | :---: | :---: | :--- | :--- |
| `retainpdf_create_ocr_job` | 新增 | W | `POST /api/v1/ocr/jobs` | 仅执行 OCR + 归一化产出 `document.v1.json`，适合外部 Agent 只需要高精度公式/版面抽取的场景 |
| `retainpdf_list_ocr_jobs` | 新增 | R | `GET /api/v1/ocr/jobs` | 列出 OCR-only 任务 |
| `retainpdf_get_ocr_job` | 新增 | R | `GET /api/v1/ocr/jobs/:job_id` (+`events`/`artifacts-manifest`) | 查询 OCR 任务详情、可选附带事件与产物清单 |
| `retainpdf_manage_ocr_job` | 新增 | R/W | `POST /ocr/jobs/:id/cancel`<br>`GET /ocr/jobs/:id/{artifacts/:key\|normalized-document\|normalization-report}` | 取消 OCR 任务，或下载 OCR 归一化文档/报告/指定产物到本地 |

#### 域 E：产物下载、双语对照、页级视觉预览与阅读器结构（6 个）

| 工具名 | 状态 | 权限 | 对应 Rust HTTP 端点 | 关键能力说明 |
| :--- | :---: | :---: | :--- | :--- |
| `retainpdf_get_artifacts_manifest` | 已有 | R | `GET /api/v1/jobs/:job_id/artifacts-manifest` (+`artifacts`) | 列出所有产物及其 `ready` 状态与大小 |
| `retainpdf_download_artifact` | 已有/升级 | R | `GET /jobs/:id/{pdf\|pdf/side-by-side\|markdown\|download\|normalized-document\|normalization-report\|cover\|thumbnail\|artifacts/:key}` | 扩展支持 **`side-by-side`（双语对照 PDF）**、`cover`、`thumbnail` 及任意 `artifact_key` 流式落盘，返回路径、字节数与 SHA-256 |
| `retainpdf_read_markdown` | 已有/升级 | R | `GET /api/v1/jobs/:job_id/markdown?raw=true`<br>`GET /api/v1/jobs/:job_id/markdown/document` | 新增 `offset_chars` 分段续读（解决大书只看前 5 万字的问题）与 `include_images_manifest=true`（走 `/markdown/document` 返回图片列表） |
| `retainpdf_download_markdown_image` | 新增 | R | `GET /api/v1/jobs/:job_id/markdown/images/*path` | 下载译文 Markdown 中引用的插图到本地，供多模态外部 Agent 直接看图分析 |
| `retainpdf_render_page_preview` | 新增 | R | `GET /api/v1/jobs/:job_id/preview/pages/:page` | 渲染指定页原文/译文 JPEG 预览图（支持 `kind=source\|translated`、`width`/`dpi`）落盘，**赋能多模态外部 Agent 对翻译排版做视觉验收** |
| `retainpdf_get_reader_regions` | 新增 | R | `GET /api/v1/jobs/:job_id/reader/regions`<br>`GET /api/v1/jobs/:job_id/reader/metadata` | 按页码范围（`page_start`–`page_end`）返回原文/译文逐块对照文本与 PDF pt 级 bbox 坐标及页尺寸 |

#### 域 F：术语表全生命周期管理（5 个）

| 工具名 | 状态 | 权限 | 对应 Rust HTTP 端点 | 关键能力说明 |
| :--- | :---: | :---: | :--- | :--- |
| `retainpdf_list_glossaries` | 已有 | R | `GET /api/v1/glossaries` | 列出已存术语表 |
| `retainpdf_get_glossary` | 已有 | R | `GET /api/v1/glossaries/:glossary_id` | 读取单个术语表及全部条目（支持 `level`: `preserve`/`canonical`/`preferred` 与 `match_mode`） |
| `retainpdf_upsert_glossary` | 新增 | W | `POST /api/v1/glossaries`<br>`PUT /api/v1/glossaries/:glossary_id`<br>`POST /api/v1/glossaries/import` | 创建、更新或批量导入术语表；支持直接传本地 `.csv`/`.xlsx` 路径，由 MCP 自动调用 `parse-csv` / `parse-xlsx` 解析后导入 |
| `retainpdf_export_glossary` | 新增 | R | `GET /api/v1/glossaries/:glossary_id/export.csv` | 导出术语表为 CSV 文本或直接写入指定本地路径 |
| `retainpdf_delete_glossary` | 新增 | D | `DELETE /api/v1/glossaries/:glossary_id` | 删除指定术语表（需 `confirm=true`） |

#### 域 G：文档库、书籍投影、合集与跨书检索（8 个）

| 工具名 | 状态 | 权限 | 对应 Rust HTTP 端点 | 关键能力说明 |
| :--- | :---: | :---: | :--- | :--- |
| `retainpdf_list_documents` | 已有/升级 | R | `GET /api/v1/documents` | 补齐 `collection_id` 与 `job_id` 直查参数（任意历史 run 反查所属文档） |
| `retainpdf_get_document` | 已有 | R | `GET /api/v1/documents/:document_id` | 读取文档详情与 `active_job_id` |
| `retainpdf_update_document` | 新增 | W | `PATCH /api/v1/documents/:document_id` | 修改书名、`reading_status` (`unread`/`reading`/`done`)、整体替换 `tags` |
| `retainpdf_translate_document` | 新增 | W | `POST /api/v1/documents/:document_id/translate` | 对库内已有文档直接发起新翻译任务（无需重复上传 PDF），共享全量翻译/渲染参数 |
| `retainpdf_download_document_media` | 新增 | R | `GET /api/v1/documents/:id/{source.pdf\|cover\|thumbnail}` | 下载文档原始 PDF（即使尚未翻译）、封面或缩略图 |
| `retainpdf_delete_document_or_books` | 新增 | D | `DELETE /documents/:id`<br>`DELETE /library/books/:job_id`<br>`POST /library/books/delete` | 统一删除入口（按 `document_id` 或单个/多个 `job_id`），默认先检收藏 409 保护，强制要求 `confirm=true`，明确提示 `force` 风险 |
| `retainpdf_list_library_books` | 已有/升级 | R | `GET /api/v1/library/books` (+`GET /library/books/:job_id`) | 补齐 `job_ids` 精确白名单查询与单本详情读取 |
| `retainpdf_manage_collections` | 新增 | R/W/D | `GET/POST /collections`<br>`PATCH/DELETE /collections/:id`<br>`POST/DELETE /collections/:id/documents` | 统一合集（文件夹）管理：`action` 支持 `list`/`create`/`update`/`delete`/`add_documents`/`remove_document`（`delete` 需 `confirm=true`） |

#### 域 H：全文检索、收藏摘录、图片资产与 AI 问答会话（4 个）

| 工具名 | 状态 | 权限 | 对应 Rust HTTP 端点 | 关键能力说明 |
| :--- | :---: | :---: | :--- | :--- |
| `retainpdf_search` | 新增 | R | `GET /api/v1/search` | 跨全库中英文 FTS5 检索（<3 字符自动回退模糊匹配），返回带 `(document_id, job_id, page_idx, block_id)` 锚点与双语高亮片段 |
| `retainpdf_manage_favorites` | 新增 | R/W/D | `GET/POST /favorites`<br>`PATCH/DELETE /favorites/:id`<br>`POST/GET /assets` | 收藏摘录 CRUD + 可选上传/下载截图资产（`asset_id`），支持精确锚定到 `page_idx` + `block_id` |
| `retainpdf_reader_chat` | 已有/升级 | R | `POST /api/v1/ai/ask` | 保留原工具名，补齐 `force_compress`（主动压缩历史记忆）、可选覆盖 `llm_model`/`llm_base_url`/`llm_url`、支持不传明文 Key 时复用服务端默认凭证，透传完整 `citations`、`tool_trace` 与 `conversation_id` |
| `retainpdf_manage_conversations` | 新增 | R/W/D | `GET/POST /ai/conversations`<br>`GET/PATCH/DELETE /ai/conversations/:id`<br>`POST /ai/conversations/:id/messages` | 管理 AI 问答多轮会话（列出、新建、读消息历史、重命名、删除、追加记录） |

#### 可选逃生舱（+1 个，默认关闭，仅 `full` + `RETAINPDF_MCP_ALLOW_RAW_API=1` 启用）

| 工具名 | 状态 | 权限 | 对应路由 | 说明 |
| :--- | :---: | :---: | :--- | :--- |
| `retainpdf_api_request` | 新增（可选） | W/D | 任意 `/api/v1/*`（严格白名单前缀） | 供高级 Agent 访问未来新增但尚未封装的实验性端点；自动拒绝路径穿越、拦截 `safe:v1:` 密文并脱敏回显 |

### 3.3 MCP Resources 与 MCP Prompts 设计

除工具外，利用 MCP 协议原生的 **Resources** 和 **Prompts** 进一步提升外部 Agent 易用性：

- **只读 Resources（客户端可直接订阅/引用）**：
  - `retainpdf://capabilities`：当前实例的能力、凭证就绪态、Provider 限额与运行资产快照
  - `retainpdf://glossaries`：已存术语表索引清单
  - `retainpdf://jobs/{job_id}/summary`：任务精简状态、阶段进度、失败诊断与产物就绪表
  - `retainpdf://documents/{document_id}/overview`：文档元信息、标签、活跃任务与收藏数
- **预设 Prompts（外部客户端 `/mcp` 快捷指令）**：
  - `translate-academic-pdf`：学术论文保留排版翻译模板（自动检查术语表、扫描件状态、`sci` 模式与译后抽检）
  - `diagnose-and-repair-job`：失败或质量瑕疵任务诊断、单块重放与低成本阶段重试模板
  - `rerender-layout-tuning`：结合页级预览图迭代微调字号/行距/遮盖策略的原地重渲染模板

---

## 四、面向外部 Agent 的 Skills 体系设计

在仓库根目录新增 **`skills/`**（与仅供本仓库前端开发使用的 `.claude/skills/` 物理隔离），遵循业界通用 Agent Skills 标准（每个 Skill 为独立目录 + YAML frontmatter `SKILL.md` + 可选 `references/` 速查表），可无缝安装到 **Antigravity、Claude Code、Codex、Proma、Cursor** 等外部 Agent。

### 4.1 四大场景化 Skills 规划

| Skill 名称 | 路径 | 核心触发场景 | 绑定主要工具子集 | 核心内置防呆与最佳实践 |
| :--- | :--- | :--- | :--- | :--- |
| **`retainpdf-translate`** | `skills/retainpdf-translate/SKILL.md` | 一键翻译论文/书籍/扫描件、批量翻译、带术语表翻译、切换 `rpr_fit` 或 `agent` 翻译 | `get_capabilities`, `list/upsert_glossary`, `translate_pdf`, `batch_translate_pdfs`, `translate_document`, `wait_for_job`, `download_artifact` | ① 先查 `capabilities` 确认凭据与 `rpr_fit`/`scan_ocr` 就绪；② 绝不填官方默认 `paddle_api_url`（避免废掉自动分片）；③ `workers=0` 走自动并发；④ 长文档异步提交 + 分段短轮询（防工具超时）；⑤ 产出物支持 PDF / 双语对照 PDF / Markdown 任选交付 |
| **`retainpdf-quality-and-rerender`** | `skills/retainpdf-quality-and-rerender/SKILL.md` | 译文存在漏译、术语漂移、公式渲染异常、遮盖漏字/过遮或字号溢出，要求修复或重排版 | `get_job_diagnostics`, `list/get/replay_translation_item`, `get_stage_actions`, `retry_stage`, `render_page_preview`, `download_artifact` | ① 先诊断再行动：区分 OCR 问题 / 翻译问题 / 渲染问题；② 单块问题优先 `replay_translation_item`；③ 改术语/模型重翻必带 `bypass_cache=true`；④ 版式调优必用 `retry_stage(stage="render", create_new_job=false)` 原地重渲染（零重译费用）；⑤ 调 `render_page_preview` 导出关键页给多模态视觉检查 |
| **`retainpdf-library-and-qa`** | `skills/retainpdf-library-and-qa/SKILL.md` | 跨已译文献检索内容、读取双语对照段落与 bbox 坐标、整理合集/标签/阅读状态、保存摘录收藏、多轮文献问答 | `search`, `list/get/update_document`, `manage_collections`, `read_markdown`, `get_reader_regions`, `manage_favorites`, `reader_chat`, `manage_conversations` | ① 任何文献结论锚定 `(document_id, job_id, page_idx, block_id)`；② 大书按页/分段读取 `read_markdown` 或 `get_reader_regions`，防上下文溢出；③ 多轮问答复用 `conversation_id`，长对话按需触发 `force_compress=true` |
| **`retainpdf-ops-and-glossary`** | `skills/retainpdf-ops-and-glossary/SKILL.md` | 构建/维护专业术语表（CSV/XLSX 导入导出）、仅做高精度 OCR 抽取 `document.v1.json`、检查余额/校验 Token、按需安装 `rpr_fit`/`scan_ocr`、清理历史任务 | `upsert/export/delete_glossary`, `create/get/manage_ocr_job`, `validate_provider`, `list/download_runtime_assets`, `delete_document_or_books` | ① 领域术语分级规范（`preserve` 缩略语/专名、`canonical` 核心固定术语、`preferred` 偏好译法）；② 删除前先核对 409 收藏依赖并要求用户二次确认；③ 严禁读取或传递 `desktop-config.json` 中的 `safe:v1:` 密文 |

### 4.2 跨生态协同场景（含 PaperQuay 联动范式）

在 `retainpdf-translate/references/integrations.md` 中沉淀典型外部编排范式，例如与本地文献管理器（如 **PaperQuay**）联动：
1. 外部 Agent 从 PaperQuay 拿到论文原始 PDF 路径（或检索文献库确定待译论文）；
2. 调用 `retainpdf_translate_pdf`（可复用该领域术语表）异步翻译并等待完成；
3. 调用 `retainpdf_download_artifact(artifact="pdf")` 或 `side-by-side` 落盘；
4. 自动把译文 PDF 路径传回 `paperquay` 的 `attach_translated_pdf` 完成译版挂载。

### 4.3 Skills 安装与跨客户端同步

提供轻量安装脚本（如 `mcp/install_skills.py` 或文档指引），支持按目标客户端自动软链/复制 `skills/retainpdf-*` 到：
- Antigravity / 通用规范：`~/.agents/skills/` 或用户 canonical skills 目录
- Claude Code：`~/.claude/skills/`
- Codex：`~/.codex/skills/`

---

## 五、后端与桌面端最小配套补口（主动查漏补缺）

为了让“外部 Agent 极简接入 + 零明文密钥”真正闭环，除改造 `mcp/` 和新增 `skills/` 外，建议同步做以下 **4 处小体量、高收益补口**（均严格遵守现有架构红线与 ADR-0008）：

| # | 位置 | 现状缺口 | 最小改动方案 | 优先级 |
| :-: | :--- | :--- | :--- | :-: |
| 1 | `desktop/src/main/desktop-config.js` + `backend/ai_service/retainpdf_ai/config.py` | 桌面端已注入 `RETAIN_TRANSLATION_API_KEY`，但未注入 AI 服务密钥，且 `retainpdf-ai` 不回退读取该变量，导致 MCP 调 `/api/v1/ai/ask` 必须自带明文 Key | 桌面端同步注入 `RETAIN_AI_LLM_API_KEY`（优先独立 AI Key，否则复用翻译 Key）与默认模型/Base URL，或 `retainpdf-ai` 支持回退读 `RETAIN_TRANSLATION_API_KEY` | **P0** |
| 2 | `backend/rust_api/src/services/capabilities.rs` | `GET /api/v1/capabilities` 返回了凭证有无，但未返回脱敏后的默认模型名/端点/默认 OCR Provider，外部 Agent 仍需靠猜或手填 | 增量补充非敏感元信息字段：`defaults: { ocr_provider, translation_model, translation_base_url, render_engine }` 与 `ai_service: { configured }`（严格不含任何密钥值） | **P1** |
| 3 | `desktop/src/main/runtime-ports.js` | `runtime-ports.json` 记录了 `api_port`/`simple_port`/`ai_port`/`api_base`，未记录 `app_version` / `data_root` / `auth_mode` | 向 `runtime-ports.json` 增量增加非敏感元信息（`app_version`、`data_root`、`mcp_compatible: true`），严禁写入第三方密钥 | **P1** |
| 4 | 桌面端设置页「外部 Agent / MCP 集成」卡片（可选） | 用户配置外部 Agent 仍需手写 `mcp.json` | 在前端设置中心新增轻量「MCP 集成」区块：显示当前运行状态、一键复制适配 Claude Code / Codex / Antigravity / Proma 的 MCP JSON 片段与 Skills 目录路径 | **P2** |

---

## 六、分发与运行形态技术选型（待拍板决策）

针对**如何让用户（含仅安装 Windows 桌面端 `.exe` 的用户）最省心地运行 RetainPDF MCP**，对比三种方案：

| 方案 | 运行依赖 | 桌面安装包体积增量（方案估值） | 维护成本 | 适用人群 |
| :--- | :--- | :--- | :--- | :--- |
| **方案 A：纯 Python MCP 包（升级现有 `mcp/`）** | 外部需本机 Python 3.10+ 或 `uvx`（`mcp` + `httpx`） | `+0 MB`（桌面端不打包 MCP 依赖） | **最低**（直接基于现有 `mcp/retainpdf_mcp.py` 演进） | 源码开发用户、已装 `uv`/`python` 的科研与开发者 |
| **方案 B：Electron 内置 Node 单文件 MCP（对标 PaperQuay）** | **零外部依赖**（通过 `ELECTRON_RUN_AS_NODE=1` 拉起安装目录内 `RetainPDF.exe resources/retainpdf-mcp/server.cjs`） | 约 `+0.8 ~ 1.5 MB`（esbuild 打包 `@modelcontextprotocol/sdk`） | 中（需用 TS/JS 重写并维护 Node 版 MCP） | 所有 Windows 安装包用户，真正开箱即用 |
| **方案 C：两阶段双轨（推荐）** | 阶段一走方案 A 快速落地全能力 + Skills；阶段二按需补方案 B 打包进 NSIS 安装包 | 阶段一 `+0 MB`；阶段二约 `+1 MB` | 渐进可控，先验工具契约再固化安装包入口 | 先立刻解决“外部 Agent 全权调用”需求，再无缝兼容最终安装包用户 |

### 已确认的 4 项关键决策（Batch 1–5 全阶段实施口径）

以下 4 项均按推荐项拍板，且方案 C 阶段一与阶段二（Batch 1–5）已全部落地并通过独立验证，随 `v5.2.0` 发布：

1. **MCP 运行形态选型** — **已选并全部完成：方案 C 两阶段双轨**：阶段一以 Python `mcp/retainpdf_mcp/` 模块化落地完整 **49 + 1** 工具 + Skills + 零配置直连并完成全量测试与实机 E2E 验收；阶段二（Batch 5）已补齐零依赖单文件 Node `mcp/node/dist/server.cjs`（197.1 KB）并随 NSIS `extraResources`（`retainpdf-mcp/` 与 `skills/`）打包，支持 `ELECTRON_RUN_AS_NODE=1` 开箱即用。
2. **默认权限 Profile 与原始 API 逃生舱** — **已选**：默认开启 **`full` 全权限模式**（49 核心工具；对所有 `DELETE` 类不可逆操作强制要求 `confirm=true`，默认 `confirm=false` 返回预检摘要）；通用原始接口 `retainpdf_api_request` 默认关闭，仅在 `full` 且显式启用 `--allow-raw-api` / `RETAINPDF_MCP_ALLOW_RAW_API=1` 时开放（共 50 工具）；`standard` 暴露 47 工具，`readonly` 暴露 34 工具。
3. **桌面端未运行时的行为** — **已选**：探测失败时返回结构化错误（`[desktop_unreachable]`）与清晰启动指引（不静默弹窗抢焦点）；同时提供可选参数 `--auto-launch-desktop` / `RETAINPDF_MCP_AUTO_LAUNCH_DESKTOP=1` 供无人值守场景启用。
4. **配套后端与设置中心补口** — **已选并全部完成**：包含 **P0（AI 服务复用桌面凭证）**、**P1（`capabilities` 补充脱敏默认配置元信息 + `runtime-ports.json` 非敏感元信息）** 与 **P2（前端设置中心「MCP 与 Skills」一键复制与安装面板）**。

---

## 七、分批实施路线与验收标准

确认方案后，按依赖关系拆为 **5 个独立小批次**串行推进（每批完成行为级实测验收后再进下一批）：

| 批次 | 目标与交付物 | 改动范围 | 行为级验收标准 |
| :--- | :--- | :--- | :--- |
| **Batch 1：后端凭证与元信息最小补口** | 打通 AI 服务复用桌面凭证、`capabilities` 补充脱敏 `defaults` 与 `runtime-ports.json` 元信息 | `desktop/src/main/{desktop-config,runtime-ports}.js`、`backend/ai_service/retainpdf_ai/config.py`、`backend/rust_api/src/services/capabilities.rs` | Rust `cargo test`、`desktop npm test`、`retainpdf-ai` pytest 全绿；实测不传明文 Key 调 `/api/v1/ai/ask` 返回 200，且 `capabilities` 响应不含任何密钥子串 |
| **Batch 2：MCP 底座重构（零配置 + 权限护栏 + 兼容层）** | `mcp/retainpdf_mcp/` 包化拆分；支持零配置连接桌面端、`capabilities` 自动解析 `credential_ref`、三级权限 Profile、`ToolAnnotations`、结构化错误（含 `error.code`）与幂等键 | `mcp/retainpdf_mcp/**`、`mcp/retainpdf_mcp.py`（薄入口） | 保留的 18 个旧工具名与回归用例 100% 通过；无 `--config` 模式下实测自动发现动态端口并走 `credential_ref` 建任务；`readonly`/`standard`/`full` 权限隔离单测全绿 |
| **Batch 3：全量 49+1 工具、Resources 与 Prompts 实现** | 补齐域 A–H 全部工具、MCP Resources 与 Prompts，覆盖阶段重试/原地重渲染、逐块诊断重放、OCR-only、术语表写操作、文档/合集/收藏/全文检索、页级预览图与双语对照 PDF | `mcp/retainpdf_mcp/tools/*.py`、`resources.py`、`prompts.py`、`mcp/test_retainpdf_mcp.py` | MCP stdio 握手工具清单计数精确对齐设计表（`full`=49、`full+raw`=50、`standard`=47、`readonly`=34）；mock + 实机（对运行中本地桌面端）全链路验证：上传→建任务→查进度→诊断→原地重渲染→下载 PDF/双语 PDF/页预览图→全文检索→术语表 CRUD→AI 问答 |
| **Batch 4：外部 Agent Skills 套件与一键同步指引** | 新增 `skills/retainpdf-{translate,quality-and-rerender,library-and-qa,ops-and-glossary}/SKILL.md` 及参数速查表、与 PaperQuay 联动范式、客户端配置示例与安装脚本 | `skills/retainpdf-*/**`、`mcp/README.md`、`AGENTS.md`（最小路由同步） | 逐一核对 4 个 Skill 中引用的全部工具名与参数名和 MCP 实际 schema 100% 一致（脚本自动化校验）；在外部 Agent 环境实测完整触发翻译与重渲染闭环 |
| **Batch 5（可选）：桌面端内置打包与设置页集成** | 视选型结果决定：提供 `ELECTRON_RUN_AS_NODE=1` 单文件 MCP 随 NSIS 打包，并在设置中心增加「MCP 与 Skills」一键复制面板 | `desktop/`、`frontend/` | `desktop npm run verify-frontend-sync`、`desktop npm test` 与打包后安装目录 stdio 握手实测通过 |

---

## 八、架构与安全红线核对清单

- **严格遵守 ADR-0008**：MCP 绝不读取或透传 `desktop-config.json` 中的 `safe:v1:` 密文；日志、错误信息与工具返回值对所有 `api_key`/`token` 字段执行脱敏。
- **不破坏现有数据边界**：MCP 所有读写严格走 Rust HTTP API（`/api/v1/*`），**不直接读写 `jobs.db` 或 `data/jobs/*` 内部文件**，确保与桌面端 UI 共享唯一真源、无 SQLite 锁竞争。
- **大文件与上下文安全**：二进制下载统一流式写盘并校验路径；文本/JSON 查询类工具强制分页或截断上限，防止百页 PDF 撑爆外部 Agent 上下文。
- **文档与架构门禁**：实施阶段同步跑 `python backend/rust_api/scripts/check_architecture.py`、MCP pytest 套件与桌面端单测，保障全仓门禁绿灯。
