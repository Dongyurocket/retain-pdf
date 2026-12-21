> Status: Canonical | Scope: 前端 v5 设置中心、能力探针、原地重渲染、收藏与桌面配置契约 | Code Truth: `frontend/src/`

# 前端文档

这里存放前端联调、主题与图标设计、迁移方案、状态检查和优化记录。

## 产品与配置入口（v5 现行契约）

生产前端位于 `frontend/`，index / reader / detail 三页均为 React SPA（esbuild + Tailwind 4）。

设置中心由 `SettingsHubDialog.tsx` 管理，当前顺序与职责为：

| Tab ID | 面板 | 内容 |
| --- | --- | --- |
| `api` | API 设置 | 内含「API 设置」和「请求控制」子页：OCR（含 `PaddleOCR-VL-1.8` 跨页默认关闭、`layout_split_formula` 默认开启与 `scan_ocr` 安装入口；工程微调项收拢于高级折叠区）/ 翻译模型与端点、独立 AI 模型，以及并发、思考强度、超时、重试与折叠的采样参数（`temperature` / `top_p`）。 |
| `translation` | 翻译与 Agent | 翻译模式（`sci` / `fast`）、上下文 / 术语 / 记忆策略（2 档）、标题策略、专业规则、全设置中心唯一一份「自定义翻译规则」、三类 Agent 与修复档位（实验性 / 显著增耗项显式标注），高级区提供 `batch_size`（默认 `1`）；选择多轮 `agent` 时置灰被忽略项并提示原因。 |
| `rendering` | 渲染与排版 | `typst` / `rpr_fit`（界面文案称「精准排版引擎」，含按需安装入口）、主界面 3 档渲染模式（`自动` / `双语对照` / `仅译文覆盖`）、去字策略、字体与字号统一、目录和符号表替换、字号 / 行距 / DPI，高级区提供 `typst` / `typst_visual` 变体、文本框内缩与 `rpr` 字重；选择 `rpr_fit` 时置灰不支持项并提示思源宋体与选页回退约束。 |
| `runtime` | 运行与存储 | 核心资产（字体 / Typst）与可选资产（`rpr_fit`、`scan_ocr`）状态、按需安装与重试；桌面 bridge 存在时提供本地服务运行设置。 |
| `glossary` | 术语表 | 命名术语表、固定译法、保留词和 CSV / TXT 导入（DOM Tab ID 保持 `glossary`）。 |
| `appearance` | 外观 | 主题与配色。 |
| `update` | 更新 | 当前版本与 GitHub Releases 更新检查。 |

保留 `data-settings-tab` / `data-settings-panel`、既有 DOM ID 及 `forceMount + hidden` 契约；面板隐藏时应停止其轮询。`PaddleOCR-VL-1.8` 默认关闭 `restructure_pages`、`merge_tables`、`relevel_titles`（VL-1.6 / 1.5 默认开启），并保留用户已保存的显式选择。5 项死配置/负收益项（`classify_batch_size`、`translationMode="precise"`、`toc_context="rules"`、MinerU `extra_formats`、`compile_workers`）及 3 项等价去字别名已从前端 UI 退场（旧本地存储安全忽略，后端 API 保持兼容）。桌面端 `browserConfig.translationOptions`（camelCase 任务项）与 `developerConfig.translationOptions`（snake_case 引擎项）独立持久化，互不覆写。

### 能力探针与上传限制

`GET /api/v1/capabilities` 提供 `supports_desktop_credential_ref`、`desktop_credentials`（脱敏凭证就绪摘要）、`render_engines.rpr_fit`、`ocr.scan_ocr_installed`、`ocr.scan_ocr_reason`、`ocr.providers` 和 `runtime_assets`。前端合并正在进行的探针请求，每次进入相关面板重新检查；`rpr_fit` 不可用时禁用并展示原因，上传、书架翻译和阶段重试在提交前复查实际使用的引擎。

上传提示和拦截读取当前 Provider 的生效字节 / 页数限额。探针失败时按 Provider 兜底：MinerU 200 MiB / 600 页，Paddle 100 MiB / 999 页且支持本地大文件自动分片。分片的整文件字节豁免受请求条件约束，页数和最终接收结果由后端校验。`scan_ocr_installed` 结合 Python ABI 检查 `rapidocr` / `onnxruntime` 是否可用，异常原因通过 `scan_ocr_reason` 返回（如 `python_abi_mismatch`）。

### 带参数重试、彻底重跑与任务工具

状态卡及书架嵌入详情（`StageRetryTools.tsx`）按 `stage-actions` 展示阶段重试与彻底重跑操作；独立 detail 页提供按原参数执行的阶段重试：

- **彻底重跑双模式**（`FullRetry`）：提供「按当前设置重跑」（`mode="current_settings"`，传入当前 OCR/翻译/排版全量配置）与「按原快照重跑」（`mode="from_stage"`），均携带 `stage="ocr"` 与 `force_full_reprocess=true`（绕过 OCR 与翻译缓存），提交前核对页码范围、OCR、翻译与排版摘要，并保留原任务的 `original_page_ranges` 不扩大到整本。
- **使用最新设置重翻**：以当前翻译配置覆盖原任务翻译参数，并在 `overrides.translation.options` 中携带 `bypass_cache: true` 跳过旧翻译缓存，创建新任务。
- **调整排版并原地重渲染**：读取原任务参数，仅将修改字段发送至 `retry-stage.overrides.render`，以 `create_new_job=false` 复用原 job 与译文并备份上一版 PDF。各入口复用引擎能力检查。

首页 / 详情 / 阅读器提供可用产物导出入口，下载就绪状态来自服务端；渲染诊断展示遮盖兜底页 / 块，翻译调试按稳定诊断接口读取。

### 收藏与 AI 问答

阅读器选区浮条可创建服务端收藏 / 摘录，优先匹配 block 锚点，失败时保存页码和原文快照；source-only 文档无 job 时也可收藏。首页收藏与阅读器收藏均支持编辑 / 清空备注、删除和定位，修改后更新界面并通知刷新；原有本地批注继续独立保存。后端通过 favorites 的 POST / GET / PATCH / DELETE 接口持久化收藏。

首页和阅读器统一使用 `/api/v1/ai/ask`，支持独立模型、Full URL 与「压缩历史记忆」。`fetchReaderAiChat` 已废弃但保留兼容导出；新阅读器初始化设置 `includeMetadata: false`，跳过未消费的 metadata 请求，data-port 默认兼容行为仍保留。

### 运行资产与桌面设置

资产面板读 `/runtime-assets`，核心资产（字体 / Typst）由 `downloads_enabled=true` 控制下载，可选资产（`rpr_fit`、`scan_ocr`）由各资产的 `downloadable=true`（服务端 `RETAIN_PDF_OPTIONAL_ASSETS=on_demand`，桌面端默认开启）控制，通过 `OptionalAssetInstallControl.tsx` 在「运行与存储」、OCR 卡片与渲染卡片统一呈现安装进度、重试与就绪刷新。下载由服务端固定清单与 SHA-256 校验控制，不接收任意 URL / 路径。

桌面端 `desktop-config.json` 中的 OCR / 翻译 / AI 问答凭证使用 Electron `safeStorage` 加密存盘（`safe:v1:` 前缀），并在启动及保存配置时注入内置后端环境变量。保存凭证发生变化时，若自有内置后端处于空闲则自动热重启使其生效；忙碌或复用外部后端时返回 `backendRestartRequired: true` 提示用户重启。

六项桌面运行设置为信任环境代理、翻译流式传输、允许本地/私网服务、最大运行任务数（1–8）、派生缓存保留天数（0 / 7 / 14 / 30）和翻译与 Agent 缓存保留天数（30 / 90 / 365），默认依次为 `true` / `true` / `false` / `4` / `14` / `90`。它们保存在桌面配置顶层，不进入任务负载；修改后经 `restart_backend` 重启本实例持有的服务生效，Web 端隐藏这些控件。

详细字段见 [API 总入口](../api/index.md)、[翻译参数](../../api/04-翻译/01-翻译参数.md)、[渲染参数](../../api/05-渲染/01-渲染参数.md) 和 [Reader AI API](../api/reader-ai-chat.md)。实施证据见 [完成归档与四阶段验收](../../plans/2026-12-09-frontend-capability-completion-plan.md)。

## 联调、主题与代码入口

- **图书馆数据层 API 联调** → [frontend-library-api.md](./frontend-library-api.md)（Reference · Canonical）
- **阅读器与首页无刷新导航（Soft Reader）** → [soft-reader-no-refresh.md](./reader-home-navigation/soft-reader-no-refresh.md)（Explanation / Reference）
- **主题皮肤与装饰包** → [THEME_SYSTEM.md](./theme-system/THEME_SYSTEM.md)、[ADDING_A_THEME.md](./theme-system/ADDING_A_THEME.md)、[DECOR_PACKS.md](./theme-system/DECOR_PACKS.md)、皮肤规格（[江南](./theme-system/skins/jiangnan.md) / [墨家](./theme-system/skins/mojia.md)）、[实验装饰资产](./theme-system/experimental-ornaments/README.md)
- **图标设计与交付** → [ICON_BRIEF.md](./icon-design/ICON_BRIEF.md)、[notes.md](./icon-design/notes.md)、[deliverables/README.md](./icon-design/deliverables/README.md)、[预览页](./icon-design/deliverables/preview/index.html)、[build_preview.py](./icon-design/build_preview.py)
- **相关后端与桌面端文档** → [AI Runtime 文档](../ai-runtime/README.md)、[desktop/README.md](../../../desktop/README.md)、[frontend/README.md](../../../frontend/README.md)

## 历史迁移与过程归档（均已标 `Status: Archived`）

以下文档仅保留作历史迁移与早期优化参考，不作现行规范：

- [React 最近任务迁移蓝图](./react-migration-recent-jobs-blueprint.md)
- [React 对话框迁移蓝图](./react-migration-dialogs-blueprint.md)
- [React 旧实现审计](./react-migration-legacy-audit.md)
- [前端优化记录](./optimization_notes.md)
- [前端状态 Smoke 笔记](./status_smoke.md)（最新报告见 [frontend-status-smoke-latest.json](../../ops/reports/frontend-status-smoke-latest.json)）

主要代码入口：

- `frontend/src/pages/`、`frontend/src/shared/react/`
- `frontend/src/js/`
- `frontend/src/styles/`
- `frontend/package.json`

桌面端同步：

- 修改 `frontend/src/**` 后，运行 `npm --prefix desktop run sync-frontend`，它会重新构建网页前端并同步到 `desktop/app/frontend`。
- 提交前运行 `npm --prefix desktop run verify-frontend-sync`，它会先同步桌面前端，再跑桌面前端 smoke，避免 Electron 打包继续使用旧页面。
