> Status: Canonical | Scope: 前端 v5 设置中心、能力探针、原地重渲染、收藏与桌面配置契约 | Code Truth: `frontend/src/`

# 前端文档

这里存放前端联调、主题与图标设计、迁移方案、状态检查和优化记录。

## v5.0.0 产品与配置入口

生产前端位于 `frontend/`，index / reader / detail 三页均为 React SPA（esbuild + Tailwind 4）；`frontend-react/` 是独立技术栈的迁移区。

设置中心由 `SettingsHubDialog.tsx` 管理，当前顺序与职责为：

| Tab ID | 面板 | 内容 |
| --- | --- | --- |
| `api` | API 设置 | 内含「API 设置」和「任务选项」子页：OCR / 翻译模型与端点、独立 AI 模型，以及请求控制、翻译模式、上下文 / 术语注入和并发。 |
| `translation` | 翻译与 Agent | 翻译记忆、标题策略、专业规则、自定义规则、三类 Agent 与修复档位，高级区提供翻译 / 分类批大小。 |
| `rendering` | 渲染与排版 | `typst` / `rpr_fit`、页面模式、去字策略、字体与字号统一、目录和符号表替换、字号 / 行距 / DPI，以及高级并发、文本框内缩和 rpr 字重。 |
| `runtime` | 运行与存储 | 字体 / Typst 运行资产状态、下载 / 重试；桌面 bridge 存在时提供本地服务运行设置。 |
| `glossary` | 词表 | 命名术语表、固定译法、保留词和 CSV / TXT 导入。 |
| `appearance` | 外观 | 主题与配色。 |
| `update` | 更新 | 当前版本与 GitHub Releases 更新检查。 |

保留 `data-settings-tab` / `data-settings-panel`、既有 DOM ID 及 `forceMount + hidden` 契约；面板隐藏时应停止其轮询。

### 能力探针与上传限制

`GET /api/v1/capabilities` 提供 `render_engines.rpr_fit`、`ocr.scan_ocr_installed`、`ocr.providers` 和 `runtime_assets`。前端合并正在进行的探针请求，每次进入相关面板重新检查；`rpr_fit` 不可用时禁用并展示原因，上传、书架翻译和阶段重试在提交前复查实际使用的引擎。

上传提示和拦截读取当前 Provider 的生效字节 / 页数限额。探针失败时按 Provider 兜底：MinerU 200 MiB / 600 页，Paddle 100 MiB / 999 页且支持本地大文件自动分片。分片的整文件字节豁免受请求条件约束，页数和最终接收结果由后端校验。`scan_ocr_installed` 仅检查包是否可发现，不代表模型资产就绪。

### 带参数重试与任务工具

状态卡及书架嵌入详情按 `stage-actions` 展示重试操作，提供「按当前翻译设置重试」和渲染参数表单；独立 detail 页提供按原参数执行的阶段重试。渲染表单读取原任务，只将修改字段发送至 `retry-stage.overrides.render`，以 `create_new_job=false` 复用 job 和译文原地重渲染。「按当前翻译设置重试」发送当前翻译配置；OCR / 翻译重试创建新任务。各入口复用引擎能力检查。

首页 / 详情 / 阅读器提供可用产物导出入口，下载就绪状态来自服务端；渲染诊断展示遮盖兜底页 / 块，翻译调试按稳定诊断接口读取。

### 收藏与 AI 问答

阅读器选区浮条可创建服务端收藏 / 摘录，优先匹配 block 锚点，失败时保存页码和原文快照；source-only 文档无 job 时也可收藏。首页收藏与阅读器收藏均支持编辑 / 清空备注、删除和定位，修改后更新界面并通知刷新；原有本地批注继续独立保存。后端通过 favorites 的 POST / GET / PATCH / DELETE 接口持久化收藏。

首页和阅读器统一使用 `/api/v1/ai/ask`，支持独立模型、Full URL 与「压缩历史记忆」。`fetchReaderAiChat` 已废弃但保留兼容导出；新阅读器初始化设置 `includeMetadata: false`，跳过未消费的 metadata 请求，data-port 默认兼容行为仍保留。

### 运行资产与桌面设置

资产面板读 `/runtime-assets`，只有服务端 `downloads_enabled=true` 时开放下载 / 重试，下载期间轮询并在触发后保留短时查询窗口。下载由服务端固定清单控制，不接收任意 URL / 路径。

桌面运行设置为信任环境代理、DeepSeek 流式请求、允许私网 Provider 地址、最大运行任务数（1–8）、派生缓存保留天数（0 / 7 / 14 / 30）和翻译相关缓存 TTL（30 / 90 / 365），默认依次为 `true` / `true` / `false` / `4` / `14` / `90`。渲染中间缓存默认保留 14 天后自动清理；桌面并发任务数默认 4。设置保存在桌面配置顶层，不进入任务负载；保存后通过 `restart_backend` 重启本实例持有的服务生效，复用外部后端时拒绝重启。Web 端隐藏这些桌面控件。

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
