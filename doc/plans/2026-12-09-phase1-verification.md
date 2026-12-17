> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/frontend/README.md`

# Phase 1 实现与验收记录

Phase 1 已完成；下表列出的验收命令均退出成功。Python 全量测试另有 3 项因样本、可选依赖或 Windows 平台条件跳过。

验收日期：2026-12-10。实施依据：`2026-12-09-frontend-capability-completion-plan.md` 第 2.2、4.1、4.3、4.4、5 节与第 6 节 Phase 1。

当前 worktree 保留已验收的 Phase 0 改动。本记录只归纳 Phase 1 的新增与衔接工作；未执行 `git commit` 或 `git push`。

## 1. 后端能力探针

新增经过既有 API 认证的只读 `GET /api/v1/capabilities`，返回统一响应封装：

- `render_engines.rpr_fit`：可用性、不可用原因，以及就绪时的 Node 版本。
- `ocr.scan_ocr_installed`：通过轻量依赖发现检查可选 OCR 组件，不加载模型。
- `ocr.providers`：已配置 Provider 的生效字节、页数上限与自动分片能力摘要。
- `runtime_assets`：复用既有运行时资产状态查询，不触发下载。

主要文件：

- `backend/rust_api/src/services/capabilities.rs`
- `backend/rust_api/src/routes/capabilities.rs`
- `backend/rust_api/src/routes/{common,mod}.rs`
- `backend/rust_api/src/services/mod.rs`
- `backend/rust_api/src/app/router.rs`
- `backend/rust_api/scripts/check_architecture.py`
- `backend/scripts/services/rendering/output/runtime_capabilities.py`
- `backend/scripts/services/rendering/output/rpr/engine_cli.py`
- `backend/rust_api/API_SPEC.md`

采用已确认的方案 A：不升级 Electron，不向桌面安装包加入 `backend/rendering-engine`。探针与实际渲染共用引擎解析器；配置的 Electron Node 版本过低时，尝试本机 PATH 中符合 Node ≥22.8 的 Node。检查引擎入口和运行依赖，Node 版本查询限时 1 秒，整个 Python 探针限时 4 秒。Windows 子进程隐藏控制台。

前端 `frontend/src/js/api/capabilities.ts` 合并正在执行的探针请求，每次重新进入面板重新检查。`rpr_fit` 未就绪时禁用选项并显示原因；上传、书架翻译和阶段重试在提交前再次检查，继承原任务引擎的重试也检查原引擎。

## 2. 升格 API 字段与旧环境变量兼容

| API 字段 | 合法值 | 未提供字段时的兼容来源 |
| --- | --- | --- |
| `render.toc_mode` | `reflow` / `replace` | `RETAIN_TOC_MODE` |
| `render.symbol_replace` | 布尔值 | `RETAIN_SYMBOL_REPLACE` |
| `render.rpr_font_weight` | `300` / `400` | `RETAIN_RPR_PDF_FONT_WEIGHT` |
| `translation.options.repair_profile` | `fast` / `quality` | `RETAIN_TRANSLATION_REPAIR_PROFILE` |

Rust 输入和校验、Stage Spec 与 Python 消费链路均已接通。可选字段缺省保留旧行为，显式 `false` 原样生效。

主要文件：

- `backend/rust_api/src/models/input/render.rs`
- `backend/rust_api/src/services/job_validation.rs`
- `backend/rust_api/src/worker_command/stage_specs.rs`
- `backend/scripts/foundation/shared/stage_specs.py`
- `backend/scripts/foundation/config/render_options.py`
- `backend/scripts/services/rendering/workflow/render_only.py`
- `backend/scripts/services/translation/entrypoints/{from_ocr_pipeline,translate_only_pipeline}.py`
- `backend/scripts/services/ocr_provider/provider_pipeline.py`
- `backend/scripts/services/mineru/mineru_pipeline.py`
- `backend/scripts/services/translation/workflow/{execution.py,phases/repair.py}`
- `backend/scripts/services/translation/llm/shared/stage_options.py`

渲染覆写在独立 worker 进程入口统一应用，使目录预处理、渲染线程和 Node 子进程读取同一份设置。修复档位使用请求级作用域，覆盖规划与执行，并从 LLM Provider 的扩展请求体中过滤。

## 3. 设置中心、持久化与请求组装

新增“渲染与排版”和“翻译与 Agent”面板，原有四个 Tab、设置弹窗和词表入口的 DOM 选择器及 `forceMount + hidden` 契约保持通过既有测试。

说明：当前已验收的 v2 基线已移除旧 `#credentials-btn` 启动器，并将 `CredentialsWorkbench` 内嵌到 API 面板；既有测试明确断言旧启动器不存在。本次沿用该基线，保留实际的凭据保存入口和选择器，未重新引入旧启动器。

| 模块 | 主要文件 | 完成内容 |
| --- | --- | --- |
| 设置入口 | `frontend/src/pages/home/features/settings/SettingsHubDialog.tsx`；`frontend/src/pages/home/composition/external.ts` | 增加 `translation`、`rendering` Tab；JS 能力通过 external 网关提供。 |
| 渲染面板 | `frontend/src/pages/home/features/settings/{RenderOptionsPanel.tsx,OptionFields.tsx,use-capabilities.ts}` | 引擎、五种模式、清理策略、字体、字号统一、目录与符号表替换、字号与行距系数、DPI；高级区提供自动编译并发、四项文本框收缩与 rpr 字重；恢复默认和非默认计数。 |
| 翻译面板 | `frontend/src/pages/home/features/settings/TranslationOptionsPanel.tsx` | 翻译记忆、规则模板、自定义规则、标题保留、修复档位；translation/table/toc 三大 Agent 的选项及成本、耗时和多模态要求提示；高级批大小设置。 |
| 配置模型 | `frontend/src/js/config/{capability-options,workflow-defaults}.ts`；`frontend/src/js/features/workflow/{rules,controller,payload}.ts` | 共用默认值、字段别名和归一化器；编译并发默认 0；完整组装 render 与 translation.options；等待保存成功后更新状态。 |
| 桌面持久化 | `frontend/src/js/config/desktop-persistence.ts`；`desktop/src/main/desktop-config.js` | 开发者配置中的 renderConfig、translationOptions 同步到浏览器和 runtime 镜像；通过真实磁盘及 IPC 往返测试。复用 Phase 0 已补齐的 storage、persisted-config 字段保留逻辑。 |
| 标题策略 | `frontend/src/js/features/credentials/dialog-values.ts` | API 凭据表单保存不再将已配置的标题保留策略写回默认值。 |
| 样式与产物 | `frontend/src/styles/pages/home/credential-settings.css`；`frontend/styles.css`；`frontend/dist/` 和页面缓存版本文件 | 表单使用既有主题变量和固定类名；缩小新面板控件、渲染设置支持两列布局；构建并通过仓内同步脚本更新桌面 bundle。 |

## 4. 单次任务覆写与带参阶段重试

| 模块 | 主要文件 | 完成内容 |
| --- | --- | --- |
| 单次任务选项 | `frontend/src/pages/home/features/upload/PageRangeDialog.tsx`；`frontend/src/js/features/workflow/controller.ts` | 覆写本次词表、翻译模式、排版引擎和仅翻译工作流；以 uploadId 隔离，下一次上传清空覆写，书架和全局设置保持独立。 |
| 调参重渲染 | `frontend/src/pages/home/features/status/{StageRetryTools,StageRetry,StatusCardEmbedded}.tsx` | 读取原任务参数，提供原参数重跑和调整排版入口；仅发送用户修改的 render 字段，默认 `create_new_job=false`，复用已译文原地渲染。 |
| 最新设置重翻 | `frontend/src/pages/home/features/status/StageRetryTools.tsx` | 使用当前模型、提示词、词表及 Agent 设置生成 translation 覆写；显式清理旧 Full URL、旧 reasoning 和旧内联词表。 |
| 彻底重跑 | `frontend/src/pages/home/features/status/StatusCardMain.tsx` | 终态任务显示入口，以 OCR 阶段和 `forceFullReprocess=true` 发起整链路重跑。 |
| 事件及 API 链路 | `frontend/src/pages/home/composition/{create-lifecycle,types,external}.ts`；`frontend/src/js/features/job-runtime/controller.ts`；`frontend/src/js/api/{jobs-actions,jobs-submit,documents,capabilities}.ts` | 传递 overrides/createNewJob，保留幂等提交；原参数重试和覆写重试均执行引擎可用性检查。 |

## 5. 回归覆盖

- `frontend/tests/phase1-config-contract.test.mjs`：Web 配置往返、完整渲染及 Agent 请求、单次覆写隔离、上传/书架/重试的能力检查、幂等头和事件链路。
- `frontend/tests/phase1-options-component.test.mjs`：面板控件保存、恢复默认、rpr 禁用与字重联动、三大 Agent、设置 DOM 契约、原地重渲染只发送改动字段、最新设置重翻、单次上传覆写及彻底重跑。
- `frontend/tests/phase0-config-contract.test.mjs`：补充完整 Phase 1 配置经真实桌面 IPC 和配置存储的往返。
- `desktop/src/main/desktop-config.test.mjs`：渲染及 Agent 配置的磁盘、浏览器和 runtime 镜像一致性。
- `backend/rust_api/src/api_tests/{runtime_assets.rs,jobs_retry/retry_stage.rs}`：能力探针认证、只读和离线行为；升格字段原地重渲染成功及非法覆写回滚。
- `backend/rust_api/src/{models/input/render.rs,services/capabilities.rs,services/job_validation.rs,worker_command.rs}`：字段缺省/显式值、枚举校验、生效 Provider 限额和 Stage Spec 透传。
- `backend/python-tests/test_phase1_capability_options.py`：15 项用例，覆盖四类 Stage Spec、环境变量兼容、显式 false、非法值、修复作用域、Provider 参数过滤、轻量探针及旧 Electron 使用本机新 Node。
- `backend/translation-agent/tests/test_engine_review_options.py`：额外复验 11 项 review 兼容用例。

视觉脚本 `frontend/scripts/visual-check.mjs` 原先引用旧阅读器抽屉、旧首页入口和旧加载选择器，无法跑完已验收基线。脚本现已改用实际 react-pdf/FAB、书架和 SoftReaderHost 入口；保留原有 12 个场景意图并增加三个 Phase 1 场景。12 张旧基线按当前界面更新并逐张检查，三个新面板也已检查。像素对比阈值未放宽；最终普通 `visual:check` 的 15 个状态均为 0.000% 差异。

## 6. 命令实测结果

在 Windows PowerShell 中执行。Python 使用项目支持的 3.11.16 隔离环境，运行前将 `C:/Users/yusen/AppData/Local/Temp/retainpdf-phase0-venv/Scripts` 加到 PATH，并设置 `PYTHONUTF8=1`。以下日志位于仓库根目录，未纳入版本控制。

| 命令 | 本轮结果 | 日志 |
| --- | --- | --- |
| `npm --prefix frontend run typecheck` | 通过 | `phase1-typecheck.log` |
| `npm --prefix frontend run build` | 通过 | `frontend-build-phase1.log` |
| `npm --prefix frontend test` | 811 passed，0 failed，0 skipped | `frontend-tests-phase1.log` |
| `npm --prefix frontend run visual:check` | 15 个状态通过，均为 0.000% 差异 | `visual-phase1.log` |
| `npm --prefix desktop test` | 30 passed，0 failed | `phase1-desktop-tests.log` |
| `npm --prefix desktop run verify-frontend-sync` | 通过；包含重新构建、frontend-only 同步和两项 smoke | `desktop-sync-phase1.log` |
| `cargo test`，工作目录 `backend/rust_api` | 415 passed，0 failed，0 ignored | `rust-tests-phase1.log` |
| `python backend/rust_api/scripts/check_architecture.py` | 通过，0 违例 | 终端输出 |
| `python backend/python-tests/run_python_tests.py` | 全量 1411 passed，3 skipped，0 failed | `python-tests-phase1.log` |
| `python backend/scripts/devtools/check_pipeline_architecture.py` | 通过，0 违例 | 终端输出 |
| `python -m pytest backend/translation-agent/tests/test_engine_review_options.py -q` | 11 passed | 终端输出 |
| `git diff --check` | 通过 | 终端输出 |

Python 全量测试包含新增 Phase 1 测试及 rendering、translation、stage_specs 相关测试。3 项跳过原因：

1. `test_bbox_text_strip_document.py`：本地缺少指定 sample job。
2. `test_rpr_fit_route.py`：阅读器字体子集测试需要未安装的可选 fontTools/brotli。
3. `test_translation_context_and_schema.py`：Windows 不支持 SIGALRM 定时器。

全量 Python 输出另有 5 条既有 Swig 类型弃用警告。

## 7. 工作区收尾

- 对 `frontend/vendor/` 中 34 个变更文件逐一与 HEAD 比较，统一 CRLF/LF 后内容完全相同，已仅还原该目录的无关噪声。
- `backend/scripts/*.egg-info/` 当前不存在，无需清理。
- 保留必要的前端构建产物、视觉脚本及 15 张基线；桌面 bundle 已按仓内 `verify-frontend-sync` 脚本同步。
- 停止本轮创建的端口 40152 静态调试服务器。
- 保留 Phase 0 和当前 worktree 其他既有改动，未执行提交或推送。
