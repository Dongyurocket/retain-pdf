> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/frontend/README.md`

# Phase 2 实现与验收记录

验收日期：2026-12-10。范围对应能力补全计划第 4.2、4.4 节与第 6 节 Phase 2。

Phase 2 已完成，下列验收命令均退出成功。Python 全量有 3 项因样本、可选依赖或 Windows 平台限制跳过。保留当前 worktree 中已验收的 Phase 0/1 改动，未执行 commit 或 push，未实现 Phase 3 的新增面板。

## 1. 动态 OCR Provider 与安全边界

主要文件：

- `frontend/src/js/api/providers.ts`
- `frontend/src/js/config/providers.ts`
- `frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx`
- `frontend/src/pages/home/composition/external.ts`
- `frontend/src/js/features/credentials/{browser,state,ocr-readiness-flow,validation}.ts`
- `desktop/src/main/desktop-config.js`

完成内容：

- 新增认证请求 `fetchOcrProviders()`，读取 `/api/v1/providers/ocr`；静态 Paddle/MinerU 元数据与后端返回的 Provider 列表合并。
- `local` 等服务端 Provider 可以选择、保存和提交，不再误用 Paddle Token，也不要求前端校验 Paddle 凭据。
- 服务端 Provider 面板仅展示“由服务端环境变量配置”，忽略后端元数据中的命令输入定义。
- 动态 Provider 提交仅包含 `provider` 和 `page_ranges`；不发送 `command`、`raw_provider`、第三方 Token 或任意客户端执行选项。
- 桌面配置允许合法动态标识符；OCR 选项过滤服务端专属键、原型键、嵌套对象及非有限数字。

## 2. Paddle V4、MinerU 高级选项与配置往返

主要文件：

- `frontend/src/js/config/{providers,storage}.ts`
- `frontend/src/js/desktop/host.ts`
- `frontend/src/js/features/workflow/{controller,payload}.ts`
- `frontend/src/js/features/credentials/{dialog-values,dialog-sync,browser,persistence,state,validation}.ts`
- `frontend/src/pages/home/composition/create-credentials.ts`
- `frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx`
- `desktop/src/main/desktop-config.js`

完成内容：

- OCR 配置值统一支持 `string | number | boolean`，沿用已有 Web/Desktop 持久化与 IPC 链路；数值阈值和显式 `false` 均原样保留。
- Paddle 可配置印章识别、跨页重组、跨页合表和标题层级重建。
- 选择 VL-1.8 时显示变形检测、独立公式拆分及四项阈值；开启跨页后处理时显示“≥2 页、约 100× CPU 耗时、跨页合表风险”提示。
- 未编辑的可选控件不落盘、不发请求，保留后端模型默认值：旧 VL 模型的跨页后处理默认开启，VL-1.8 默认关闭。
- PP-StructureV3 使用后端固定参数，不展示无效的 VL V4 控件。
- 根据能力探针展示 `ocr_crop` 就绪状态；不发送未支持的 OCR 开关。
- MinerU 高级区提供 `is_ocr`、整数 `poll_interval` / `poll_timeout` 和 `extra_formats`；说明 `no_cache` / `cache_tolerance` 只对远程 URL 生效。
- 修复凭据验证更新深拷贝 store 快照时清空本地选项草稿的问题。

## 3. 动态上传限额

主要文件：

- `frontend/src/js/config/upload-limits.ts`
- `frontend/src/js/api/capabilities.ts`
- `frontend/src/js/features/upload/controller.ts`
- `frontend/src/js/features/app-actions/submit-flow.ts`
- `frontend/src/pages/home/composition/{create-workflow-upload,create-app-actions,types,external}.ts`
- `frontend/src/pages/home/features/upload/{HeroUpload.tsx,use-ocr-upload-limits.ts}`

完成内容：

- 使用 `capabilities.ocr.providers` 中生效的字节、页数与自动分片能力更新提示和拦截。
- 离线回退按 Provider 区分：Paddle 大文件自动分片、最多 999 页；MinerU 最多 200 MiB / 600 页；未知服务端 Provider 由服务端校验。
- 自动分片 Provider 的 `max_bytes` 作为分片能力信息，不当作整个文件的大小上限。
- 文件选择、本地页数检查、上传结果和提交前校验使用同一套限制；上传后切换 Provider 会再次校验。
- 增加选择版本守卫，旧的异步能力查询或上传响应不能覆盖新文件的状态。
- 能力请求设 8 秒超时，查询失败使用 Provider 回退值。

## 4. 渲染诊断

主要文件：

- `frontend/src/js/status-detail/render-diagnostics.ts`
- `frontend/src/shared/react/RenderDiagnosticsPanel.tsx`
- `frontend/src/pages/home/features/status-detail/StatusDetailDialog.tsx`
- `frontend/src/pages/detail/{DetailApp.tsx,external.ts}`
- `frontend/src/js/api/jobs-actions.ts`
- `backend/rust_api/src/services/jobs/facade/query/diagnostics.rs`
- `backend/rust_api/src/api_tests/jobs_diagnostics.rs`

完成内容：

- 主页状态详情与独立详情页共用诊断呈现器，显示请求/实际引擎、回退原因和说明、Typst 兜底页码及条目、目录及符号表替换统计。
- 兼容原始数组和后端有界 `{count, head, tail}` 列表，以及字符串/对象形式的引擎诊断。
- Rust 诊断查询补入 pipeline summary 顶层的引擎元数据，避免后端已记录回退信息却未返回前端。
- React 以文本方式渲染诊断，测试验证内容不能注入脚本。

## 5. 导出与产物闭环

主要文件：

- `frontend/src/js/api/jobs-artifacts.ts`
- `frontend/src/js/features/artifact-downloads/job-export.ts`
- `frontend/src/shared/react/ArtifactExportPanel.tsx`
- `frontend/src/pages/home/features/library/detail/{BookDetailDialog.tsx,tabs/BookDetailMoreTab.tsx}`
- `frontend/src/pages/home/features/status-detail/StatusDetailDialog.tsx`
- `frontend/src/pages/home/features/status/StatusCardEmbedded.tsx`
- `frontend/src/pages/home/composition/external.ts`
- `frontend/src/pages/detail/{DetailApp.tsx,external.ts}`

完成内容：

- 规范封装译文 PDF、双栏对照 PDF、整包 ZIP、归一化 JSON、归一化报告与 Markdown ZIP 地址；受保护请求保留认证信息。
- 书架详情替换“更多能力即将接入”占位内容，并保留原 DOM ID；状态详情、嵌入状态卡和独立详情页接入共享面板。
- 面板根据 manifest 显示产物就绪状态、清单、大小、下载中及错误信息。
- 双语 Markdown 导出复用已有 reader ZIP 构造器，包含原文、译文、双语对照 Markdown 与共享图片；测试检查实际 ZIP 内容。
- 旧任务缺少完整双语条目时，明确提示并兼容导出服务端 Markdown ZIP，避免将仅含原始 Markdown 的旧 ZIP 静默标为双语产物。

## 6. 独立详情页对齐与样式共享

主要文件：

- `frontend/src/pages/detail/components/JobTools.tsx`
- `frontend/src/pages/detail/{DetailApp.tsx,external.ts}`
- `frontend/src/styles/core/translation-debug.utilities.css`
- `frontend/src/styles/entries/{home,detail}.css`
- 移除原 home 专属的 `frontend/src/styles/pages/home/status-detail-translation.utilities.css`，改由共享样式提供相同规则。
- `frontend/src/pages/home/features/settings/TranslationOptionsPanel.tsx`

完成内容：

- 独立详情页读取阶段动作及禁用原因，支持阶段重试；原参数渲染请求显式发送 `create_new_job=false`。
- 按需加载翻译调试，复用已有 TranslationDebugTab、数据端口和协调器，支持诊断、筛选、分页、选择条目和单条 replay。
- 翻译调试区域占满整行，避免双栏调试内容挤入三列卡片中的一列。
- 依赖统一经 `pages/detail/external.ts` 提供；没有新增 pages 直接引用 JS 实现层的入口。
- 回归中修复翻译设置面板挂载刷新覆盖即时输入、批量更新丢失嵌套 Agent 选项的问题。

## 7. 新增与更新的测试

| 测试文件 | 覆盖内容 |
| --- | --- |
| `frontend/tests/phase2-contract.test.mjs` | 8 项：V4 标量及默认省略、MinerU、local 安全与凭据、DOM 数值读取、动态限额、异步选择与切换 Provider 重校验、渲染诊断、认证和规范导出端点。 |
| `frontend/tests/phase2-components.test.mjs` | 6 项：动态面板、VL-1.8 风险提示/阈值草稿/固定模型、产物就绪和下载、诊断安全文本、双语 ZIP 与旧任务提示、详情页翻译调试/replay、阶段禁用及原地请求。 |
| `frontend/tests/credentials-validation.test.mjs` | 未知服务端 Provider 不再回落到 Paddle Token 的预期。 |
| `desktop/src/main/desktop-config.test.mjs` | 新增动态 Provider、布尔及浮点阈值真实落盘与 browser/runtime 镜像往返，以及服务端专属参数过滤。 |
| `backend/rust_api/src/job_runner/ocr_flow/paddle_payload.rs` | 新增完整 V4 布尔与浮点阈值 payload 测试。 |
| `backend/rust_api/src/worker_command.rs` | 扩展 provider.spec.json 的 V4 字段和标量类型断言。 |
| `backend/rust_api/src/api_tests/jobs_diagnostics.rs` | 扩展引擎元数据及目录/符号表统计断言。 |
| `backend/python-tests/test_phase2_ocr_options.py` | 4 项：Stage Spec 到真实 Paddle payload 的全部 V4 字段和类型、旧/新模型默认值、VL-1.8 专属选项隔离。 |

## 8. 视觉与构建产物

- 保留 Phase 1 的 15 个场景，增加 `settings-ocr-v4`、`book-exports`、`detail-translation-debug`、`detail-render-diagnostics` 四个场景。
- 已核查新增截图与发生变化的页面，确认无控件遮挡、异常溢出或调试区域挤压。
- Phase 2 更新既有 `detail`、`render-retry-options` 两张基线，以及新增 OCR 面板场景的最终截图；其他既有基线沿用 Phase 1。
- 像素差异阈值未放宽。最终普通 `visual:check` 的 19 个状态全部通过，均为 0.000% 差异。
- 视觉静态服务在 Windows 使用 `python`，并轮询启动就绪状态，避免 Microsoft Store `python3` 别名和固定等待导致的启动失败。
- 已保留重建的 `frontend/dist/`、`styles.css`、HTML 缓存版本和生成版本文件。
- 使用仓内 `verify-frontend-sync` 脚本重建并同步桌面 frontend-only bundle，两项桌面前端 smoke 均通过。
- 构建后逐文件比较 HEAD 与当前 vendor 内容，确认 34 项均仅有换行差异后还原；`frontend/vendor/` 最终无变更。
- 未发现 `backend/scripts/*.egg-info/` 生成目录；临时日志位于已忽略的 `.context/`。

## 9. 命令实测结果

命令在 Windows PowerShell 中执行。Rust 调用 Python 的测试及 Python 检查使用 Python 3.11.16 隔离环境：将 `C:/Users/yusen/AppData/Local/Temp/retainpdf-phase0-venv/Scripts` 加到 PATH，并设置 `PYTHONUTF8=1`。

| 命令 | 实测结果 | 日志 |
| --- | --- | --- |
| `npm --prefix frontend run typecheck` | 通过 | `.context/phase2-typecheck-final.log` |
| `npm --prefix frontend run build` | 通过；最终源码也经桌面同步脚本重新构建 | `.context/phase2-build-final.log`、`.context/phase2-desktop-sync.log` |
| `npm --prefix frontend test` | 825 passed，0 failed，0 skipped；包含模块边界、主题棘轮与设置 DOM 契约 | `.context/phase2-frontend-final.log` |
| `npm --prefix frontend run visual:check` | 19 个场景通过，均为 0.000% 差异 | `.context/phase2-visual-final.log` |
| `npm --prefix desktop test` | 31 passed，0 failed | `.context/phase2-desktop-test.log` |
| `npm --prefix desktop run verify-frontend-sync` | 通过；含前端构建、同步、首次启动与 bundle smoke | `.context/phase2-desktop-sync.log` |
| `cargo test`，目录 `backend/rust_api` | 416 passed，0 failed，0 ignored | `.context/phase2-rust-final.log` |
| `python backend/rust_api/scripts/check_architecture.py` | 通过，0 违例 | 终端输出 |
| `python backend/python-tests/run_python_tests.py` | 全量 1415 passed，3 skipped，0 failed | `.context/phase2-python-test.log` |
| `python backend/scripts/devtools/check_pipeline_architecture.py` | 通过，0 违例 | 终端输出 |
| `python -m pytest backend/translation-agent/tests/test_engine_review_options.py -q` | 11 passed | 终端输出 |
| `git diff --check` | 通过 | 终端输出 |

Python 全量包含新增 Phase 2 测试和 rendering、translation、stage_specs 相关测试。3 项跳过原因：

1. `test_bbox_text_strip_document.py`：指定 sample job 不在本地。
2. `test_rpr_fit_route.py`：字体子集测试需要未安装的可选 fontTools/brotli。
3. `test_translation_context_and_schema.py`：Windows 不支持 SIGALRM 定时器。

Python 输出有 5 条既有 Swig 类型弃用警告；前端构建有 Node shell 参数弃用警告，均未影响命令退出状态。本轮使用 mock/契约/组件/本地 API 测试，未调用真实收费 OCR 或 LLM 服务。
