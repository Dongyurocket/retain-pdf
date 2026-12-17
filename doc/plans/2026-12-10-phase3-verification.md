> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/frontend/README.md`

# Phase 3 实现与验收记录

验收日期：2026-12-10。范围对应能力补全计划第 4.5、4.6、5 节及第 6 节 Phase 3。

Phase 3 实现及用户指定的自动化检查已完成。当前 worktree 中 Phase 0–2 的既有改动保留，未执行 `git commit` 或 `git push`。真实 Windows 桌面进程重启未做实机验证，原因和已验证范围见第 8 节。

## 1. 运行时资产与设置中心

修改/新增文件：

- `frontend/src/js/api/runtime-assets.ts`
- `frontend/src/pages/home/features/settings/RuntimeOptionsPanel.tsx`
- `frontend/src/pages/home/features/settings/SettingsHubDialog.tsx`
- `frontend/src/pages/home/features/settings/OptionFields.tsx`
- `frontend/src/pages/home/composition/external.ts`
- `frontend/src/styles/pages/home/credential-settings.css`
- `backend/rust_api/src/api_tests/runtime_assets.rs`

核心改动：

- 新增认证 GET 状态查询和 POST 下载封装，验证响应 envelope，支持取消与请求超时；不发送下载 URL 或客户端文件路径。
- 新增 `data-settings-tab="runtime"`，保留原有 Tab、DOM ID 和 `forceMount + hidden` 契约。
- 展示字体与 Typst 来源、版本、状态、下载进度和失败原因；按服务端 `downloads_enabled` 显示下载/重试入口。
- 下载期间轮询，触发下载后保留 15 秒查询窗口，覆盖服务端尚未发布 downloading 的间隙；面板隐藏或卸载后取消轮询。
- Rust 回归覆盖资产状态响应和下载触发接口的鉴权，测试保持离线。

## 2. 桌面运行设置、环境注入与重启 IPC

修改/新增文件：

- `frontend/src/js/config/runtime-settings.ts`
- `frontend/src/js/config/storage.ts`
- `frontend/src/js/config/persisted-config.ts`
- `frontend/src/js/config/desktop-persistence.ts`
- `frontend/src/js/desktop/host.ts`
- `frontend/src/pages/home/features/settings/RuntimeOptionsPanel.tsx`
- `desktop/src/main/runtime-settings.js`
- `desktop/src/main/desktop-config.js`
- `desktop/src/main/backend-env.js`
- `desktop/src/main/backend-restart.js`
- `desktop/main.js`

核心改动：

- 六项设置仅在检测到桌面 bridge 时展示，默认值依次为 `true / false / false / 4 / 0 / 90`；并发限 1–8，缓存天数按约定枚举校验。
- `desktopRuntimeConfig` 仅保存在桌面配置顶层，不进入 Web browser/runtime shadow，也不进入任务负载。
- 部分保存或部分 IPC 响应保留其余已保存运行字段；普通凭据、模型和任务参数保存不会清空运行设置。
- 环境注入采用固定白名单：
  - `PDF_TRANSLATOR_TRUST_ENV_PROXY`
  - `PDF_TRANSLATOR_DEEPSEEK_STREAM`
  - `RUST_API_ALLOW_PRIVATE_PROVIDER_URLS`
  - `RUST_API_MAX_RUNNING_JOBS`
  - `RUST_API_DERIVED_CACHE_RETENTION_DAYS`
  - `RETAIN_TRANSLATION_UNIT_CACHE_TTL_DAYS`
  - `RETAIN_DOMAIN_CONTEXT_CACHE_TTL_DAYS`
  - `RETAIN_AGENT_REQUEST_CACHE_TTL_DAYS`
- 保存后提示“重启本地服务生效”。重启按钮通过现有 preload 通用 `desktop:invoke` bridge 调用主进程新增的 `restart_backend`；无需增加第二套 preload 通道。
- 重启串行化；仅停止本桌面实例持有的 Rust/AI 子进程；等待所有停止结果后重新启动并读取最新设置；拒绝重启外部复用后端。
- 既有进程退出回调增加身份检查，避免旧进程退出清除替代进程的状态。
- 不开放数据根目录、监听地址、服务密钥或本地 OCR 命令等任意环境字段。

## 3. 阅读器服务端收藏

修改/新增文件：

- `frontend/src/js/api/favorites.ts`
- `frontend/src/js/mock/documents.ts`
- `frontend/src/pages/home/composition/external.ts`
- `frontend/src/pages/reader/external.ts`
- `frontend/src/pages/home/features/library/favorites/FavoritesView.tsx`
- `frontend/src/pages/reader/hooks/use-server-excerpt.ts`
- `frontend/src/pages/reader/components/react-pdf/ReaderSelectionToolbar.tsx`
- `frontend/src/pages/reader/components/react-pdf/ReaderFavoritesPanel.tsx`
- `frontend/src/shared/react/FavoriteActions.tsx`
- `frontend/src/styles/core/favorite-actions.css`
- `frontend/src/styles/reader/selection-pop.css`
- `frontend/src/styles/entries/home.css`
- `frontend/src/styles/entries/reader.css`
- `backend/rust_api/src/services/library/favorites.rs`
- `backend/rust_api/src/api_tests/library_data.rs`
- `backend/rust_api/API_SPEC.md`

核心改动：

- 新增 `patchFavorite` 及 mock 分支，仅提交备注，支持空字符串清除备注；编码收藏 ID 并显示服务端错误。
- 选区浮条新增“加入收藏 / 摘录”，与原有本地批注操作并存。优先匹配 normalized block/item 锚点，无法匹配时保留页码与选区原文快照。
- 支持 source-only 文档收藏；Rust 不再要求此类文档已有任务，保存文档/页码锚点。
- 首页收藏和阅读器收藏均支持编辑、清空备注与删除，操作完成后更新界面并通知收藏面板刷新。
- 修复首页收藏动作嵌套按钮问题；阅读器收藏面板直接显示加载错误。
- 浮条按实际高度选择选区上方或下方，并限制左右边界，避免新增按钮后靠近页顶被裁切。
- 新阅读器功能未写入 `legacy/`。

## 4. AI 独立模型与历史压缩

修改/新增文件：

- `frontend/src/pages/home/features/settings/AiAskOptionsPanel.tsx`
- `frontend/src/pages/home/features/credentials/CredentialsWorkbench.tsx`
- `frontend/src/js/config/{runtime-settings,storage,persisted-config,desktop-persistence}.ts`
- `frontend/src/js/reader/ai/config.ts`
- `frontend/src/js/reader/ai/ask-answerer.ts`
- `frontend/src/js/api/ai.ts`
- `frontend/src/pages/home/features/home-ask/HomeAskView.tsx`
- `frontend/src/pages/home/features/home-ask/use-home-ask-runtime.ts`
- `frontend/src/pages/reader/components/react-pdf/ReaderAiPanel.tsx`
- `frontend/src/pages/reader/components/react-pdf/assistant/use-reader-ask-runtime.ts`
- `frontend/src/styles/pages/home/home-ask.css`
- `frontend/src/styles/reader/float-ai.css`
- `desktop/src/main/{runtime-settings,desktop-config}.js`
- `backend/ai_service/retainpdf_ai/app.py`
- `backend/ai_service/tests/test_tools_and_app.py`

核心改动：

- API 设置底部提供可折叠的独立 AI 配置，完整保存 `useSeparateModel / model / baseUrl / url / apiKey`，支持 Web/Desktop 往返。
- 关闭独立配置时复用翻译模型；启用后使用独立凭据与端点。独立 API Key 缺失时不会误用翻译 Key，独立 Full URL 留空时不会继承翻译 Full URL。
- 首页与新阅读器问答 runtime 均接入有效 AI 配置，设置保存后通知运行中的问答界面。
- 两处问答面板提供“压缩历史记忆”，携带当前 conversation 和 `force_compress=true`。空会话或请求期间禁用入口。
- 压缩失败时禁止用本地 Markdown 降级回答冒充服务端记忆压缩。
- 后端已支持 `llm_url` 和强制压缩；补齐“请求显式提供 Base URL、Full URL 留空时清除服务端继承 Full URL”的优先级处理，且不修改全局服务配置。

## 5. 冗余请求与兼容出口

修改文件：

- `frontend/src/js/reader/data-port.ts`
- `frontend/src/pages/reader/hooks/use-reader-session.ts`
- `frontend/src/js/api/reader.ts`

核心改动：

- 新阅读器初始化使用 `includeMetadata: false`，跳过未消费的 metadata 请求。
- data-port 默认行为保持兼容，原调用仍可获取 metadata。
- 核查 `fetchReaderAiChat` 没有生产消费者后标记 deprecated；保留现有兼容导出和相关测试，data-port 旧聊天出口同步标记废弃。

## 6. 新增测试与视觉基线

- `frontend/tests/phase3-contract.test.mjs`：6 项，覆盖 Web/Desktop 持久化、独立 AI 配置及压缩请求、运行资产 API、收藏 CRUD、metadata 跳过/兼容、桌面六项设置组件保存和重启 bridge、并发校验及部分保存回归。
- `frontend/tests/phase3-components.test.mjs`：5 项，覆盖资产轮询/停止/Web 隐藏桌面控件、独立 AI 表单、选区收藏与本地批注、两处收藏编辑删除、两个实际问答 hooks 的压缩请求。
- `desktop/src/main/runtime-settings.test.mjs`：4 项，覆盖默认值/字段过滤/磁盘往返、八个环境变量注入、串行重启与外部进程保护、停止等待和超时。
- Rust 扩展 runtime assets 鉴权/状态以及 source-only 收藏 CRUD、清空备注测试。
- AI 服务扩展独立模型/凭据/Full URL 隔离和强制压缩测试。
- `frontend/scripts/visual-check.mjs` 增加六个状态及仅截图供核查的 `--capture`；不放宽现有差异阈值。
- 人工核查截图后新增六份基线：`settings-runtime`、`settings-desktop-runtime`、`settings-ai-model`、`home-favorite-edit`、`reader-favorite-edit`、`reader-selection-excerpt`。
- 更新 `reader-ai-open` 与 `reader-ai-answer` 两份既有基线，反映压缩按钮布局。
- 保留构建生成的前端 bundle、CSS、HTML 资源缓存串及版本文件，并通过仓内脚本同步桌面 frontend。

## 7. 实测命令与结果

Rust 测试在 PowerShell 中执行。后端检查使用已有 Python 3.11 虚拟环境 `C:/Users/yusen/AppData/Local/Temp/retainpdf-phase0-venv`，设置 `PYTHONUTF8=1`。

| 命令 | 结果 |
| --- | --- |
| `npm --prefix frontend run typecheck` | 通过 |
| `npm --prefix frontend run build` | 通过；最后一次桌面同步亦调用相同构建脚本 |
| `npm --prefix frontend test` | 836 passed，0 failed；含架构边界、主题颜色和 DOM 契约门禁 |
| `npm --prefix frontend run visual:check` | 25 个状态全部通过 |
| `npm --prefix desktop test` | 35 passed，0 failed |
| `npm --prefix desktop run verify-frontend-sync` | 通过；构建、`prepare-app.mjs --frontend-only`、首次运行 smoke 与 bundle 检查均通过 |
| `cargo test`（cwd `backend/rust_api`，PowerShell） | 417 passed，0 failed；无 Rust 编译告警 |
| `python backend/rust_api/scripts/check_architecture.py` | 通过，0 违例 |
| `python backend/python-tests/run_python_tests.py` | 全量 1415 passed、3 skipped、5 warnings，74.23 秒 |
| `python backend/scripts/devtools/check_pipeline_architecture.py` | 通过，0 违例 |
| `python -m pytest backend/ai_service/tests -q` | 35 passed、1 warning |

命令原始输出保存在当前 worktree 的忽略目录 `.context/phase3-*.log`；最后构建和桌面同步完整输出见 `phase3-desktop-sync.log`。

Python 三项跳过分别为：缺少样本任务；缺少可选 fontTools/brotli 字体子集依赖；Windows 无 SIGALRM 定时器。五条告警来自 SWIG 类型元数据。AI 服务一条告警为第三方 Starlette/httpx 弃用提示。构建仍有既有 Node `DEP0190` 提示；上述命令均成功退出。

## 8. 工作区收尾与验证边界

- 最后一次构建/同步后，对 `frontend/vendor/` 的 34 个修改路径逐一读取 HEAD 与当前字节，确认仅为 CRLF/LF 差异后还原；该目录最终无改动。
- 未发现待清理的未跟踪 `backend/scripts/*.egg-info/`。
- 没有改动新阅读器 `legacy/`，未执行 commit 或 push，保留其他阶段既有工作区内容。
- 当前 worktree 没有 `desktop/app/backend`、本地 Electron 可执行文件或可直接启动的 Rust API 调试可执行文件，因此未启动打包桌面端做真实进程重启、真实在线下载和模型调用验收。
- 已验证范围为：真实持久化实现和环境构造、注入生命周期的主进程重启测试、组件到真实 bridge/IPC 命令接口的测试、Rust 离线 HTTP 集成测试、AI 服务测试，以及桌面 frontend 同步和浏览器 mock 视觉检查。
