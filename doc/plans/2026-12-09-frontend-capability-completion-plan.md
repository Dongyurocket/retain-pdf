> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/frontend/README.md`

# RetainPDF 后端能力前端补全与配置链路治理计划方案

> **实施状态归档（2026-12-10）**：Phase 0–3 已于 `v5.0.0` 全部实施并合入 `main`，完成基线为 `55afe210d`。本文以下保留 2026-12-09 的审计发现、原始基线和实施建议，属于历史计划，不表示当前仍缺少这些能力；当前契约见 [API 总入口](../core/api/index.md)，产品入口见 [前端文档](../core/frontend/README.md)。
>
> **验收报告**：[Phase 0](./2026-12-09-phase0-verification.md) · [Phase 1](./2026-12-09-phase1-verification.md) · [Phase 2](./2026-12-10-phase2-verification.md) · [Phase 3](./2026-12-10-phase3-verification.md)。报告中的测试数字和环境限制为各阶段验收时的记录。

> **文档性质**：全栈只读审计与可执行实施计划（未修改仓库源码、未切换分支、未改动既有契约测试）。  
> **审计日期**：2026-12-09  
> **目标仓库**：`Dongyurocket/retain-pdf`（`c:/Users/yusen/Downloads/retain-pdf`）  
> **代码基线**：`main` @ `d15b11b44`（`v4.4.0` 发布基线）

---

## 1. 基线快照与执行摘要

### 1.1 全栈盘点基线

| 维度 | 核验值 | 说明 / 源码锚点 |
| --- | --- | --- |
| 仓库基线 | `v4.4.0` (`d15b11b44`) | `desktop/package.json:3`，桌面端仅发 Windows x64，已合入 PaddleOCR-VL-1.8、目录/符号表原位替换、三独立 Agent 包、`rpr_fit` 与 `runtime_assets` |
| Rust HTTP 路由总量 | **94**（主端口）+ **2**（精简端口） | [router.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/app/router.rs#L23-L328)；前端 `js/api/` 覆盖约 **62%**，有 **10 组**后端路由无封装或未接入 UI |
| 任务输入协议字段 | **66 项**（`source` 3 + `ocr` 18 + `translation` 29 + `render` 14 + `runtime` 2） | [models/input/](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/request.rs)；其中 **`render.*` 14 项全无前端配置 UI** |
| Stage Spec 与扩展包 | **5 + 1** 类 Stage Spec + **4** 独立子包 + **1** AI 服务 | `table-agent` / `toc-agent` / `translation-agent` / `rendering-engine` (`rpr_fit`) / `ai_service` |
| 前端配置与设置现状 | **4 个设置 Tab** + **2 个凭据子 Tab** + **1 个简易选项弹窗** | [SettingsHubDialog.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/SettingsHubDialog.tsx#L71-L83)、[TaskOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/TaskOptionsPanel.tsx#L32-L309) |
| 审计确认的既有断链 / 缺陷 | **P0 断链与契约缺陷 7 项**（前端 4 + 后端 3）+ **P1 持久层/契约缺陷 6 项** | 含 **9 个已在 UI 展示的翻译参数实际从未发往后端**、MinerU 本地上传漏传 v4 字段、前后端枚举值失配、桌面保存回刷等 |

### 1.2 核心审计结论（先止血，再补全，严守边界）

1. **P0 首要止血：现有界面存在“伪配置”断链，必须先于新增任何 UI 修复**  
   - **9 项已展示翻译参数被静默吞掉**：`TaskOptionsPanel.tsx` 与 `DeepSeekPanel.tsx` 将 `url`、`temperature`、`topP`、`maxRetries`、`reasoningEffort`、`translationMode`、`contextMode`、`glossaryMode`、`customRulesText` 写入 `developerConfig`，但提交链路必经的 `buildDeveloperConfigWithDefaults()`（[rules.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/features/workflow/rules.ts#L13-L36)）仅返回 12 个固定字段，**把上述 9 项全部丢弃**；同时桌面端保存后触发 `syncBrowserDialogFromCredentialState()` 会立刻把界面表单回刷回默认值。
   - **前后端枚举值失配**：[model-constants.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/model-constants.ts#L73-L83) 的 `CONTEXT_MODE_OPTIONS` 发送 `"none"` / `"full"`、`GLOSSARY_MODE_OPTIONS` 发送 `"none"`，而 Python [control_context.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/llm/shared/control_context.py#L342-L360) 只认 `"needed" | "all" | "off"` 与 `"matched" | "all" | "off"`，其余值静默回落默认。
   - **`workers = 0`（自动并发）被强改为 `100`**：[rules.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/features/workflow/rules.ts#L1-L11) 的 `positiveInteger(0, defaults.workers)` 因 `0 <= 0` 回落到 `DEFAULT_WORKERS = 100`。
   - **书架详情翻译入口缺项**：[documents.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/api/documents.ts#L166-L194) 与 `workflow/controller.ts:419-426` 仅发 `{ ocr, translation }`，漏发 `render` 与 `runtime`，缺少术语表选择、凭据/余额预检、`Idempotency-Key` 与 `409 derived_job_active` 自动切转。
   - **上传大小/页数上限四端失配**：前端硬拦 `50 MB / 999 页`（[upload-constants.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/upload-constants.ts#L2-L3)），桌面注入已废弃变量 `RUST_API_NORMAL_MAX_*`（[backend-env.js](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/src/main/backend-env.js#L34-L35)，Rust 侧 0 引用），而后端实际按 Provider 限额（MinerU `200 MB / 600 页`、Paddle `100 MB / 999 页` 且满足分片条件豁免整文件字节上限）。
2. **P1 核心能力补全：后端已具备、用户高频刚需但前端完全空白的四大块**  
   - **渲染与排版设置（最大空白区）**：后端 `RenderInput` 已有 **14 项**参数，加 `v4.4.0` 新增的 `render.engine`（`typst` vs `rpr_fit`）、目录原位替换（`RETAIN_TOC_MODE=replace`）、符号表原位替换（`RETAIN_SYMBOL_REPLACE`）与 `rpr_fit` 字重，**前端与 `desktop-config.js` 均为 0 配置入口**。同时，**「阶段重试带参数覆盖（`retry-stage.overrides` + `create_new_job=false` 原地重渲染）」**可让用户在译完后免重翻调字号/行距/去字策略/排版引擎，收益最高。
   - **翻译策略与三大独立 Agent**：`memory_mode`、`rule_profile_name`、`skip_title_translation`、`batch_size`、`translation.mode="precise"` 后端全贯通但前端缺失；`v4.4.0` 引入的 `translation-agent` / `table-agent` / `toc-agent`（`translation.options` 的 `engine`/`tables`/`toc`/`toc_context`/`agent_structure`/`read_first`/`review`）及译后修复档位（`fast`/`quality`）前端 0 入口。
   - **OCR 进阶与 PaddleOCR-VL-1.8 V4 参数**：后端已有 `GET /api/v1/providers/ocr` 动态发现与 `ocr.options` 中的 10 项 Paddle/VL-1.8 选项（`use_layout_deform`、`layout_split_formula`、`restructure_pages`、`merge_tables`、`relevel_titles`、`use_seal_recognition` 等），但前端仍硬编码 `paddle|mineru` 且不发 `ocr.options`。
   - **诊断可视化与产物导出闭环**：`render_diagnostics`（含 Typst 兜底页、引擎回退原因）、整包 ZIP、双栏对照 PDF（目前藏在阅读器 FAB）、产物清单与 `pages/detail` 的翻译调试/单条重放能力存在跨页割裂。
3. **P2 运行环境、桌面治理与协同体验补全**  
   - 运行时资产管理（`/api/v1/runtime-assets*`）、桌面本地运行设置（代理、私网/本地 Ollama 放行、缓存保留周期、并发任务数）、新 `react-pdf` 阅读器服务端收藏闭环（替代纯 `localStorage` 孤岛）、AI 问答独立模型配置（修复忽略 `Full URL`）。
4. **明确边界与防过度暴露**  
   - **严禁前端开放**：`ocr.options.command` / `raw_provider` / `RETAIN_LOCAL_OCR_COMMAND`（任意命令执行红线）、`RUST_API_OCR_PROVIDER_CONFIG`、数据路径与监听地址、多租户部署中的私网探活开关。
   - **不暴露给普通用户**：底层 HTTP 连接池/退避重试/尾队列分片等约 40 项内部调优环境变量，以及无业务消费者的遗留字段 `developer_mode`。
   - **特殊前置约束（`rpr_fit` 与 `ocr_crop`）**：核查证实 `desktop/scripts/prepare-app.mjs` **尚未打包 `backend/rendering-engine`**，且 `desktop/package.json:29` 的 `electron@^33.3.1` 内置 Node 20（低于 `rpr_fit` 要求的 `Node >= 22.8.0`，[engine_cli.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/output/rpr/engine_cli.py#L49)）；`ocr_crop` 依赖可选 extra `retainpdf-core[scan-ocr]`。前端开放开关前，必须配套**后端能力探针接口**展示真实就绪态，禁止让用户选了却静默回退。

### 1.3 分阶段治理路线图

```mermaid
flowchart LR
    P0["Phase 0: P0 止血与断链修复\n(9项伪配置/枚举/workers/持久层/小Bug)"] --> P1["Phase 1: 核心配置补全\n(渲染排版/翻译Agent/带参重渲染)"]
    P1 --> P2["Phase 2: OCR 进阶与诊断导出闭环\n(VL-1.8 V4/动态Provider/渲染诊断/对齐)"]
    P2 --> P3["Phase 3: 运行环境与阅读协作\n(Runtime Assets/桌面运行设置/收藏/AI)"]
```

---

## 2. 现状断链架构图与目标信息架构

### 2.1 当前配置链路断点全景（为何“配了不生效 / 后端有但配不了”）

```mermaid
flowchart TD
    UI["前端表单 (TaskOptionsPanel / DeepSeekPanel / OcrProviderPanels)"]
    UI -->|"写入 14 项"| DEV["developerConfig (localStorage / desktop)"]
    DEV -->|"workflow/rules.ts:13-36\n白名单仅放行 12 项"| DROP1["静默吞掉 9 项参数\n(url/temp/topP/retries/reasoning/mode/ctx/glossary/rules)"]
    DEV -->|"rules.ts:29 positiveInteger"| DROP2["workers=0 被强改为 100"]
    UI -->|"model-constants.ts:73-83"| ENUM["枚举失配: none/full\nPython 只认 off/all"]
    UI -.->|"desktop-persistence.ts:79-89\npersisted-config.ts:40-49"| DESK["桌面配置漏合并 model/baseUrl/url\n且无 renderOptions、写死 paddle|mineru"]
    LIB["书架详情翻译\n(BookDetailTranslateTab)"] -->|"documents.ts:166"| LIBGAP["缺少 render/runtime/词表/余额检查\n缺 Idempotency-Key 与 409 切转"]
    BACKEND["后端已有能力:\n14 项 render.* / 3 Agent / VL-1.8 V4 /\nTOC&符号表原位替换 / Runtime Assets"] -.->|"前端 0 入口"| NOUI["用户完全无法配置"]
```

### 2.2 目标前端信息架构（三层渐进式披露，避免“设置爆炸”）

为防止界面堆砌几十个参数滑块、同时严守既有测试契约（`#app-settings-dialog`、`[data-settings-tab="api|glossary|appearance|update"]`），采用**三层渐进式披露**：

```mermaid
flowchart LR
    subgraph T1["Tier 1: 全局设置中心 (SettingsHubDialog 左侧竖栏)"]
        S1["API 与引擎 (api)\nOCR 引擎与 Token / 模型地址 / AI 问答覆盖"]
        S2["翻译与 Agent (translation)\n模式/公式/上下文/词表/记忆/规则/三大 Agent"]
        S3["渲染与排版 (rendering)\n引擎/模式/字体/字号行距/去字/目录与符号表"]
        S4["词表 (glossary)\n术语库 CRUD 与多格式导入"]
        S5["运行与存储 (runtime)\nRuntime Assets/桌面代理与私网/缓存/并发"]
        S6["外观 (appearance) & 更新 (update)"]
    end

    subgraph T2["Tier 2: 单任务快捷覆写 (按场景精准暴露)"]
        J1["上传弹窗选项 (PageRangeDialog 升级)\n页码 / 词表 / 翻译档位 / 渲染引擎 / 工作流"]
        J2["书架详情翻译 Tab\n与上传弹窗共用配置，补词表/预检/幂等"]
        J3["阶段重试带参弹窗 (retry-stage overrides)\n原地调参重渲染 / 换模型重翻 / 彻底重跑"]
    end

    subgraph T3["Tier 3: 折叠高级区 (默认收起 + 非默认角标 + 一键复位)"]
        A1["OCR 高级: VL-1.8 形变阈值 / MinerU 远程选项"]
        A2["翻译高级: batch_size / classify_batch / 修复档位 / Agent 细分"]
        A3["排版高级: inner_bbox_shrink / compile_workers / compress_dpi"]
    end

    T1 --> T2
    T1 --> T3
```

---

## 3. 专题一：既有断链、伪配置与前后端缺陷清零（P0 止血清单）

在新增任何配置入口前，必须先修复以下 **13 项经源码行号核实的既有缺陷**，否则新旧配置会在持久化、提交或后端校验环节静默失效。

### 3.1 前端与桌面端 P0/P1 断链（8 项）

| 编号 | 严重度 | 源码锚点（`file:line`） | 现状问题与根因 | 明确修复方案 |
| --- | --- | --- | --- | --- |
| **F-P0-1** | **P0** | [rules.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/features/workflow/rules.ts#L13-L36) -> `workflow/controller.ts:419-459` -> [payload.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/features/workflow/payload.ts#L145-L191) | `buildDeveloperConfigWithDefaults()` 只保留 12 键，**静默丢弃 `url`、`temperature`、`topP`、`maxRetries`、`reasoningEffort`、`translationMode`、`contextMode`、`glossaryMode`、`customRulesText` 共 9 项已在 UI 暴露的字段**；首页提交与书架翻译均经过此函数，导致 9 项永远不会发给后端。 | 重构 `buildDeveloperConfigWithDefaults()` 为完整结构化归一化函数，显式保留并校验全部 9 项（以及后续新增的 `memoryMode`、`ruleProfileName`、`translationOptions`、`renderOptions`）；同步修改 `developer-dialog.ts` 的同名遗留逻辑。 |
| **F-P0-2** | **P0** | `credentials/browser.ts:446-505`、`persistence.ts:51-67`、`create-credentials.ts:70,122`、[persisted-config.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/persisted-config.ts#L40-L49)、[storage.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/storage.ts#L157-L162)、[desktop-persistence.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/desktop-persistence.ts#L79-L89) | 桌面端保存凭据与任务选项时：`saveTaskOptions` 未 `await`；`savePayload` 顶层漏传 `model`/`baseUrl`/`url`/`translationOptions`；`loadBrowserStoredConfig` 漏合并这 4 项；`buildRuntimeConfig` 中 `model`/`baseUrl` 不回退 `browserConfig`；随后 `syncBrowserDialogFromCredentialState()` 经 `developerConfigWithDefaults()` 立即把 9 项 UI 值重置为默认。 | 统一四端配置 Schema：在 `storage.ts`、`persisted-config.ts`、`desktop-persistence.ts`、`desktop-config.js` 对齐顶层与子对象字段（含新增 `renderOptions`）；`saveTaskOptions` 改为 `await` 完成落盘后再回填 UI。 |
| **F-P0-3** | **P0** | [model-constants.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/model-constants.ts#L73-L83) vs [control_context.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/llm/shared/control_context.py#L342-L360) | **前后端枚举值失配**：UI `CONTEXT_MODE_OPTIONS` 值为 `needed / none / full`，`GLOSSARY_MODE_OPTIONS` 值为 `matched / all / none`；但 Python 只识别 `context_mode ∈ {needed, all, off}` 与 `glossary_mode ∈ {matched, all, off}`，传入 `none` 或 `full` 会被静默回落默认！ | 前端选项值改为与后端一致的 `needed / all / off` 与 `matched / all / off`；同时在前端归一化器（与 Python 读取层）做旧值兼容迁移（`none → off`、`full → all`），保证老用户已有 localStorage/desktop-config 无损迁移。 |
| **F-P0-4** | **P0** | [rules.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/features/workflow/rules.ts#L1-L11) (`L29`)、[workflow-defaults.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/workflow-defaults.ts#L15) (`L21`) | ① `workers = 0`（UI「自动并发」）被 `positiveInteger(0, 100)` 强改为 **`100`**；② 未保存过任务选项时 `timeoutSeconds` 回落到 `workflow-defaults.ts:21` 的 `1800` 并写进 `translation.timeout_seconds`（保存一次后才变成 `120`）。 | 新增 `nonNegativeInteger()` 允许 `workers === 0` 原样透传（由后端 `resolved_workers()` 自动判定 DeepSeek `1000` / 通用 `4`）；严格拆开 `translationTimeoutSeconds`（默认 `120`）与 `processTimeoutSeconds`（默认 `1800`）。 |
| **F-P1-1** | **P1** | [documents.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/api/documents.ts#L166-L194)、`library/domain/controller.ts:112-119,200`、`workflow/controller.ts:419-426` | 书架详情发起翻译仅发 `{ ocr, translation }`，**漏发 `render` 与 `runtime`**；无术语表选择器、无凭据/余额预检；绕过 `submitJson` 导致**无 `Idempotency-Key` 且无 `409 derived_job_active` 自动切转**；首页 `submit-flow.ts:466` 也未捕获 `409 activeDerivedJobId`。 | `translateDocument()` 改走 `submitJson` 补齐幂等键与 409 自动切转；请求体统一复用完整 `buildJobPayload`（含 `render`/`runtime`）；书架翻译面板补齐术语表选择器与统一预检逻辑。 |
| **F-P1-2** | **P1** | [upload-constants.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/upload-constants.ts#L2-L3)、[backend-env.js](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/src/main/backend-env.js#L34-L35)、`config/provider.rs:65-68` | 前端硬拦 `50 MB / 999 页`；桌面注入废弃变量 `RUST_API_NORMAL_MAX_*`（Rust 0 引用）；后端实际按 Provider 限额（MinerU `200 MB / 600 页`，Paddle `100 MB / 999 页` 且本地大文件自动分片豁免整文件字节上限）。导致 `50–200 MB` PDF 被前端误拒，而 `601–999 页` 选 MinerU 被后端拒。 | 移除桌面废弃环境变量；前端改为从后端能力/Provider 接口读取当前生效限额（兜底按当前选中 Provider 分流提示：Paddle 本地支持大文件自动分片/≤999 页，MinerU ≤200 MB/≤600 页）。 |
| **F-P1-3** | **P1** | [GlossaryEditor.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/glossaries/GlossaryEditor.tsx#L35-L36) (`L64-L81`)、[GlossaryImportPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/glossaries/GlossaryImportPanel.tsx#L8) | ① 术语表编辑器表头顺序为 `备注 \| 语境`，但表格行输入顺序为 `row.context \| row.note`，**两列完全错位**；② `TXT_TEMPLATE` 表头 `备注` 与首行 `ab initio` 之间漏了 `\n`，下载模板首行粘成 6 列。 | 调整 `GlossaryEditor.tsx` 单元格顺序与表头一致（或同步表头与单元格并配组件单测断言）；修复 `TXT_TEMPLATE` 缺失的 `\n`。 |
| **F-P1-4** | **P1** | [workflow-config.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/workflow/workflow-config.ts#L34-L59)、`js/reader/ai/config.ts:42-53`、[desktop-config.js](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/src/main/desktop-config.js#L118-L120) | ① `workflowConstants()` 漏导 `DEFAULT_FONT_UNIFY_MODE`；② 阅读器/主页 AI 问答忽略用户已填的 `developerConfig.url`（完整请求地址）；③ `desktop-config.js` 的 `normalizeOcrProvider` 与前端 `providers.ts:150` 写死仅认 `mineru \| paddle`。 | 补导 `DEFAULT_FONT_UNIFY_MODE`；AI 配置层支持完整 URL（或在 `ai_service` 兼容 `llm_url`）；将 `ocrProvider` 校验放宽为“非空合法标识符，回退默认 `paddle`”，由 `/api/v1/providers/ocr` 决定可选列表。 |

### 3.2 配套后端小缺陷与契约补洞（5 项，确保前端补全后后端不拒单/不失效）

| 编号 | 位置（`file:line`） | 现状问题 | 修复方案 |
| --- | --- | --- | --- |
| **B-P0-1** | [render.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/render.rs#L7-L13) vs [API_SPEC.md](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/API_SPEC.md#L651) | `SOURCE_CLEANUP_STRATEGIES` 重复写了两次 `"pikepdf_text_strip"`，**遗漏了文档与 Python 均支持的 `"typst_fill"`**，前端若暴露该选项会触发 Rust 400。 | 将重复项替换为 `"typst_fill"`，补齐 Rust 单测。 |
| **B-P0-2** | [stage_retry.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/services/jobs/facade/command/stage_retry.rs#L76-L92) | 原地重渲染（`stage="render", create_new_job=false`）应用 `overrides` 后直接执行，**绕过了 `validate_render_options`（含 `translated_pdf_name` 路径穿越检查）与 `validate_client_ocr_options`**。 | 在 `apply_retry_overrides_to_resolved_spec` 后显式执行渲染与安全校验，失败即回滚 `.previous.pdf` 并返回 400。 |
| **B-P0-3** | [client.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/ocr_provider/mineru/client.rs#L83-L108) (`L421-L439`)、[mineru_retry.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/job_runner/ocr_flow/mineru_retry.rs#L38-L45)、[mineru_api.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/mineru/mineru_api.py#L152-L168)、[submission.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/mineru/submission.py#L55-L69)、[job_flow.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/mineru/job_flow.py#L119-L126) | 按 MinerU API v4 文档（[mineru_api/README.md](file:///c:/Users/yusen/Downloads/retain-pdf/doc/reference/mineru_api/README.md#L341-L356)），本地上传端点 `POST /api/v4/file-urls/batch` 原生支持顶层 `enable_formula`/`enable_table`/`language`/`extra_formats` 及文件级 `files[].is_ocr`/`page_ranges`/`data_id`；但当前 Rust 与 Python 仅发送 `files[name, data_id, (page_ranges)]` 和 `model_version`，**导致前端已暴露的 MinerU「文档语言」「禁用公式识别」「禁用表格识别」在本地上传场景下全部静默失效**。 | 扩展 Rust `MineruClient::apply_upload_url` / `build_apply_upload_payload` / `acquire_upload_target_with_retry` 与 Python `apply_upload_url` / `run_local_extract_task` / `run_mineru_to_job_dir`，补传 `enable_formula`（`!disable_formula`）、`enable_table`（`!disable_table`）、`language`、`extra_formats` 及 `files[0].is_ocr`（Python 侧同步补 `files[0].page_ranges`），并补齐 Rust 与 Python 负载构造单测。 |
| **B-P1-1** | `worker_command/stage_specs.rs:195-202`、`services/job_validation.rs:179-183` | ① `domain-prewarm.spec.json` 漏写 `translation.url`，导致自定义 Full URL 用户领域预热走错端点；② `runtime.timeout_seconds <= 0` 在 `book`/`translate`/`render` 未校验，可能导致 worker 无超时挂死。 | `domain-prewarm.spec.json` 透传 `url`（及 `domain_prewarm.py` 消费）；对全部工作流校验 `runtime.timeout_seconds > 0`（或 `<=0` 归一到默认 `1800`）。 |
| **B-P1-2** | `backend/scripts/services/ocr_provider/provider_pipeline.py:118-136,416-455`、`from_ocr_pipeline.py:52-72`、`agent_flow.py:920` | ① `provider.stage.v1` / `book.stage.v1` 遗漏 `active_llm_config_scope` 透传（生产 `book` 走 `translate_only_pipeline.py` 不受影响，但本地/兼容路径不一致）；② `agent_flow.py:920` 将 `options.review` 强转布尔且未读取 `options.split_review`，导致 `translation-agent` 原生的 `"split"`/`"rewrite"`/`"tickets"` 审校模式不可通过 API 指定。 | 若前端开放审校细档，将 `agent_flow.py:920` 扩展支持布尔与枚举字符串并读取 `split_review`；同步对齐 `provider_pipeline.py` 参数透传。 |

---

## 4. 专题二：后端功能与前端缺口全量对照矩阵

按 7 个功能域全量梳理后端已实现能力、当前打通层级、前端现状与补全规划。

> **打通层级图例**：
> - `API全贯通`：Rust 路由/请求体 -> Stage Spec -> Python Worker 全链路已通，仅缺前端与桌面持久化/UI。
> - `API需小补`：后端能力已实现，但需补小型能力探针、校验放行或将现有环境变量升格为 API 请求字段。
> - `桌面环境项`：属于本地进程启动期环境变量（需写 `desktop-config.json` 并提示重启后端生效）。
> - `安全红线/内部项`：明确禁止或无需暴露给前端。

### 4.1 域 A：渲染与排版引擎（当前最大空白区）

| 能力项 | 后端参数 / 环境变量（`file:line`） | 默认值与合法取值 | 打通层级 | 前端现状 | 优先级与推荐 UI 落点 |
| --- | --- | --- | --- | --- | --- |
| **排版引擎切换** | `render.engine`（[render.rs:19](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/render.rs#L19)，[engine_dispatch.py:82](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/workflow/engine_dispatch.py#L82)） | 默认 `"typst"`；可选 `"rpr_fit"`（别名 `"rpr"`） | **API需小补**（桌面需打包引擎或探活） | 0 入口，不发该字段 | **P1**：设置中心「渲染与排版」主卡 + 重渲染覆写弹窗；**前置要求**：先加后端能力探测（是否已装 Node ≥22.8 + `rendering-engine` 依赖），不可用时置灰并显示具体原因而非静默回退 |
| **渲染模式** | `render.render_mode`（[render.rs:21](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/render.rs#L21)） | 后端 `"typst"` / 前端写死 `"auto"`；可选 `auto \| overlay \| typst \| typst_visual \| dual` | API全贯通 | 写死 `"auto"`，书架翻译漏发 | **P1**：设置中心「渲染与排版」下拉（含模式通俗解释：自动判断 / 可编辑文字叠加 / 扫描视觉覆盖 / 双语对照） |
| **目录原位矢量替换** | `RETAIN_TOC_MODE`（`toc_mode.py:8-16`、`executor.py:90-141`） | 默认 `"reflow"`；可选 `"replace"` | **API需小补**（建议升格为 `render.toc_mode`） | 0 入口 | **P1**：设置中心「渲染与排版」开关（默认“重排 reflow”，可切“原位矢量替换 replace”，带说明“保留原书点线与页码”） |
| **论文符号表原位替换** | `RETAIN_SYMBOL_REPLACE`（`symbol_replace.py:6-12`、`executor.py:93-140`） | 默认开启（`true`）；可选关（`false`） | **API需小补**（建议升格为 `render.symbol_replace`） | 0 入口 | **P1**：设置中心「渲染与排版」开关（默认开，支持异常文档时单次关闭） |
| **原文底本清理策略** | `render.source_cleanup_strategy`（[render.rs:45](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/render.rs#L45)） | 默认 `"pikepdf_text_strip"`；可选 `"typst_fill"`（需先修 **B-P0-1**） | **API需小补** | 0 入口，不发该字段 | **P1**：设置中心「渲染与排版」单选（“剥离底本文字（默认，无残留）” vs “Typst 背景遮盖（不改原文流，遇异常 PDF 兜底）”） |
| **中文字体与统一字号策略** | `render.typst_font_family`、`render.font_unify_mode`（[render.rs:25,43](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/render.rs#L25)） | `"Source Han Serif SC"`；`role_min \| off` | API全贯通 | 写死常量，且 `font_unify_mode` 漏导 | **P1**：设置中心「渲染与排版」（字体族预设+自定义输入，注 `rpr_fit` 仅支持思源/Noto 宋体；字号统一策略开关） |
| **正文字号与行距系数** | `render.body_font_size_factor`、`render.body_leading_factor`（[render.rs:31,33](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/render.rs#L31)） | 默认 `0.95` / `1.08`（`>0` 有限浮点） | API全贯通 | 写死常量 | **P1**：设置中心「渲染与排版」+ 原地重渲染覆写弹窗（步进微调 `0.75–1.20` / `0.90–1.40`） |
| **PDF 图像压缩 DPI 与输出文件名** | `render.pdf_compress_dpi`、`render.translated_pdf_name`（[render.rs:27,29](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/render.rs#L27)） | 默认 `0`（不压缩） / `""`（自动命名） | API全贯通 | 写死常量 | **P1**：`pdf_compress_dpi` 放渲染主卡（`0 不压缩 / 150 轻量 / 200 均衡 / 300 高清`）；`translated_pdf_name` 放单任务/重渲染高级选项 |
| **`rpr_fit` 正文字重** | `RETAIN_RPR_PDF_FONT_WEIGHT`（[engine_cli.py:42,238](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/output/rpr/engine_cli.py#L42)） | 默认 `300`（细体）；可选 `400`（常规） | **API需小补**（建议升格为 `render.rpr_font_weight`） | 0 入口 | **P2**：仅在选中 `rpr_fit` 时联动展示字重选择（300 细体 / 400 常规） |
| **编译并发、内框收缩与墨迹缩进** | `render.compile_workers`、`render.inner_bbox_shrink_{x,y}`、`render.inner_bbox_dense_shrink_{x,y}`、`RETAIN_RENDER_PIXMAP_INDENT` | `0`(自动)、`0.0`、`true` | 前 5 项 API全贯通；墨迹缩进仅 env | 写死常量（`compile_workers` 写死 `8`） | **P2**：折叠进「渲染与排版 → 高级微调」抽屉；`compile_workers` 默认改为 `0`（自动）对齐后端 |

### 4.2 域 B：OCR 引擎、PaddleOCR-VL-1.8 V4 参数与动态 Provider

| 能力项 | 后端参数 / 端点（`file:line`） | 默认值与合法取值 | 打通层级 | 前端现状 | 优先级与推荐 UI 落点 |
| --- | --- | --- | --- | --- | --- |
| **动态 OCR Provider 发现（含 `local` 等）** | `GET /api/v1/providers/ocr`（[router.rs:272](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/app/router.rs#L272)）、[ocr_providers.json](file:///c:/Users/yusen/Downloads/retain-pdf/backend/config/ocr_providers.json#L1-L90) | 内置 `paddle` / `mineru` / `local` 及配置新增的 `local_command` / `remote_command` | API全贯通 | 0 封装、0 调用；前端与 `desktop-config.js:119` 写死仅认 `paddle\|mineru` | **P1**：新增 `fetchOcrProviders()`，动态合并内置说明与后端已注册 provider；对 `local` 展示「由服务端环境变量配置（只读状态，不可在网页修改命令）」并允许选中跑任务 |
| **PaddleOCR-VL-1.8 V4 参数与文档级后处理开关** | `ocr.options`: `restructure_pages`、`merge_tables`、`relevel_titles`、`use_seal_recognition`；VL-1.8 专属：`use_layout_deform`、`layout_deform_{conf_thresh,min_roll,min_shear,min_keystone}`、`layout_split_formula`（`paddle_payload.rs:57-70`、`paddle_api.py:179-188`） | VL-1.6 默认前 3 项 `true`；VL-1.8 默认全 `false`（规避 ≥2 页 ~100× 耗时 CPU 后处理模型） | API全贯通 | 0 入口，`buildOcrPayload` 不发 `ocr.options` | **P1**：在 `OcrProviderPanels` 的 Paddle 卡片下新增可折叠「PaddleOCR 高级识别参数」：① 基础勾选：`use_seal_recognition`（印章）、`restructure_pages`/`merge_tables`/`relevel_titles`（**在 VL-1.8 下带显式耗时与跨页并表风险提示**）；② 选 VL-1.8 时联动展开 `use_layout_deform`（形变矫正 + 4 阈值折叠）与 `layout_split_formula`（拆分公式） |
| **Paddle 分片上传策略开关** | `ocr.options.transport = "official_cli"`（关闭自动分片，`ocr_flow/paddle.rs:98-104`） | 缺省走自动分片（>10 页或 >50 MB 按 10 页/50 MB 切分） | API全贯通 | 无说明、无入口；前端上传处反而 50 MB 硬拦 | **P2**：优先修 **F-P1-2** 解除前端 50 MB 误拦；仅在 Paddle 高级折叠区提供“大文件自动分片（默认开启）”说明/开关 |
| **MinerU API v4 扩展选项与本地上传补齐** | `ocr.is_ocr`、`ocr.disable_formula`、`ocr.disable_table`、`ocr.language`、`ocr.extra_formats`、`ocr.no_cache`、`ocr.cache_tolerance`、`ocr.poll_interval`、`ocr.poll_timeout`（[ocr.rs:23-43](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/ocr.rs#L23-L43)） | `false` / `false` / `false` / `"ch"` / `""` / `false` / `900` / `5` / `1800` | **API需小补**（见 **B-P0-3**：`/api/v4/file-urls/batch` 补齐 `enable_formula`/`enable_table`/`language`/`is_ocr`/`extra_formats`；仅 `no_cache`/`cache_tolerance` 属远程 URL 专属） | `disable_formula`/`disable_table`/`language` 已在 UI 但当前本地上传漏传；`is_ocr`/`poll_*`/`extra_formats` 无入口 | **P0 补传 + P1 UI**：Phase 0 先按 **B-P0-3** 打通本地上传透传，让既有 UI 选项真实生效；Phase 2 在 MinerU 高级折叠区补齐 `is_ocr`（强制 OCR）、`poll_interval`/`poll_timeout` 与 `extra_formats`，并明确标注仅远程 URL 适用的缓存参数 |
| **扫描件行间公式编号小模型 (`ocr_crop`)** | `RETAINPDF_FORMULA_NUMBER_OCR`（默认开，`formula_number_ocr.py:35,287`），强依赖 `retainpdf-core[scan-ocr]` | 默认开（缺依赖静默跳过） | **API需小补**（增能力探针 + 可选 `ocr.options` 透传） | 0 入口、无依赖状态显示 | **P2**：在能力探针返回 `scan_ocr_installed` 状态，在 OCR 高级区展示「扫描件公式编号识别（已就绪/未安装可选组件）」与开关 |

### 4.3 域 C：翻译策略、规则模板与三大独立 Agent 包

| 能力项 | 后端参数 / 环境变量（`file:line`） | 默认值与合法取值 | 打通层级 | 前端现状 | 优先级与推荐 UI 落点 |
| --- | --- | --- | --- | --- | --- |
| **翻译模式补齐 `precise` 档位** | `translation.mode`（`policy/config.py:100,149,180`） | 默认 `"sci"`；可选 `"sci" \| "fast" \| "precise"` | API全贯通 | UI 仅有 `sci` / `fast`，漏了 `precise`（且当前被 `rules.ts` 吞掉） | **P0/P1**：修复 `rules.ts` 后在 `TRANSLATION_MODE_OPTIONS` 补齐 `precise` |
| **术语记忆注入策略 (`memory_mode`)** | `translation.memory_mode`（[translation.rs:58](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/translation.rs#L58)、[control_context.py:356-360](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/llm/shared/control_context.py#L356-L360)） | 默认 `"matched"`；可选 `"matched" \| "broad" \| "off"` | API全贯通 | 0 入口（UI 只有 `contextMode` 与 `glossaryMode`） | **P1**：与修正后的 `contextMode`、`glossaryMode` 并列放入「翻译与 Agent」面板 |
| **专业规则模板 (`rule_profile_name`)** | `translation.rule_profile_name`（`rule_profiles.py:8-14,33-68`） | 默认 `"general_sci"`；可选 `general_sci`（通用科技）、`computational_chemistry`（计算化学）、`software_manual`（软件手册） | API全贯通 | 写死 `"general_sci"` | **P1**：翻译策略卡片下拉选择，紧邻 `custom_rules_text` |
| **跳过标题翻译 (`skip_title_translation`)** | `translation.skip_title_translation`（[translation.rs:30](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/translation.rs#L30)） | 默认 `false` | API全贯通 | [dialog-values.ts:218](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/features/credentials/dialog-values.ts#L218) 写死 `translateTitles: true` | **P1**：翻译策略卡片勾选框“保留原文章节/文档标题不译” |
| **翻译引擎切换：`translation-agent` 编辑部流水线** | `translation.options`: `engine` (`classic\|agent`)、`agent_structure` (`section\|page`)、`read_first` (bool)、`review` (bool)（`execution_runner.py:67-70`、`agent_flow.py:848-920`） | 默认 `classic`；选 `agent` 时默认 `section` / `read_first=true` / `review=true` | API全贯通（`split_review` 需补 **B-P1-2**） | 0 入口，`payload.ts` 不发 `translation.options` | **P1**：在「翻译与 Agent」新增独立「多轮 Agent 精翻（实验性）」卡片，提供 `classic` vs `agent` 切换及子项；**显式标注“全串行执行，Token 与耗时约 2–4 倍，适合人文/长书精译，支持断点续跑”** |
| **表格专项 Agent (`table-agent`)** | `translation.options.tables`（`execution_runner.py:120`） | 默认 `"off"`；可选 `"agent"` | API全贯通 | 0 入口 | **P1**：同卡勾选“启用表格专项精翻 Agent（适合复杂跨行/多列表格，逐表串行）” |
| **目录与符号表专项 Agent (`toc-agent`)** | `translation.options.toc` (`off\|agent`)、`translation.options.toc_context` (`off\|rules\|model`)（`execution_plan.py:77`、`toc_stage.py:18-19,89-91`） | 默认 `off` / `off` | API全贯通 | 0 入口 | **P1**：同卡勾选“启用目录与符号表专项 Agent” + 上下文辅助下拉（选 `model` 时明确提示“需配置支持视觉输入的多模态模型”，并提示与「渲染→目录/符号表原位替换」协同最佳） |
| **译后质量修复档位** | `RETAIN_TRANSLATION_REPAIR_PROFILE`（`phases/repair.py:27,388-417`） | 默认 `"fast"`；可选 `"quality"`（开启乱码重建与更高修复预算） | **API需小补**（建议支持 `translation.options.repair_profile`） | 0 入口 | **P1**：翻译策略卡片二选一：“译后修复：标准快速 (`fast`) / 深度修复 (`quality`)” |
| **批大小、分类批大小与任务级临时术语** | `translation.batch_size`、`translation.classify_batch_size`、`translation.glossary_entries`（[translation.rs:32,48,84](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/translation.rs#L32)） | `8` / `12` / `[]` | API全贯通 | 写死常量 / `[]` | **P2**：`batch_size`/`classify_batch_size` 放翻译高级折叠区；单任务临时术语可作为 P2 进阶项（已有全局术语库满足 90% 场景） |
| **工作流切换（仅翻译 / 复用已有任务仅渲染）** | `workflow`: `book \| translate \| render` + `source.artifact_job_id`（`models/common.rs:33-46`） | 默认 `"book"` | API全贯通 | `<developer-settings-dialog>` 为空壳，UI 固定 `"book"` | **P2**：不在普通上传弹窗增加复杂度；`workflow=render` 通过「阶段重试/原地调参重渲染」自然满足；在上传高级折叠提供可选“仅翻译（暂不渲染 PDF）”勾选项（`workflow=translate`） |

### 4.4 域 D：阶段控制、诊断可视化与产物导出闭环

| 能力项 | 后端接口 / 字段（`file:line`） | 打通层级 | 前端现状与割裂点 | 优先级与推荐 UI 落点 |
| --- | --- | --- | --- | --- |
| **阶段重试带参数覆盖 + 原地重渲染** | `POST /api/v1/jobs/:id/retry-stage`（`RetryStageRequest`: `stage`, `create_new_job=false`, `force_full_reprocess`, `overrides.{ocr,translation,render,runtime}`，[stage_retry.rs:54-131](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/services/jobs/facade/command/stage_retry.rs#L54-L131)） | **API需小补**（先修 **B-P0-2** 校验旁路） | 前端仅发 `{stage, force_full_reprocess}`，**完全未用 `overrides` 与 `create_new_job=false`**；且 `StatusCardMain` 缺少「彻底重跑」按钮 | **P1（高价值工作流）**：① 重试渲染时弹出轻量「调整排版参数并重渲染」弹窗（支持改引擎/模式/字号行距/去字策略/目录替换，默认 `create_new_job=false` 原地重渲染并自动保留 `.previous.pdf` 备份）；② 重试翻译时支持选“应用当前最新模型/提示词/词表/Agent 设置”；③ `StatusCardMain` 补齐「彻底重跑」 |
| **渲染诊断信息可视化 (`render_diagnostics`)** | `GET /api/v1/jobs/:id/diagnostics` 返回 `render_diagnostics`（含 `typst_cover_fallback_pages/items`、`render_engine.fallback_reason`、目录/符号表替换统计，[API_SPEC.md:554-556](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/API_SPEC.md#L554-L556)） | API全贯通 | `StatusDetailDialog`（`snapshot.ts:115-147`）与 `pages/detail`（`failure.ts:39-49`）**均未读取展示** | **P1**：在 `StatusDetailDialog` 概览/高级诊断与 `pages/detail` 增设「渲染诊断」卡片，清晰呈现实际生效引擎、回退原因、Typst 兜底页码与未译块数 |
| **产物下载与导出中心统一** | `GET /api/v1/jobs/:id/pdf/side-by-side`、`/download`（整包 ZIP）、`/artifacts-manifest`、`/normalized-document`、`/normalization-report`（[router.rs:228-269](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/app/router.rs#L228-L269)） | API全贯通 | ① 双栏对照 PDF 仅在阅读器 `ReaderFab` 硬拼 URL 下载，主页/书架/详情无入口；② 整包 `/download` 有解析无按钮；③ `StatusDetailDialog` 缺产物清单；④ [BookDetailMoreTab.tsx:9-21](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/library/detail/tabs/BookDetailMoreTab.tsx#L9-L21) 仍为「更多能力即将接入」占位块 | **P1**：① 在 `js/api/jobs-artifacts.ts` 补齐 `side-by-side` / `bundle` / `normalized-document` 规范封装；② 用「导出与产物」面板替换 `BookDetailMoreTab` 占位块（一键导出译文 PDF / 对照 PDF / 双语 Markdown ZIP / 整包 ZIP / 归一化 JSON）；③ `StatusDetailDialog` 补产物清单表；④ 补齐 `StatusCardEmbedded` 的结果操作区 |
| **独立详情页 (`pages/detail`) 能力对齐** | `/api/v1/jobs/:id/translation/{diagnostics,items,items/:item_id,items/:item_id/replay}`、`stage-actions`、`retry-stage` | API全贯通 | 仅主页弹窗 `StatusDetailDialog` 接入了翻译调试、单条 replay 与阶段重试；独立 `pages/detail` 页全部缺失 | **P2**：复用共享呈现逻辑，为 `pages/detail` 补齐阶段重试与翻译调试 Tab（遵循 `pages/detail/external.ts` 边界） |

### 4.5 域 E：运行时资产、桌面运行环境与缓存/网络管理

| 能力项 | 后端接口 / 环境变量（`file:line`） | 默认值与行为 | 打通层级 | 前端现状 | 优先级与推荐 UI 落点 |
| --- | --- | --- | --- | --- | --- |
| **运行时资产状态与按需下载** | `GET /api/v1/runtime-assets`、`POST /api/v1/runtime-assets/download`（[runtime_assets.rs:9-31](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/routes/runtime_assets.rs#L9-L31)）、`RETAIN_PDF_RUNTIME_ASSETS=download` | 返回思源宋体 2.003R 与 Typst 0.15.1 就绪态（`bundled/ready/missing/downloading/failed`）及 `downloads_enabled` | API全贯通 | 0 封装、0 UI | **P2**：新增 `js/api/runtime-assets.ts`；在设置中心「运行与存储」Tab 展示字体与 Typst 状态卡片，若缺失且开启下载则显示下载进度与重试按钮 |
| **后端能力自检接口（建议新增）** | 建议新增 `GET /api/v1/capabilities`（或扩展 `/health` 返回） | 返回：`rpr_fit` 可用性+缺失原因、`scan_ocr` 是否安装、各 OCR Provider 当前字节/页数限额、`runtime_assets` 摘要 | **需后端轻量新增（~80 行 Rust）** | 无 | **P1（强烈建议）**：根治前端硬编码 50MB 限额与 `rpr_fit`/`ocr_crop` 盲选静默回退问题 |
| **桌面端网络与本地/私网端点支持** | `PDF_TRANSLATOR_TRUST_ENV_PROXY`（桌面硬编码 `"1"`）、`PDF_TRANSLATOR_DEEPSEEK_STREAM`（默认关）、`RUST_API_ALLOW_PRIVATE_PROVIDER_URLS`（默认 `false`） | 桌面端允许配置是否走系统代理、是否启用流式防长超时、是否允许连接本机 Ollama / 内网 PaddleOCR | **桌面环境项**（写 `desktop-config.json` -> `backend-env.js`，仅桌面模式可见） | 0 UI；桌面用户连本机 Ollama 探活被 SSRF 拦 | **P2**：设置中心「运行与存储」（仅 `isDesktopMode()` 渲染）提供开关，改后提示“重启本地服务生效”并提供一键重启后端按钮 |
| **缓存清理周期与并发任务数** | `RUST_API_DERIVED_CACHE_RETENTION_DAYS`（默认 `0` 关闭）、`RETAIN_TRANSLATION_UNIT_CACHE_TTL_DAYS`（90）、`RETAIN_DOMAIN_CONTEXT_CACHE_TTL_DAYS`（90）、`RETAIN_AGENT_REQUEST_CACHE_TTL_DAYS`（90）、`RUST_API_MAX_RUNNING_JOBS`（4） | 控制磁盘占用与同时运行任务上限 | **桌面环境项** | 0 UI；渲染预热缓存永不自动清理 | **P2**：设置中心「运行与存储」提供缓存保留天数下拉（30/90/永久）+ 渲染中间缓存清理天数（默认建议 7/14 天）+ 最大并发任务数（1–8） |

### 4.6 域 F：阅读器、服务端收藏与 AI 问答

| 能力项 | 后端接口 / 配置（`file:line`） | 打通层级 | 前端现状 | 优先级与推荐 UI 落点 |
| --- | --- | --- | --- | --- |
| **新阅读器服务端收藏 CRUD 闭环** | `POST/GET /api/v1/favorites`、`PATCH/DELETE /api/v1/favorites/:id`（[router.rs:114-120](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/app/router.rs#L114-L120)） | API全贯通 | 新 `react-pdf` 阅读器批注仅写 `localStorage`，不写服务端收藏；`FavoritesView` 与 `ReaderFavoritesPanel` 均只读，且 `js/api/favorites.ts` 缺 `patchFavorite` | **P2**：补齐 `patchFavorite()`；在 `ReaderSelectionToolbar` 新增「加入收藏/摘录」直连后端，并在 `FavoritesView` 与 `ReaderFavoritesPanel` 支持编辑备注与删除 |
| **AI 问答独立模型配置与高级控制** | `POST /api/v1/ai/ask`（[app.py:23-47](file:///c:/Users/yusen/Downloads/retain-pdf/backend/ai_service/retainpdf_ai/app.py#L23-L47)：`llm_api_key`/`llm_base_url`/`llm_model`/`force_compress`）+ `config.py:55-59`（`max_tool_rounds`/`memory_window_turns`/`memory_compress_after_turns`） | **API需小补**（`AskInput` 补 `llm_url` 支持 Full URL） | AI 问答强绑定翻译模型且忽略 `developerConfig.url`；无独立模型开关与手动压缩记忆入口 | **P2**：在「API 与引擎」底部提供折叠区“阅读 AI 问答独立模型（默认复用翻译模型）”；在长会话顶栏提供「压缩历史记忆」动作（触发 `force_compress=true`） |
| **死代码与冗余接口清理** | `POST /api/v1/jobs/:id/reader/ai/chat`（`reader.ts:42` 前端 0 调用）、`GET /api/v1/jobs/:id/reader/metadata`（新引擎每次拉取却丢弃返回值，`use-reader-session.ts:262`） | 已有更优替代（`retainpdf_ai` 与 `react-pdf`） | 浪费一次启动请求 / 留存死封装 | **P2**：新阅读器会话初始化跳过无用的 `fetchReaderMetadata`；标记或清理前端死封装 `fetchReaderAiChat` |

### 4.7 域 G：明确不暴露 / 暂不接入边界清单（红线与克制原则）

| 分类 | 具体项 | 原因与源码依据 |
| --- | --- | --- |
| **严禁前端放开（安全红线）** | `ocr.options.command`、`ocr.options.raw_provider`、`RETAIN_LOCAL_OCR_COMMAND`、`RUST_API_OCR_PROVIDER_CONFIG`、`RUST_API_KEYS`、`RUST_API_BIND_HOST`、`RUST_API_DATA_ROOT`、`RUST_API_SCRIPTS_DIR`、服务器部署下的 `RUST_API_ALLOW_PRIVATE_PROVIDER_URLS` | 任意命令执行（RCE）、路径穿越或 SSRF 风险；Rust 已通过 `server_owned_ocr_option_keys` 强制拒绝客户端传入（`provider_config.rs:82-99`、`job_validation.rs:187-206`）。 |
| **保持后端内部调优（防 UI 爆炸）** | `RUST_API_MINERU_*`（14 项底层超时/重试）、`RUST_API_PADDLE_*`（6 项）、`RETAIN_TRANSLATION_HTTP_POOL_*`、`RETAIN_TRANSLATION_TAIL_RETRY_*`、`RETAIN_TRANSLATION_PREFIX_CACHE_WARMUP`、`RETAIN_BBOX_TEXT_STRIP_*`、`RETAIN_TYPST_OVERLAY_CHUNK_*`（≥2000 页已自动分块）、`RETAIN_RENDER_TYPOGRAPHY_MEMORY_*`、`RETAIN_RENDER_TYPST_LLM_REPAIR`、`RETAINPDF_RENDER_NO_CACHE`、`developer_mode`（无消费者遗留字段） | 属工程稳定性与底层并发调优参数，普通用户无合理调参依据，改错反而易引发 OOM、限流或超时。 |
| **暂不优先（低频/已有替代）** | 独立 `/api/v1/ocr/jobs` 全套管理页、远程 `source_url` 下载翻译入口、`POST /api/v1/translate/bundle`（simple port）、`POST /api/v1/assets` 独立图床、批量删除改走 `POST /api/v1/library/books/delete` | 个人 PDF 翻译与阅读主场景均为本地 PDF 进书架；独立 OCR 与远程 URL 更适合 MCP/脚本自动化调用（已由 `mcp/` 覆盖）。 |

---

## 5. 关键数据结构与配置持久层统一设计

当前混乱的根源在于前端同时存在 `browserConfig`、`developerConfig`、`runtimeConfig` 与桌面端 `desktop-config.json` **四套不对称白名单**。建议统一收敛为清晰的分区模型（向后兼容既有本地存储与 `desktop-config.json`）：

```ts
// 目标持久配置逻辑分组（向后兼容旧键自动迁移）
export interface UnifiedUserConfig {
  // 1. 凭据与端点（browserConfig / desktop-config 顶层）
  ocrProvider: string;                              // 不再写死 paddle|mineru，由后端 /providers/ocr 校验
  paddleToken: string;
  mineruToken: string;
  ocrOptions: Record<string, Record<string, string | number | boolean>>; // 支持 Paddle V4 浮点阈值与布尔开关
  modelApiKey: string;
  model: string;
  baseUrl: string;
  url: string;

  // 2. 翻译与 Agent 配置（写入 translationOptions / developerConfig，不再被 rules.ts 吞掉）
  translationConfig: {
    mode: "sci" | "fast" | "precise";
    mathMode: "direct_typst" | "placeholder";
    ruleProfileName: "general_sci" | "computational_chemistry" | "software_manual";
    skipTitleTranslation: boolean;
    customRulesText: string;
    contextMode: "needed" | "all" | "off";          // 迁移旧值 none->off, full->all
    glossaryMode: "matched" | "all" | "off";        // 迁移旧值 none->off
    memoryMode: "matched" | "broad" | "off";
    temperature: number;                            // 默认 0.2
    topP: number;                                   // 默认 1.0
    timeoutSeconds: number;                         // 单次请求超时，默认 120（与进程墙 1800 解耦）
    maxRetries: number;                             // 默认 2
    reasoningEffort: "auto" | "disabled" | "low" | "medium" | "high";
    workers: number;                                // 允许 0（自动并发），严禁强改 100
    batchSize: number;                              // 默认 8
    classifyBatchSize: number;                      // 默认 12
    options: {
      engine?: "classic" | "agent";
      agent_structure?: "section" | "page";
      read_first?: boolean;
      review?: boolean;
      tables?: "off" | "agent";
      toc?: "off" | "agent";
      toc_context?: "off" | "rules" | "model";
      repair_profile?: "fast" | "quality";
    };
  };

  // 3. 渲染与排版配置（全新补齐四端持久化！）
  renderConfig: {
    engine: "typst" | "rpr_fit";                    // 默认 typst
    renderMode: "auto" | "overlay" | "typst" | "typst_visual" | "dual";
    sourceCleanupStrategy: "pikepdf_text_strip" | "typst_fill";
    typstFontFamily: string;                        // 默认 "Source Han Serif SC"
    fontUnifyMode: "role_min" | "off";              // 默认 "role_min"
    bodyFontSizeFactor: number;                     // 默认 0.95
    bodyLeadingFactor: number;                      // 默认 1.08
    pdfCompressDpi: number;                         // 默认 0
    compileWorkers: number;                         // 默认 0（自动）
    tocMode: "reflow" | "replace";                  // 后端升级 API 字段后透传
    symbolReplace: boolean;                         // 默认 true
    rprFontWeight: 300 | 400;                       // 默认 300
    innerBboxShrinkX: number;                       // 默认 0
    innerBboxShrinkY: number;                       // 默认 0
    innerBboxDenseShrinkX: number;                  // 默认 0
    innerBboxDenseShrinkY: number;                  // 默认 0
  };

  // 4. AI 问答独立覆盖（可选，留空复用翻译模型）
  aiAskConfig?: {
    useSeparateModel: boolean;
    model?: string;
    baseUrl?: string;
    url?: string;
    apiKey?: string;
  };

  // 5. 仅桌面端进程环境配置（写入 desktop-config.json，重启后端生效）
  desktopRuntimeConfig?: {
    trustEnvProxy: boolean;                         // 默认 true
    deepseekStream: boolean;                        // 默认 false
    allowPrivateProviderUrls: boolean;              // 默认 false
    maxRunningJobs: number;                         // 默认 4
    derivedCacheRetentionDays: number;              // 默认 0（可选 7/14/30）
    translationCacheTtlDays: number;                // 默认 90
  };
}
```

---

## 6. 分阶段可执行实施计划（Phase 0 – Phase 3）

每个阶段均拆分为**可独立提交、独立验收、可随时回滚**的批次，且明确遵守本仓架构门禁与 Windows-only 发布红线。

### Phase 0：P0 止血与伪配置清零（预计 1–2 天，最高优先）

**目标**：不新增复杂 UI，先把现有已经暴露但失效的参数、枚举、持久化与后端小缺口全部修通。

- **改动范围**：
  1. **前端核心链路**：
     - [rules.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/features/workflow/rules.ts)：保留全部 9 项翻译参数；`workers` 改用非负整数允许 `0`；拆分单次请求超时（120s）与进程墙超时（1800s）。
     - [model-constants.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/model-constants.ts)：修正 `CONTEXT_MODE_OPTIONS`（`needed/all/off`）与 `GLOSSARY_MODE_OPTIONS`（`matched/all/off`），补旧值兼容映射；补齐 `TRANSLATION_MODE_OPTIONS` 的 `precise`。
     - [storage.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/storage.ts)、[persisted-config.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/persisted-config.ts)、[desktop-persistence.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/desktop-persistence.ts)、`credentials/browser.ts`、`create-credentials.ts`：统一持久化字段并 `await` 落盘，消除桌面保存回刷。
     - [workflow-config.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/workflow/workflow-config.ts)：补导 `DEFAULT_FONT_UNIFY_MODE`。
     - [documents.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/api/documents.ts)、`library/domain/controller.ts`、`submit-flow.ts`：书架详情翻译改走 `submitJson`（补 `Idempotency-Key` 与 `409 derived_job_active` 切转），补发完整 `render`/`runtime`，书架翻译面板补词表选择。
     - [GlossaryEditor.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/glossaries/GlossaryEditor.tsx) & [GlossaryImportPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/glossaries/GlossaryImportPanel.tsx)：修「备注/语境」列错位与 `TXT_TEMPLATE` 缺 `\n`。
     - `js/reader/ai/config.ts`：补齐 Full URL 处理。
  2. **桌面端**：
     - [desktop-config.js](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/src/main/desktop-config.js)：支持保留 `renderConfig`、动态 `ocrProvider` 与完整翻译参数。
     - [backend-env.js](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/src/main/backend-env.js)：清理无消费者的 `RUST_API_NORMAL_MAX_*`。
  3. **后端 5 处小补洞**：
     - [render.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/models/input/render.rs)：`SOURCE_CLEANUP_STRATEGIES` 补入 `"typst_fill"`。
     - [stage_retry.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/services/jobs/facade/command/stage_retry.rs)：原地重渲染补 `validate_render_options` 与 `validate_client_ocr_options`。
     - [client.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/ocr_provider/mineru/client.rs)、[mineru_retry.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/job_runner/ocr_flow/mineru_retry.rs)、[mineru_api.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/mineru/mineru_api.py)、[submission.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/mineru/submission.py)、[job_flow.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/mineru/job_flow.py)（**B-P0-3**）：补齐 MinerU `/api/v4/file-urls/batch` 本地上传请求体中的 `enable_formula`、`enable_table`、`language`、`extra_formats` 与 `files[0].is_ocr`（Python 同步补 `files[0].page_ranges`）。
     - `worker_command/stage_specs.rs` & `job_validation.rs`：`domain-prewarm.spec.json` 透传 `url`；校验 `runtime.timeout_seconds > 0`。
- **验收标准**：
  - 新增前端单元测试验证：设置 `url`/`temperature`/`topP`/`maxRetries`/`reasoningEffort`/`mode`/`contextMode=off`/`glossaryMode=off`/`customRulesText`/`workers=0` 后，Web 与 Desktop 往返持久化不丢失，`POST /api/v1/jobs` 与 `POST /api/v1/documents/{id}/translate` 均准确发出对应 JSON；
  - 新增 Rust 与 Python 单元测试验证：MinerU `/api/v4/file-urls/batch` 本地上传请求体完整携带 `enable_formula`、`enable_table`、`language`、`extra_formats` 与 `files[0].is_ocr`；
  - 跑通 `frontend` (`typecheck`/`build`/`test`)、`desktop` (`test`/`verify-frontend-sync`)、`rust_api` (`cargo test`/`check_architecture.py`)、`python-tests`（MinerU 相关单测）。

### Phase 1：核心配置中心补全——渲染排版、翻译/Agent 与带参重渲染（预计 3–4 天）

**目标**：让用户在前端无门槛用上后端全部核心翻译与排版能力，并打通“译后免重翻调参重渲染”高频闭环。

- **后端轻量前置改动**：
  1. 在 `RenderInput`、`stage_specs.rs`、`stage_specs.py` 与渲染入口中将 `toc_mode`（`reflow|replace`）、`symbol_replace`（`bool`）、`rpr_font_weight`（`300|400`）升格为可选 API 请求字段（缺省时仍向下兼容原环境变量 `RETAIN_TOC_MODE` / `RETAIN_SYMBOL_REPLACE` / `RETAIN_RPR_PDF_FONT_WEIGHT`）。
  2. 在 `translation/workflow/phases/repair.py` 支持从 `translation.options.repair_profile` 读取 `fast|quality`（缺省兼容 `RETAIN_TRANSLATION_REPAIR_PROFILE`）。
  3. 新增轻量只读探针 `GET /api/v1/capabilities`（返回 `rpr_fit` 就绪态与缺失原因、`scan_ocr` 是否安装、各 OCR Provider 当前大小/页数上限与分片能力、`runtime_assets` 就绪摘要）。
- **前端与桌面端改动**：
  1. **设置中心扩展（严守现有 DOM 测试契约）**：
     - 保留原有 4 个 Tab 的 `data-settings-tab="api|glossary|appearance|update"` 与 DOM ID；新增独立 Tab `translation`（翻译与 Agent）与 `rendering`（渲染与排版），或在 `CredentialsWorkbench` 内升级分组结构，并在 `SettingsHubDialog.tsx` 挂载对应面板（经 `home/composition/external.ts` 接入）。
     - **渲染与排版面板 (`RenderOptionsPanel.tsx`)**：主区暴露引擎切换（联动 `/capabilities` 显示 `rpr_fit` 可用性或回退提示）、渲染模式、底本去字策略（`pikepdf_text_strip`/`typst_fill`）、字体族与字号统一策略、目录原位替换、符号表原位替换、正文字号/行距系数、PDF 压缩 DPI；折叠高级区放 `compile_workers`（默认 0 自动）、4 项 `inner_bbox_shrink_*`、`rpr_font_weight`；附一键恢复默认。
     - **翻译与 Agent 面板**：补齐 `memory_mode`、`rule_profile_name`、`skip_title_translation`、`repair_profile`；新增「多轮 Agent 精翻」折叠/独立卡，支持 `translation-agent`（`engine`/`agent_structure`/`read_first`/`review`）、`table-agent`（`tables`）、`toc-agent`（`toc`/`toc_context`），并给出清晰成本/耗时与多模态模型前提提示。
  2. **任务级与阶段重试带参覆盖**：
     - 上传弹窗 `PageRangeDialog` 升级为「单次任务选项」，支持覆盖词表、翻译模式、渲染引擎、可选“仅翻译不渲染（`workflow=translate`）”。
     - 阶段重试接入 `POST /api/v1/jobs/:id/retry-stage` 的 `overrides`：点击「重试渲染」可选“按原参数重跑”或“调整渲染参数并原地重渲染（`create_new_job=false`）”；点击「重试翻译」可选“使用当前最新设置/词表重翻”；在 `StatusCardMain` 补齐「彻底重跑」入口。
  3. **桌面打包 `rpr_fit` 决策分叉点（实施前需确认）**：
     - 方案 A（推荐先落地）：前端先接 `/api/v1/capabilities`，开发环境或本机装有 Node ≥22.8 时可直选 `rpr_fit`，普通安装包用户看到清晰提示（缺 Node ≥22.8 / 未内置引擎），不增加 Windows 安装包体积；
     - 方案 B（后续版本按需）：升级 Electron 至 ≥35（内置 Node 22+）并在 `desktop/scripts/prepare-app.mjs` 打包 `backend/rendering-engine`（需评估约 30–50 MB 安装包增量）。
- **验收标准**：
  - 渲染全参数、`translation.options` 三大 Agent、带参原地重渲染端到端单测与组件测试全绿；
  - `npm --prefix frontend run build`（含 Tailwind v4 样式重编，禁止模板拼接动态类名）+ `npm --prefix frontend run visual:check` + `npm --prefix desktop run verify-frontend-sync` 全部通过；
  - `backend/rust_api/scripts/check_architecture.py` 与 `check_pipeline_architecture.py` 0 违例。

### Phase 2：OCR 进阶能力、诊断可视化与产物导出闭环（预计 2–3 天）

**目标**：打通动态 OCR Provider 与 PaddleOCR-VL-1.8 V4 参数，补齐渲染诊断与全站导出/调试体验割裂。

- **改动范围**：
  1. **动态 OCR Provider 与 Paddle VL-1.8 V4 面板**：
     - `js/api/providers.ts` 新增 `fetchOcrProviders()` 对接 `GET /api/v1/providers/ocr`；`OcrProviderPanels.tsx` 合并静态 UI 元数据与后端动态列表，支持选中 `local` 等服务端预配置命令式 provider（只读展示状态，绝不渲染 `command`/`raw_provider` 输入框）。
     - 升级 `ocrOptions` 类型支持 `string | number | boolean`；Paddle 面板新增折叠「V4 识别与后处理参数」：`use_seal_recognition`、`restructure_pages`、`merge_tables`、`relevel_titles`（VL-1.8 开启时显式警告 ≥2 页 ~100× 耗时与跨页合表风险），选 `PaddleOCR-VL-1.8` 时联动展示 `use_layout_deform`（及 4 项阈值高级折叠）与 `layout_split_formula`；`buildOcrPayload` 将非默认键值组装进 `ocr.options` 发送。
     - MinerU 面板高级折叠区开放 `is_ocr`（强制 OCR）、`poll_interval`/`poll_timeout` 与 `extra_formats`（经 Phase 0 **B-P0-3** 已全量打通本地上传 `/api/v4/file-urls/batch`），并标注 `no_cache`/`cache_tolerance` 仅远程 URL 生效。
     - 依据 `/api/v1/capabilities` 动态替换前端写死的 50 MB / 999 页限制提示与前端拦截阈值。
  2. **渲染诊断与产物导出闭环**：
     - `StatusDetailDialog` 与 `pages/detail` 均接入 `diagnostics.render_diagnostics` 展示卡片（生效引擎、回退原因、Typst 兜底页列表、目录/符号表替换计数）。
     - `js/api/jobs-artifacts.ts` 补全 `side-by-side`、`bundle` (`/download`)、`normalized-document`、`normalization-report` 规范封装。
     - 替换 `BookDetailMoreTab.tsx` 占位块为「导出与产物」面板；补齐 `StatusDetailDialog` 产物清单展示与 `StatusCardEmbedded` 的结果操作区；为 `pages/detail` 补齐阶段重试与 `TranslationDebugTab`（含单条 `replay`）。
- **验收标准**：
  - 校验 Paddle VL-1.8 V4 选项透传到 Rust `paddle_payload.rs` 与 `provider.spec.json` 的契约单测；
  - 校验选 `local` provider 时前端不会发送 `ocr.options.command` / `raw_provider`（安全红线回归）；
  - 全量前端、桌面、Rust、Python 门禁测试通过。

### Phase 3：运行环境治理、桌面设置、服务端收藏与 AI 问答补齐（预计 2–3 天）

**目标**：补全运行时资产可视化、桌面单机网络/缓存治理、阅读器收藏持久化与 AI 问答独立配置。

- **改动范围**：
  1. **运行时资产与桌面运行设置（设置中心新增「运行与存储」Tab）**：
     - 新增 `js/api/runtime-assets.ts` 对接 `GET /api/v1/runtime-assets` 与 `POST /api/v1/runtime-assets/download`，展示字体与 Typst 来源、版本、就绪状态与下载/重试按钮。
     - 仅在 `isDesktopMode()` 下显示「桌面本地运行环境」区：系统代理开关（`PDF_TRANSLATOR_TRUST_ENV_PROXY`）、LLM 流式开关（`PDF_TRANSLATOR_DEEPSEEK_STREAM`）、允许连接本地/局域网私网端点（`RUST_API_ALLOW_PRIVATE_PROVIDER_URLS`）、最大并发任务数（`RUST_API_MAX_RUNNING_JOBS`）、渲染缓存与翻译缓存保留天数（`RUST_API_DERIVED_CACHE_RETENTION_DAYS` / `RETAIN_*_CACHE_TTL_DAYS`）；配套 Electron IPC「重启本地后端服务」使配置即时生效。
  2. **阅读器服务端收藏闭环**：
     - `js/api/favorites.ts` 新增 `patchFavorite()`；新 `react-pdf` 阅读器 `ReaderSelectionToolbar` 新增「收藏摘录」直接写入服务端；`FavoritesView` 与 `ReaderFavoritesPanel` 补齐备注编辑与删除交互。
  3. **AI 问答独立模型与清理**：
     - `backend/ai_service/retainpdf_ai/app.py` 补支持 `llm_url`（完整请求地址），前端设置支持「AI 问答独立模型覆盖（默认复用翻译模型）」；在长会话区提供「压缩历史记忆」（`force_compress=true`）按钮。
     - 清理新阅读器中无用的 `fetchReaderMetadata` 请求与 0 调用的 `fetchReaderAiChat` 封装。
- **验收标准**：
  - 桌面主进程单测覆盖 `desktop-config.js` + `backend-env.js` 新增环境变量注入与默认值回退；
  - 阅读器收藏 CRUD 与 AI 问答独立配置单测通过；
  - 实机启动 Windows 桌面端核验设置保存、重启生效、导出下载与视觉布局。

---

## 7. 架构红线、风险控制与验证基线

### 7.1 必须严格遵守的工程红线

1. **前端模块边界门禁**（`frontend/tests/architecture-boundaries.test.mjs`）：
   - `pages/home/features/**`、`pages/detail/**`、`pages/reader/**` 严禁直接 `import` `src/js/*`，必须统一经各自 `external.ts` 网关导出；
   - 阅读器新功能仅落 `pages/reader/{hooks,pdf,annotations,components/react-pdf}/`，严禁写入 `legacy/`；
   - Tailwind v4 严禁使用 `` `prefix-${var}` `` 模板拼接动态类名，改样式后必须执行 `npm --prefix frontend run build` 并提交产物。
2. **既有 DOM 测试契约保护**：
   - 保留 `#app-settings-dialog`、`#app-settings-close-btn`、`[data-settings-tab="api|glossary|appearance|update"]`、`[data-settings-panel=…]` 的 `forceMount + hidden` 切换契约、`#credentials-btn`、`#glossary-btn` 等既有选择器，不破坏 789 项存量前端测试。
3. **发布与平台边界红线**：
   - 桌面端只针对 Windows 10/11 x64 构建与发版，不新增 macOS/Linux 打包脚本；
   - 严禁在前端暴露任何可触发命令执行或任意路径读写的配置项。

### 7.2 全流程验收命令清单

| 校验面 | 执行命令 | 通过标准 |
| --- | --- | --- |
| **前端类型、构建与单测** | `npm --prefix frontend run typecheck`、`npm --prefix frontend run build`、`npm --prefix frontend test`、`npm --prefix frontend run visual:check` | 0 TS 错误、构建产物同步、单测（含架构边界测试）全绿 |
| **桌面端测试与前端同步校验** | `npm --prefix desktop test`、`npm --prefix desktop run verify-frontend-sync` | 主进程单测全绿、桌面 `app/frontend` bundle 与 `runtime-config.js` 安全校验通过 |
| **Rust API 编译、测试与架构门禁** | PowerShell 下执行 `cargo test`（`backend/rust_api`）、`python backend/rust_api/scripts/check_architecture.py` | 0 编译告警、新增与既有离线测试通过、架构门禁 0 违例 |
| **Python 流水线测试与架构门禁** | `python backend/python-tests/run_python_tests.py`、`python backend/scripts/devtools/check_pipeline_architecture.py` | 新增规格与兼容测试全绿、分层边界 0 违例 |

---

## 8. 待用户拍板的 3 个关键决策点

在进入编码实施前，建议确认以下 3 项产品取舍：

1. **是否按“Phase 0 止血 → Phase 1 渲染/Agent/重渲染 → Phase 2 OCR/诊断/导出 → Phase 3 运行环境/收藏/AI”分批推进？**（若优先只做 Phase 0 + Phase 1，即可解决 80% 以上的核心配置痛点。）
2. **桌面端是否打包 `rpr_fit`（`backend/rendering-engine`）并升级 Electron 至 ≥35？**
   - **选项 A（推荐先走）**：暂不升级 Electron 与增大安装包，通过 `/api/v1/capabilities` 自动探测本机 Node ≥22.8，就绪时启用 `rpr_fit`、未就绪时界面明确提示原因；
   - **选项 B**：同步将 `rendering-engine` 打入 Windows 安装包并评估 Electron 升级（安装包预计增加约 30–50 MB）。
3. **`RETAIN_TOC_MODE`、`RETAIN_SYMBOL_REPLACE`、`RETAIN_TRANSLATION_REPAIR_PROFILE` 是否直接升格为正式 API 请求参数？**
   - **推荐**：直接升格为 `render.toc_mode`、`render.symbol_replace`、`translation.options.repair_profile`（缺省时仍向下兼容原环境变量），这样单次任务与原地重渲染都能即时切换，无需重启后端进程。
