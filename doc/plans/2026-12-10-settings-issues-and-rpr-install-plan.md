> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/frontend/README.md`

# RetainPDF 设置界面四项问题诊断与 `rpr_fit` 快速安装计划方案（定稿）

> **文档性质**：已定案并经代码复核修订的根因分析与分阶段实施计划（仅文档更新，当前未修改任何业务源码与构建产物）。  
> **创建日期**：2026-12-10（同日对照仓库代码完成首轮审阅修订）  
> **基线版本**：`main`（`desktop/package.json` `5.0.1`）  
> **已确认决策**：  
> 1. **`rpr_fit` 安装路线**：采纳 **路线 A1**（升级 `desktop` Electron 至内置 **Node ≥ 22.8** 版本并注入 `RETAINPDF_NODE_BIN` + 为 `rpr_fit` 提供按需一键下载安装闭环）。  
> 2. **UI 尺度治理范围**：**一并拉齐**（在 `#app-settings-dialog` 内统一「API 设置」「翻译与 Agent」「渲染与排版」「运行与存储」「词表」「外观」「更新」的字号、卡片标题、表单与按钮尺度，同时严格保留 `#browser-credentials-dialog` 独立小弹窗及既有测试契约）。

---

## 0. 四项问题根因与定案摘要

| 编号 | 问题 | 已核查根因 | 定案策略 |
| --- | --- | --- | --- |
| **1** | 图1 的「V4」归属歧义 | 属于 **PaddleOCR**（[OcrProviderPanels.tsx#L211-L222](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx#L211-L222)），指代 `PaddleOCR-VL-1.8` 引入的 `PP-DocLayoutV4` 版面模型与后处理参数，并非 MinerU；但折叠标题裸写 `V4` 且在 `VL-1.6` 下也展示该标题，极易误判。 | **Phase 1**：按模型区分文案（VL-1.8 显示 `PaddleOCR 版面（DocLayoutV4）与后处理参数`，其他 VL 显示 `PaddleOCR 识别与后处理参数`），补齐作用域说明。 |
| **2** | 图2（渲染与排版）控件横向溢出穿入右列 | [credential-settings.css#L241-L257](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/pages/home/credential-settings.css#L241-L257) 中 `.credential-card` / `.setting-section` 缺 `grid-template-columns: minmax(0, 1fr)` 与 `min-width: 0`，且 `.credential-dialog-note` 缺 `overflow-wrap: anywhere`；桌面端 `rpr_fit` 返回的超长无空格 Windows 路径把左列隐式列宽撑爆至 ~520px 并穿到右列下方；同时 [visual-check.mjs#L247-L249](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/scripts/visual-check.mjs#L247-L249) 仅 Mock 短文本而漏检。 | **Phase 1**：补全 Grid 收缩与长路径强制折行；将 `rpr_fit` 原始技术路径收敛至可展开诊断区（保持 DOM 可测）；均衡左右列卡片，并在 `visual-check.mjs` 中新增真实长路径 Mock 与卡片溢出断言。 |
| **3** | `rpr` 引擎快速下载安装按钮 | `rpr_fit` 需要 `rendering-engine` + `fontkit`/`mathjax-full` + **Node ≥ 22.8**（[engine_cli.py#L170-L214](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/output/rpr/engine_cli.py#L170-L214)）。目前 `prepare-app.mjs` 未打包引擎、Electron 33 仅内置 **Node 20**、`backend-env.js` 未传 `RETAINPDF_NODE_BIN`、`runtime_assets` 不含 `rpr_fit` 且桌面端默认未开按需下载。 | **Phase 2（路线 A1）**：升级 Electron 至内置 Node ≥ 22.8（`desktop/package.json` 无原生 ABI 插件，迁移风险低）并注入 `RETAINPDF_NODE_BIN`；扩展 Rust/Python/前端 `runtime_assets` 链路支持可选组件 `rpr_fit` 一键下载安装与自动探活解锁。 |
| **4** | 图3（运行与存储）不协调、全设置中心字体按钮不一 | 设置中心并存四套尺度：① [RuntimeOptionsPanel.tsx#L104-L118](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RuntimeOptionsPanel.tsx#L104-L118) 裸 `<h5>`/`<p>` 继承浏览器根字号 **`16px`**（比 `14px` 卡片标题还大）；② `刷新资产状态` 直接放进 Grid 卡片且复用 `.app-button`（**`48px` 高、`15px` 字**全宽胶囊）；③ `.capability-options-form` 动作按钮未覆盖 `15px` 字体；④ 「API 设置」卡片标题 `12px`、按钮 `26px/10px`、链接 `20px/9px`、提示 `10px`，与其余设置页（`14px`/`12px`/`13px`）跨度过大。 | **Phase 1（一并拉齐）**：在 `#app-settings-dialog` 内建立唯一排版标尺（页头 `16px` / 卡片头 `14px` / 项标题 `13px` / 正文表单说明 `12px` / 徽标 `11px` / 常规按钮 `34px×13px` / 卡片内次级动作钮 `28px×12px`），重构「运行时资产」子卡片、3 列运行网格与条件 `SettingAlert`，并同步拉齐内嵌「API 设置」尺度。 |

---

## 1. 逐项诊断与详细设计

### 1.1 问题一：图1「V4 识别与后处理参数」去歧义（Phase 1）

- **现状根因**：
  - [OcrProviderPanels.tsx#L211-L222](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx#L211-L222) 仅在 `provider.id === "paddle"` 且非 `PP-StructureV3` 时渲染 `<summary>V4 识别与后处理参数</summary>`；MinerU 面板第 220 行是 `<summary>MinerU 高级参数</summary>`。
  - 此处「V4」来自 PaddleOCR 3.8.0（`PaddleOCR-VL-1.8`）的新一代版面检测模型 **`PP-DocLayoutV4`**，但在 UI 上既未写明 `PaddleOCR` / `DocLayoutV4`，又在默认 `PaddleOCR-VL-1.6`（`PP-DocLayoutV3`）下直接展示，造成与 MinerU API v4 混淆。
- **修改设计**：
  1. 在 [OcrProviderPanels.tsx#L212-L218](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx#L212-L218) 按模型分支摘要文案：
     - `vl18 === true`：`PaddleOCR 版面（DocLayoutV4）与后处理参数`
     - `vl18 === false`：`PaddleOCR 识别与后处理参数`
  2. `PP-StructureV3` 说明文案同步更新为：`PP-StructureV3 使用固定识别参数；版面与后处理参数适用于 PaddleOCR-VL 模型。`
  3. 展开内容顶部加一行说明，点明 `use_layout_deform` 与 `layout_split_formula` 仅在 `PaddleOCR-VL-1.8`（`DocLayoutV4`）生效。
  4. 核对 [visual-check.mjs#L168-L174](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/scripts/visual-check.mjs#L168-L174)（`settings-ocr-v4` 状态使用 `[data-ocr-provider-panel="paddle"] > details`，不受文本微调破坏）。

---

### 1.2 问题二：图2（渲染与排版）Grid 溢出修复与信息重排（Phase 1）

- **现状根因**：
  1. **Grid 隐式列撑破**：`.render-option-fields` 外层列宽受 `repeat(2, minmax(0, 1fr))` 约束（约 330px），但内层 `<section class="credential-card setting-section">`（[credential-settings.css#L241-L257](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/pages/home/credential-settings.css#L241-L257)、[L1084-L1109](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/pages/home/credential-settings.css#L1084-L1109)）未定义 `grid-template-columns: minmax(0, 1fr)` 和 `min-width: 0`，且 `.credential-dialog-note` 缺少 `min-width: 0; overflow-wrap: anywhere`。
  2. **超长无空格路径触发**：桌面端 `rprReason` 返回 `找不到 rpr 引擎入口 \\?\C:\Users\yusen\AppData\Local\Programs\RetainPDF\resources\backend\rendering-engine\engine\bin\rpr-fit.js（RETAIN_RPR_ENGINE_DIR 未设置时用仓库里的 backend/rendering-engine）`（`min-content` ~520px），直接撑宽左卡片隐式 Grid 列，使卡片内全部 `width: 100%` 的下拉框、数字框和开关穿出左边框并压在右列卡片之下。
  3. **交互与列高失衡**：默认已选且可用的 `Typst` 下方堆叠大段红色/灰色原始技术异常；左列 8 项 vs 右列 5 项，右下半区大片留白。
  4. **测试盲区**：[visual-check.mjs#L247-L249](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/scripts/visual-check.mjs#L247-L249) Mock 文本过短且无溢出断言。

- **修改设计**：
  1. **CSS 根治防溢出**（[credential-settings.css](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/pages/home/credential-settings.css)）：
     - 为 `.credential-card` 与 `.setting-section` 补充 `grid-template-columns: minmax(0, 1fr); min-width: 0;`。
     - 为 `.credential-dialog-note`、`.setting-alert`、`[role="status"]`、`[role="alert"]` 补充 `min-width: 0; overflow-wrap: anywhere;`。
     - `.capability-options-form .credential-option-field select, input, textarea` 强制 `min-width: 0; max-width: 100%;`。
  2. **重构 `rpr_fit` 状态区（兼顾可读性与 DOM 契约）**：
     - ⚠️ **测试契约保护**：[phase1-options-component.test.mjs#L91](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/tests/phase1-options-component.test.mjs#L91) 断言 `document.body.textContent.includes("缺少 Node")`（即 `rprReason` 原文需在 DOM 中可读）。
     - 因此在 [RenderOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RenderOptionsPanel.tsx) 中：当 `!rprAvailable` 时，主界面显示一行紧凑的状态提示条（如 `rpr_fit 暂未安装，当前将使用 Typst` + 一键安装按钮插槽/状态），并将原始 `{rprReason}` 放入默认收起的小号 `<details className="setting-disclosure render-probe-details"><summary>环境探测详情</summary><p className="credential-dialog-note" role="status">{rprReason}</p></details>` 中——既保证用户日常不被长路径和内部变量名打扰、展开时自动折行不溢出，又 100% 满足 `textContent` 测试契约。
  3. **左右两列视觉平衡（严格保护 `compact` 模式）**：
     - 非 `compact` 模式（设置中心「渲染与排版」）：
       - 左列「**核心排版**」：排版引擎 + `rpr_fit` 状态/安装条 + 渲染模式 + 底本清理策略 + 目录处理 + 符号表原位替换。
       - 右列「**字体与版面微调**」：中文字体族 + 简明字体说明 + 字号统一策略 + 2 列紧凑小网格（`正文字号系数` + `正文行距系数`）+ PDF 压缩 DPI + 高级排版参数折叠区。
     - **`compact` 模式（书架“调整排版”原地重渲染弹窗）**：右列不渲染，**必须继续在单列内保留 `正文字号系数` 与 `正文行距系数`**，保证原地重渲染能力及 [visual-check.mjs#L162-L167](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/scripts/visual-check.mjs#L162-L167)（`render-retry-options`）契约不被破坏。
  4. **视觉回归防线**：在 [visual-check.mjs](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/scripts/visual-check.mjs) 中把 `settings-rendering` 的 `rpr_fit.reason` Mock 改为真实超长 Windows `\\?\C:\...` 路径，并断言所有 `.credential-card` / `.setting-section` 满足 `scrollWidth <= clientWidth + 1`。

---

### 1.3 问题四：全设置中心排版标尺一并拉齐（Phase 1）

> 按你的要求「一并拉齐」，把「运行与存储」「渲染与排版」「翻译与 Agent」「API 设置」「词表」在 `#app-settings-dialog` 内的字号、字重、间距与按钮规格收口为唯一设计系统；同时通过 `#app-settings-dialog` 作用域隔离，确保独立首次配置门弹窗 `#browser-credentials-dialog` 的既有视觉与测试不变。

#### 全设置中心统一标尺（Target Design Tokens）

| 层级 | 元素 / 组件 | 现况问题 | 统一目标规范 |
| --- | --- | --- | --- |
| **L1 页头标题** | `.app-settings-pane-head h3` | `16px` bold | 保持 `16px` / `font-weight: 700` / `var(--ink)` |
| **L1 页头描述** | `.app-settings-pane-head p` | `12.5px` muted | 保持 `12.5px` / `line-height: 1.55` / `var(--muted)` |
| **L2 卡片标题** | `.setting-section-head h3` / `#app-settings-dialog .credential-card-head h3` | **分裂**：前者 `14px` bold，API 设置 `.credential-card-head h3` 仅 **`12px`**，且 API 卡片副标题被 `display: none` 隐藏 | `#app-settings-dialog` 内所有卡片标题统一 **`14px` / `font-weight: 700` / `var(--ink)`**；副标题恢复可见（`12px` / `var(--muted)`），卡片内边距统一 `14px 16px`、`border-radius: 14px`、`gap: 10px` |
| **L3 列表/资产标题** | `.runtime-asset-item h5` | **倒挂**：未设字号，继承根 **`16px`** 常规体 | 显式 **`13px` / `font-weight: 650` / `var(--ink)` / `line-height: 1.4`** |
| **L4 表单标签/输入** | `.credential-option-field`、`.developer-label`、`input` / `select` | API 设置部分标签 `11px`、默认标签 `weight: 500`、其他 `12px` | `#app-settings-dialog` 内标签统一 **`12px` / `font-weight: 550` / `var(--ink)`**；输入与下拉框统一 **`height: 36px; padding: 0 10px; border-radius: 9px; font-size: 12.5px`** |
| **L5 说明/元信息** | `.credential-dialog-note`、`.runtime-asset-item p`、`.credential-option-hint` | 资产版本 **`16px` 纯黑**、OCR 提示 **`10px`**、常规说明 `12px` | 统一 **`12px` / `line-height: 1.5` / `var(--muted)`**（不再用 `10px` 过小字体，也不再出现 `16px` 纯黑元信息） |
| **L6 徽标 / 行内链接** | `.setting-section-badge`、`.runtime-asset-state`、`.credential-card-link`、`.credential-top-up-link` | `9px`、`10px`、`11px` 混用 | 统一 **`min-height: 22px; padding: 2px 8px; font-size: 11px; font-weight: 600; border-radius: 999px`** |
| **L7 动作按钮** | `.capability-options-form .app-button`、`#app-settings-dialog .credential-dialog-actions button`、`.app-settings-action` | **`48px×15px`**（刷新资产/保存凭据）、`36px×15px`（底部栏）、`34px×13px`（词表）、`26px×10px`（检测按钮）四档混战 | **主/次保存按钮**统一：**`min-height: 34px; padding: 0 14px; font-size: 13px; font-weight: 600; border-radius: 10px`**；**卡片内辅助按钮**（如「刷新状态」「检测 Paddle」「检测 DeepSeek」「重置默认」「保存 AI 问答设置」）统一：**`min-height: 30px; padding: 0 11px; font-size: 12px; font-weight: 600; border-radius: 8px`**（彻底消灭 48px 全宽大胶囊与 10px 蚂蚁按钮） |

#### 「运行与存储」（图3）专项结构整改（[RuntimeOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RuntimeOptionsPanel.tsx)）
1. **「运行时资产」重构**：
   - 在 [OptionFields.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/OptionFields.tsx) 为 `SettingSection` 新增可选 `actions?: ReactNode` 插槽（直接渲染于 `.setting-section-head` 右侧，**不借用**带药丸背景的 `badge` prop），将 **`刷新资产状态`** 按钮放入 `actions`（`30px` 高、`12px` 字紧凑次按钮），**删除底部全宽巨型按钮**。
   - 资产列表改为 2 列结构化卡片网格（`.runtime-assets-grid`：`repeat(2, minmax(0, 1fr))`，窄屏 1 列），每张 `.runtime-asset-item` 拥有浅底描边圆角框：头部为「`<h5>`（13px bold）+ 状态胶囊（11px）」，中部为「版本 · 来源（12px muted）」，下方仅在需要时渲染进度条（`<progress>` + 百分比）、错误 `SettingAlert` 或单卡安装/重试按钮。
   - **测试契约保护**：[phase3-components.test.mjs#L110-L121](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/tests/phase3-components.test.mjs#L110-L121) 查找按钮文案 `"下载 / 重试缺失资产"` 及文本 `/思源宋体.*下载失败/`——保留该集中操作按钮（放在 `.capability-actions-bar` 风格底栏中，尺寸收口为 `34px×13px`，不再全宽撑满）并在每张缺失卡可额外联动触发同一操作，确保原有组件测试 100% 绿灯。
2. **「桌面本地运行环境」重构**：
   - 将 `.runtime-settings-grid`（3 项：`最大并发任务数`、`渲染中间缓存保留`、`翻译 / 领域 / Agent 缓存 TTL`）改为宽屏 **`repeat(3, minmax(0, 1fr))`**（中屏 2 列、窄屏 1 列），消除第二行右侧空洞。
   - 两处裸 `<p role="status">{status}</p>` 替换为条件渲染 `{status ? <SettingAlert tone={...}>{status}</SettingAlert> : null}`，消除无消息时的空白占位高度。
3. **「API 设置」内嵌对齐**（[CredentialsWorkbench.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/CredentialsWorkbench.tsx)、[DeepSeekPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/DeepSeekPanel.tsx)、[OcrProviderPanels.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx)、[TaskOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/TaskOptionsPanel.tsx)）：
   - 在 `#app-settings-dialog` 作用域下覆盖 `.credential-card`、`.credential-card-head h3`、`label`、`.credential-card-actions button.secondary`、`.credential-card-link`、`.credential-option-hint`、`.credential-dialog-actions button`，对齐上方 L2–L7 标尺；
   - `#app-settings-dialog .credential-api-grid` 保持 2 列均衡卡片；`.credential-card-actions` 的「保存 AI 问答设置」按钮纳入统一 `30px×12px` 次按钮样式，并与主「保存」按钮视觉区分清晰。

---

### 1.4 问题三：`rpr_fit` 一键下载安装方案（Phase 2，路线 A1）

#### 路线 A1 整体架构

```mermaid
flowchart LR
    A["1. 升级 Electron (≥35, Node ≥22.8)"] --> B["2. desktop/backend-env 注入 RETAINPDF_NODE_BIN=process.execPath"]
    C["3. 预打包 rpr_fit 运行时归档 (.tgz)<br/>含 engine/ + 裁剪后 fontkit & mathjax-full<br/>经可控分发源发布"] --> D["4. Rust runtime_assets<br/>支持可选资产 rpr_fit 归档校验与按需解压"]
    D --> E["5. Python engine_cli & capabilities<br/>兜底读取 runtime-assets/rpr_fit + 返回结构化 code"]
    B --> E
    E --> F["6. 前端一键安装按钮<br/>渲染与排版 + 运行与存储 轮询进度并同步刷新 capabilities"]
```

#### 5 个关键技术环节详设

1. **环节 1：升级 Electron 解决 Node ≥ 22.8 运行时硬依赖（`desktop/`）**
   - **核查事实**：[desktop/package.json](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/package.json) 仅包含 `devDependencies`（`electron`、`electron-builder`），**无任何 C++/N-API 原生依赖**，升级 Electron 不涉及 `electron-rebuild` 风险。
   - **改动**：
     - 将 `desktop/package.json` 的 `"electron"` 升级至内置 **Node ≥ 22.8.0** 的稳定版（如 Electron 35+，升级时通过 `node -e` / Electron 进程实测确认 `process.versions.node >= 22.8.0`）。
     - 在 [desktop/main.js](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/main.js) 与 [desktop/src/main/backend-env.js](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/src/main/backend-env.js) 中新增 `nodeBin` 参数并注入 **`RETAINPDF_NODE_BIN: process.execPath`**（开发态与打包态均可用；当 `engine_cli.py` 以 `ELECTRON_RUN_AS_NODE=1` 拉起时，Electron 直接以纯 Node 模式执行 JS，不走 `desktop/main.js` 入口也不触发 `requestSingleInstanceLock`）。
     - 在 `desktop/scripts/prepare-app.mjs` 打包后验证（或桌面集成冒烟）增加一条 `ELECTRON_RUN_AS_NODE=1 <electron.exe> -p process.versions.node` 校验，确保产物确实 ≥ `22.8.0`。
     - **冷启动超时防护**：[engine_cli.py#L140](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/output/rpr/engine_cli.py#L140) 中 `_node_version` 当前 `timeout=1` 秒，Windows 首次以 `ELECTRON_RUN_AS_NODE=1` 拉起 `RetainPDF.exe`（含 Defender 扫描或冷盘加载）容易误触发超时；建议放宽至 `timeout=3` 秒，同时将 [capabilities.rs#L37](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/services/capabilities.rs#L37) 总超时从 `4s` 放宽至 `6s`。
   - **重要说明**：**不随安装包强塞整个 `backend/rendering-engine`**（保持桌面安装包体积极简），改为走下方按需下载闭环；若未来需要也可零成本切换。

2. **环节 2：`rpr_fit` 发布包规格与可控分发源（解决 npm 权限与符号链接陷阱）**
   - 当前 [backend/rendering-engine](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rendering-engine) 需要 `engine/bin/*.js`、`engine/src/**`、`engine/data/fonts/**`、`engine/package.json` 以及 `node_modules/{fontkit,mathjax-full}`。
   - 若直接把完整 `node_modules` 拆成上千个文件写进 `runtime_assets.json` 的逐文件 `files[]` 清单，维护成本极高。
   - **⚠️ 分发源归属约束（Phase 2.2 启动前需二选一确认）**：
     - 既有 `runtime_assets.json` 中的 `@retainpdf/*` 属于上游作者 `wxyhgk` 的 npm 组织，个人 Fork（`Dongyurocket/retain-pdf`）**无权向 `@retainpdf` scope 发布包**。
     - **候选 A（推荐）**：发布至本 Fork 可控的 **npm 包名**（如自有 scope `@dongyurocket/retainpdf-rendering-engine` 或独立非 scoped 包），继续复用既有 `npmmirror`（UTC+8 优先）/ `npmjs` 双源分发，国内直连稳定且零新增服务器成本。
     - **候选 B**：发布为 `Dongyurocket/retain-pdf` 的 **GitHub Releases 静态资产**（`.tgz`），在 `runtime_assets.json` 中通过 `urls[]`（支持主链 + 镜像/代理覆盖）下载，不依赖 npm 账号。
   - **打包裁剪与零链接硬约束**：
     - 参考 [backend/rendering-engine/README.md#L42-L44](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rendering-engine/README.md#L42-L44)：执行 `npm ci --omit=dev --ignore-scripts` 后删去 `mathjax-full/{es5,ts,components}`、`*.d.ts`、`*.map` 与文档文件，保留 `engine/`、`data/fonts/` 与 `node_modules/{fontkit,mathjax-full}/package.json`（满足 [engine_cli.py#L54](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/output/rpr/engine_cli.py#L54) 的 `RUNTIME_PACKAGES` 校验）。
     - **必须删除 `node_modules/.bin`** 并在打包脚本中显式断言归档内 **0 个软链接/硬链接**（[download.rs#L290](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/runtime_assets/download.rs#L290) 会直接拒绝任何 `b'1'|b'2'` 链接条目）。

3. **环节 3：Rust `runtime_assets` 扩展可选归档资产与按需下载开关**
   - **为什么不能直接开全局 `RETAIN_PDF_RUNTIME_ASSETS=download`？**
     - 目前 [backend/rust_api/src/app/server.rs#L49-L53](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/app/server.rs#L49-L53) 会在 `downloads_enabled() == true` 时于服务启动瞬间自动后台预下载所有缺失资产！而 `rpr_fit` 是用户**按需点击**才安装的可选引擎，不应每次打开桌面软件自动静默拉取。
   - **改造方案**（[backend/rust_api/src/runtime_assets/](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/runtime_assets/mod.rs) 与 [backend/config/runtime_assets.json](file:///c:/Users/yusen/Downloads/retain-pdf/backend/config/runtime_assets.json)）：
     1. **资产分层元数据与容量边界（修补空 `files[]` 陷阱）**：
        - 在 `manifest.rs` / `runtime_assets.json` 中为资产增加 `optional: bool`（`fonts`、`typst` 为 `false`，`rpr_fit` 为 `true`）和 `verify_mode`（`files` 逐文件校验 / `archive_tree` 整包校验）。
        - `archive_tree` 模式**必须显式声明** `archive_sha256`、`archive_size`（作为下载进度分母与下载上限基准）、`max_unpacked_bytes`（作为防解压炸弹上限，不能沿用 `files` 求和否则会退化为 `0 + 16 MiB` 导致解压失败）、`strip_prefix`（npm 包为 `"package/"`，直链包可为 `""`）以及 `required_entries`（至少包含 `engine/bin/rpr-fit.js`、`engine/package.json`、`node_modules/fontkit/package.json`、`node_modules/mathjax-full/package.json`）；同时视环节 2 选择支持 `urls[]` 直链源。
     2. **下载策略分层与 API 向后兼容**：
        - 启动自动预拉取（`ensure_runtime_assets`）与渲染前等待（`wait_for_runtime_assets`）**仅针对 `optional == false` 的核心资产**，且仍严格要求 `RETAIN_PDF_RUNTIME_ASSETS=download`；
        - 新增桌面端/显式触发环境变量（例如 `RETAIN_PDF_OPTIONAL_ASSETS=on_demand`，由桌面 `backend-env.js` 默认注入），并在 `RuntimeAssetsView` / `RuntimeAssetView` 返回 `optional: bool` 与 `downloadable: bool`（明确每个资产是否允许按需下载），绝不自动联网，且 `cfg!(test)` 下继续强制离线安全。
        - `POST /api/v1/runtime-assets/download` 支持可选 JSON 请求体 `{"asset_ids": ["rpr_fit"]}`：**必须兼容空 body 与无 `Content-Type` 的既有调用**（用 `Bytes` 宽松解析，空体等价于不指定 `asset_ids`；若传入未知 `asset_ids` 返回 `400`），避免 Axum `Json<T>` 触发 `415 Unsupported Media Type`。
        - 沿用既有跨进程 `.download.lock` 互斥锁：若已有下载任务进行中，重复点击不报错，直接返回当前实时进度视图。
     3. **整包安全解压、`installed_dir` 校验与 `bundled_elsewhere`**：
        - `download.rs` 对 `archive_tree` 模式先流式下载 `.tgz` 并同步计算整包 `sha256` 与 `archive_size` 校验，再在 `max_unpacked_bytes` 上限内复用既有的 `safe_relative_path` 校验并拒绝硬链接/软链接（`b'1'|b'2'`）提取到 `.staging` 目录，剥离 `strip_prefix`，确认 `required_entries` 全部存在并写入 `.verified-sha256` 标记文件后原子重命名落盘至 `rpr_fit/<version>` 并更新 `current.json["rpr_fit"]`。
        - **`store::installed_dir()` 必须按 `verify_mode` 分支**：对 `archive_tree` 绝不可走空 `spec.package.files.iter().all(...)`（空迭代器会恒返回 `true`！），而应校验 `.verified-sha256 == archive_sha256` 且全部 `required_entries` 存在并严格位于缓存目录内。
        - `store.rs` 的 `bundled_elsewhere("rpr_fit", project_root)` 须同时探测 `RETAIN_RPR_ENGINE_DIR`、`<project_root>/backend/rendering-engine`（兼容源码开发态 `project_root` 为仓库根）与 `<project_root>/rendering-engine`（兼容桌面端 `project_root` 为 `resources/backend`），且**同时校验入口 `engine/bin/rpr-fit.js` 与 `node_modules/{fontkit,mathjax-full}/package.json` 均存在**（与 `engine_cli.py` 一致，防止仅有源码目录未装依赖时误标为 `bundled`）。
     4. **能力探针传参兜底**（[capabilities.rs#L30-L34](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/services/capabilities.rs#L30-L34)）：
        - 调用 `python -m services.rendering.output.runtime_capabilities` 时显式注入 `.env("RUST_API_DATA_ROOT", data_root)` 与 `.env("RETAIN_PDF_RUNTIME_ASSETS_DIR", data_root.join("runtime-assets"))`，避免 `--data-root` 或非默认数据目录时 Python 探针读不到已下载资产；探针失败 fallback JSON 同步补充 `"code": "probe_failed"`。

4. **环节 4：Python 引擎解析与能力探针结构化输出**
   - 修改 [engine_cli.py#L102-L106](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/output/rpr/engine_cli.py#L102-L106) 的 `resolve_engine_dir()`：
     1. 若设置了 `RETAIN_RPR_ENGINE_DIR`（非空），优先返回该目录（显式覆盖语义不变）；
     2. 否则若仓库内 `_REPO_ENGINE_DIR`（`backend/rendering-engine`）的 `engine/bin/rpr-fit.js` 与 `RUNTIME_PACKAGES` 存在，返回 `_REPO_ENGINE_DIR`（源码开发/Docker 环境语义不变）；
     3. 否则查询 `foundation.config.runtime_assets.cached_asset_dir("rpr_fit")`，若存在且入口与依赖完整则返回该缓存目录；
     4. 均不存在时才落回 `_REPO_ENGINE_DIR` 并在 `resolve_engine_runtime()` 抛出 `RprEngineUnavailable("engine_not_installed", ...)`。
   - **增强 [runtime_capabilities.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/output/runtime_capabilities.py) 结构化回报**：
     - 捕获 `RprEngineUnavailable` 时补充输出 `"code": error.code`（避免前端脆弱匹配中文报错文案）；
     - 由于 `resolve_engine_runtime()` 先查引擎再查 Node，在因缺引擎失败时顺带独立探测一次 Node 可用性并附加 `"node_ok"` / `"node_version"` / `"node_error_code"`，防止自部署旧 Node 用户下载完引擎后才发现 Node 版本不足。
   - **安全不回退破坏**：未安装时与现有错误码一致；一旦通过前端点击安装完成，下一次 `GET /api/v1/capabilities` 与渲染任务无需重启服务即可直接发现并使用 `rpr_fit`。

5. **环节 5：前端「一键安装 `rpr_fit`」交互闭环**
   - 新增/抽离共享 hook（如 `useRuntimeAssets`）与 API 支持：
     - [runtime-assets.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/api/runtime-assets.ts) 的 `downloadRuntimeAssets` 保持对既有 `(signal?: AbortSignal)` 调用的向后兼容（签名扩展为 `downloadRuntimeAssets(options?: { assetIds?: string[]; signal?: AbortSignal } | AbortSignal)`），仅在传入 `assetIds` 时发送 `Content-Type: application/json` 与 `{ asset_ids }`。
     - **消除 `useCapabilities` 父子重复探测与状态脱节**：[RenderOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RenderOptionsPanel.tsx) 中当前 `RenderOptionsPanel` 与 `RenderOptionFields` 各自调用了一次 `useCapabilities(active)`；重构为由外层持有 `useCapabilities`（提供 `refresh()` 强制重新探测）并向下透传给 `RenderOptionFields`（独立使用时如原地重渲染弹窗仍可自持），确保安装完成后下拉选项解锁与“保存渲染设置”前置校验同步生效，且继续满足 [phase1-options-component.test.mjs#L93](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/tests/phase1-options-component.test.mjs#L93) 的 `probe.count() === 1` 断言。
     - **「渲染与排版」面板**（[RenderOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RenderOptionsPanel.tsx)）：
       - 当 `!rprAvailable`、`node_ok !== false`（且 `code` 不属于 `node_too_old` / `node_not_found` / `node_not_runnable`），并且 `capabilities.runtime_assets` 中 `rpr_fit` 处于 `missing` / `failed` 且 `downloadable === true` 时，在排版引擎旁展示 **「快速安装 rpr_fit」**（失败时显示 **「重试安装 rpr_fit」**）按钮；
       - 点击后切换为 `downloading` 状态并显示实时百分比/字节进度条（若有其他资产正在下载则禁用并发按钮并复用轮询）；
       - 轮询变为 `ready` 后自动触发 `refreshCapabilities()` 刷新 `useCapabilities`，`rpr_fit` 下拉选项立即从禁用变为可选，并提示「`rpr_fit` 已就绪，可切换使用」。
       - 若 `node_ok === false` 或 `code` 为 `node_too_old` / `node_not_found`（例如非桌面打包环境的自部署旧 Node），明确提示所需 Node ≥ 22.8 并隐藏无效的引擎下载按钮。
     - **「运行与存储」面板**（[RuntimeOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RuntimeOptionsPanel.tsx)）：
       - 在「运行时资产」中把 `rpr_fit` 作为第三张结构化子卡片展示（标注「可选引擎 · rpr_fit」），支持单卡一键安装、进度条、失败重试及状态刷新；
       - 即使 `fonts` 与 `typst` 为 `bundled`、核心资产自动下载开关关闭，只要 `rpr_fit.downloadable === true`，不再显示误导性的「当前服务未启用在线下载」，而是仅在既无内置又全部 `downloadable === false` 的受限服务端才展示管理员提示。

---

## 2. 分阶段实施路线与验证清单

### Phase 1：设置中心四重 UI/文案缺陷修复与全局标尺拉齐（零后端风险，优先落地）

| 任务 | 涉及文件 | 验收方式 |
| --- | --- | --- |
| **1.1 OCR V4 文案去歧义** | [OcrProviderPanels.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx) | 切换 VL-1.6 / VL-1.8 / PP-StructureV3 / MinerU 核对折叠标题与提示；`frontend test` 通过 |
| **1.2 渲染面板防溢出与结构均衡** | [RenderOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RenderOptionsPanel.tsx)、[credential-settings.css](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/pages/home/credential-settings.css) | 模拟超长 `\\?\C:\...` 路径，确认左卡不撑宽、不压右卡、`phase1-options-component.test.mjs` 通过 |
| **1.3 运行与存储面板重构** | [RuntimeOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RuntimeOptionsPanel.tsx)、[OptionFields.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/OptionFields.tsx) | 资产子卡片 `13px/12px`、卡片头紧凑刷新按钮、3 列运行网格、条件 `SettingAlert`、`phase3-components.test.mjs` 通过 |
| **1.4 全设置中心尺度一并拉齐** | [credential-settings.css](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/pages/home/credential-settings.css)、[app-settings.css](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/pages/home/app-settings.css) | 在 `#app-settings-dialog` 内核对 7 个 Tab 的标题（14px）、标签（12px）、元信息（12px）、徽标（11px）、按钮（34px×13px / 30px×12px）一致；`#browser-credentials-dialog` 测试全绿 |
| **1.5 视觉回归增强与基线更新** | [visual-check.mjs](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/scripts/visual-check.mjs)、`frontend/tests/visual/baseline/` | 执行 `npm --prefix frontend run build`、`typecheck`、`test`、`visual:check`（人工审图后 `--update`）及 `npm --prefix desktop run verify-frontend-sync` |

### Phase 2：`rpr_fit` 一键下载安装与 Electron 22+ 运行时闭环（路线 A1）

| 任务 | 涉及文件 | 验收方式 |
| --- | --- | --- |
| **2.1 Electron 升级与 `RETAINPDF_NODE_BIN` 注入** | [desktop/package.json](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/package.json)、[desktop/main.js](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/main.js)、[backend-env.js](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/src/main/backend-env.js)、[desktop-config.test.mjs](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/src/main/desktop-config.test.mjs) | 实测 `ELECTRON_RUN_AS_NODE=1` 输出 Node ≥ 22.8.0；`npm --prefix desktop test` 全绿；桌面端打包启动无异常 |
| **2.2 发布 `rpr_fit` 运行时归档包与清单登记** | [backend/rendering-engine/](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rendering-engine/README.md)、[backend/config/runtime_assets.json](file:///c:/Users/yusen/Downloads/retain-pdf/backend/config/runtime_assets.json) | 先确认可控分发源（自有 npm 包或 GitHub Releases）；校验 `.tgz` 体积、裁剪目录完整性、`archive_sha256`、`max_unpacked_bytes` 与零软/硬链接（已删 `node_modules/.bin`） |
| **2.3 Rust `runtime_assets` 支持可选归档包与按需下载** | `backend/rust_api/src/runtime_assets/{mod,manifest,download,store}.rs`、[routes/runtime_assets.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/routes/runtime_assets.rs)、[capabilities.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/services/capabilities.rs) | `cargo test` 全绿（含 `archive_tree` 解压与 `installed_dir` 完整性校验、路径穿越/链接拒绝、空 body 与 `asset_ids` 过滤下载、`bundled_elsewhere` 双路径探测及离线安全测试） |
| **2.4 Python 缓存目录兜底与结构化探针** | [engine_cli.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/output/rpr/engine_cli.py)、[runtime_capabilities.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/output/runtime_capabilities.py)、[test_rpr_engine_runtime.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/devtools/tests/rendering/test_rpr_engine_runtime.py) | 补齐缓存目录解析、`_node_version` 3s 超时、结构化 `code` 与 `node_ok` 探针单测；Python 渲染测试全绿 |
| **2.5 前端双入口一键安装与状态联动** | [runtime-assets.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/api/runtime-assets.ts)、[use-capabilities.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/use-capabilities.ts)、[RenderOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RenderOptionsPanel.tsx)、[RuntimeOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RuntimeOptionsPanel.tsx) | 前端单测 + Mock 下载完成自动刷新解锁 `rpr_fit`（含 `probe.count() === 1` 与父子状态同步验证）；Windows 桌面端实机端到端安装并成功跑通 1 份 `rpr_fit` PDF 渲染 |

---

## 3. 风险与注意事项

1. **CSS 棘轮与 Tailwind v4 规则约束**：新增或重构样式严格使用语义 CSS Token（`--ink`、`--muted`、`--line`、`--paper`、`--bg`、`--accent`、`--danger`），禁止在 TSX 中硬编码色值或使用 Tailwind v4 动态拼接类名（如 `` `foo-${bar}` ``）。
2. **测试契约保护**：改动时需保持 `#app-settings-dialog`、`#browser-credentials-dialog`、`[data-settings-tab]`、`forceMount + hidden`、`rprReason` 的 `textContent` 可测性、`compact` 模式（`render-retry-options`）的字号/行距字段、`probe.count() === 1` 请求合并，以及 `RuntimeOptionsPanel` 既有按钮文案断言，或同步更新对应组件契约测试。
3. **打包产物与缓存边界**：[prepare-app.mjs](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/scripts/prepare-app.mjs) 仍不打包本地研发缓存目录；按需下载的 `rpr_fit` 一律落盘在用户数据目录 `<RUST_API_DATA_ROOT>/runtime-assets/rpr_fit/`，卸载重装或覆盖安装不丢失，也便于版本升级时替换。
4. **Phase 2.2 启动前唯一待确认项**：`rpr_fit` 预打包归档的分发渠道（自有可控 npm 包名 vs `Dongyurocket/retain-pdf` GitHub Releases 直链），Phase 1 实施不受该项影响，可独立先行落地。
