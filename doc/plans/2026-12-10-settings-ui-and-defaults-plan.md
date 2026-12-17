> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/frontend/README.md`

# RetainPDF 设置界面 UI 修复优化与默认配置优选方案

> **文档性质**：只读审计与 UI/默认配置优化设计方案（当前阶段未修改任何源码与构建产物）。  
> **创建日期**：2026-12-10  
> **基线版本**：`main` @ `ee919d345`（`v5.0.0` 发布基线）  
> **参考方法**：遵循桌面端设置中心「左导航 + 分组卡片 + 渐进披露」交互规范与本仓 Tailwind v4 语义令牌契约。

---

## 1. 现状 UI 与默认配置问题诊断

通过逐一审视 `v5.0.0` 视觉基线截图（`settings-translation.png`、`settings-rendering.png`、`settings-runtime.png`、`settings-desktop-runtime.png`、`settings-ocr-v4.png`、`settings-ai-model.png`）及对应源码，定位出 **4 类 UI/交互缺陷** 与 **3 项可优化的默认配置**：

### 1.1 视觉与样式断层（最直观的“未美化/散乱”根因）

1. **新增面板缺少专属容器与表单样式规则**：
   - `RenderOptionsPanel.tsx`、`TranslationOptionsPanel.tsx`、`RuntimeOptionsPanel.tsx`、`AiAskOptionsPanel.tsx` 与 `OptionFields.tsx` 使用了 `.capability-options-form`、`.credential-option-field`、`<details>`、`fieldset` 等结构，但 `frontend/src/styles/pages/home/credential-settings.css` 与 `app-settings.css` **并未定义 `.capability-options-form` 及其内部开关、折叠面板、数字框、动作栏的专用样式**。
   - 表现结果：复选框直接渲染为浏览器原生小方框且与文字贴边；下拉框/输入框/文本域在卡片内边距、行高与间距上参差不齐；`<details>` 折叠区无边框/图标/展开反馈；按钮与状态提示文字直接堆叠在表单底部，缺乏对齐与留白呼吸感。
2. **左侧导航图标重复**：
   - `SettingsHubDialog.tsx` 目前有 7 个 Tab，但只定义了 4 个 SVG 图标（`IconKey`、`IconBook`、`IconPalette`、`IconUpdate`），导致「翻译与 Agent」与「词表」共用 `IconBook`，「渲染与排版」与「外观」共用 `IconPalette`，「运行与存储」与「更新」共用 `IconUpdate`，导航栏第一眼辨识度不足。
3. **弹窗尺寸与卡片栅格局促**：
   - `app-settings-dialog` 固定为 `min(860px, ...)` × `min(640px, ...)`，在双列卡片（`.credential-card-grid-compact`）下，每张卡片有效宽度仅约 `290px`，长标签（如「同角色统一最小字号」「允许连接本地或局域网私网端点」）极易折行或挤占输入区。
4. **状态提示缺乏语义区分**：
   - 各面板底部的 `<p role="status">` 与 `<p role="alert">` 仅是裸段落标签，保存成功、校验失败（红字警示）、能力不可用提示（琥珀/提示框）在视觉上混为一体。

### 1.2 信息架构与交互割裂

1. **「自定义翻译规则」在两处重复出现**：
   - `TaskOptionsPanel.tsx`（「API 设置 → 任务选项」子 Tab）与 `TranslationOptionsPanel.tsx`（「翻译与 Agent」主 Tab）同时存在 `自定义翻译规则` 文本域，且部分翻译参数（`temperature`、`topP`、`workers`、`translationMode`、`contextMode`、`glossaryMode`）留在「API 设置 → 任务选项」，而另一部分（`memoryMode`、`ruleProfileName`、`translateTitles`、`repair_profile`、三大 Agent）在「翻译与 Agent」，用户易迷失。
   - **注意约束**：`TaskOptionsPanel.tsx` 承载 `CREDENTIAL_DOM_IDS.browser` 的既有 DOM 测试契约及 `useCredentialsController` 的非受控 `elementsRef` 收集机制，不可粗暴删除；需在视觉上通过清晰的定位提示与分流引导（如「模型与采样参数」vs「翻译策略与多轮 Agent」）解决割裂感。
2. **AI 独立模型折叠卡与主凭据保存按钮并存易误解**：
   - `CredentialsWorkbench.tsx` 将 `<AiAskOptionsPanel />`（自带「保存 AI 问答设置」按钮）放在 `API 设置` 底部，上方又有工作台统一的「保存」按钮，用户可能误以为点主「保存」也会保存独立 AI 模型，或在独立折叠区操作时缺乏边界框隔离。

### 1.3 默认配置优选核查

逐项核查当前前后端默认值，大多数参数（如 `translation.mode = "sci"`、`mathMode = "direct_typst"`、`contextMode = "needed"`、`glossaryMode = "matched"`、`memoryMode = "matched"`、`temperature = 0.2`、`bodyFontSizeFactor = 0.95`、`bodyLeadingFactor = 1.08`、`fontUnifyMode = "role_min"`、`symbolReplace = true`、`tocMode = "reflow"`、`compileWorkers = 0`）**已经是学术 PDF 场景的较优解**，但以下 **3 项默认值**存在明显优化空间：

| 配置项 | 当前默认值 | 问题分析 | 建议优选默认值 |
| --- | --- | --- | --- |
| **`workflow-defaults.ts`：`DEFAULT_WORKERS`** | `100` | 与 `model-constants.ts`（`DEFAULT_WORKERS = 0` 自动并发）不一致；在未保存过任务选项或重置局部默认值时，会向通用 OpenAI/Ollama 端点并发 100 请求触发严重 429 限流。 | **`0`（自动并发）**：由后端按 Provider 智能判定（DeepSeek 官方自动 `1000`，通用/本地端点自动 `4`）。 |
| **`desktopRuntimeConfig.derivedCacheRetentionDays`** | `0`（永久保留） | 桌面单机用户长期翻译文献时，渲染中间缓存（图片/Typst 中间产物）永不自动清理，容易在数月后占满用户系统盘空间。 | **`14`（14 天自动清理）**：兼顾两周内原地调参重渲染复用与磁盘自动回收（用户仍可手动改回 `0` 永久或 `7`/`30` 天）。 |
| **`desktopRuntimeConfig.deepseekStream`** | `false`（关闭流式） | 非流式长段落或思考模型在桌面代理/慢速网络下容易触发单次 HTTP 读超时；开启流式可保持连接活跃并提升长任务稳定性。 | **`true`（默认开启流式）**（同时保留关闭开关用于极少数不兼容 SSE 的中转站）。 |

> 补充确认：`render.pdfCompressDpi` 保持 `0`（不压缩，保证科研插图与公式原分辨率无损），但在选项文案中明确标注「`0` = 无损原图（推荐学术文献）；`150/200` = 减小体积」。`translation.options.repair_profile` 保持 `fast`（兼顾速度与 Token 成本）。

---

## 2. UI 修复与优化设计方案

### 2.1 整体壳层与导航优化（严守 DOM 测试契约）

1. **保留全部既有测试契约**：
   - 严守 `#app-settings-dialog`、`#app-settings-close-btn`、`[data-settings-tab="api|glossary|appearance|update"]`（及新增 `translation|rendering|runtime`）、`[data-settings-panel=…]` 的 `forceMount + hidden` 切换契约、`#glossary-btn`、`#theme-appearance-panel`、`#theme-option-<id>`。
2. **拓宽设置窗口并优化视觉比例**（`app-settings.css`）：
   - 将 `.app-settings-dialog` 宽度从 `860px` 适度放宽至 **`min(940px, calc(100vw - 24px))`**，高度放宽至 **`min(680px, calc(100vh - 28px))`**，左侧导航栏保持 `192px`，右侧内容区从 ~`620px` 提升至 ~`700px`，让双列或宽行表单彻底舒展。
3. **7 个 Tab 专属语义图标**（`SettingsHubDialog.tsx`）：
   - `api`（API 设置）：钥匙图标
   - `translation`（翻译与 Agent）：译文/对话星标图标
   - `rendering`（渲染与排版）：版式网格/文档排版图标
   - `runtime`（运行与存储）：处理器/存储磁盘图标
   - `glossary`（词表）：书签词典图标
   - `appearance`（外观）：调色板图标
   - `update`（更新）：刷新/版本检查图标

### 2.2 统一表单原语体系（`OptionFields.tsx` + `credential-settings.css`）

重构 `OptionFields.tsx` 并为其补齐基于语义 CSS Token（`--ink`、`--muted`、`--line`、`--paper`、`--bg`、`--accent`、`--danger`、`--success` 等，**严格遵守 TSX 主题盲颜色棘轮规则，禁止硬编码色值**）的完整样式：

1. **`SettingSection`（分组卡片）**：
   - 统一卡片边框、圆角（`14px`）、浅底对比（`var(--paper)` / `var(--bg)`）、清晰的卡片标题栏（Title + 一行简明 Description）。
2. **`SettingSwitch`（现代开关行，替代丑陋原生 checkbox）**：
   - 保持内部 `<input type="checkbox">` 语义（确保 Playwright / Node 单测 `.checked`、`getByLabel` 100% 兼容），通过 CSS `appearance: none` 或视觉轨道+滑块实现 **现代胶囊开关（Pill Switch）**：左对齐「标题 + 可选副标题说明」，右对齐开关控件，整行支持 hover 高亮与键盘焦点环（`focus-visible`）。
3. **`SettingSelect` / `SettingNumber` / `SettingText`（上下或左文右控统一对齐）**：
   - 统一控件高度 `36px`、圆角 `10px`、等宽/一致字号 `13px`，右侧数值框带清晰范围/单位提示（如 `0.75–1.20`、`默认 0.95`、`0 = 自动`）。
   - 解决 `NumberField` 在输入框被用户临时清空（`valueAsNumber` 为 `NaN`）时可能触发 React 受控警告或提交 `NaN` 的边界问题：增加输入态缓冲或安全回退保护。
4. **`SettingDisclosure`（高级折叠区 `<details>` 美化）**：
   - 独立圆角折叠卡片，摘要栏带展开/收起指示箭头（`transition` 旋转）、右侧可选摘要角标（如「4 项高级微调」），展开后内部分隔线与统一栅格排布。
5. **统一底部动作栏与语义状态提示**：
   - `.capability-actions-bar`：左侧显示非默认计数/状态横幅（`role="status"` 常规/成功态、`role="alert"` 错误/风险警示态，带左边框或浅色提示条），右侧放置次按钮（`恢复默认` / `刷新`）与主按钮（`保存…`）。

### 2.3 各设置面板具体排版升级

| 面板 | 具体重构与交互改进 |
| --- | --- |
| **渲染与排版 (`RenderOptionsPanel.tsx`)** | 改为「**核心排版**（引擎 + 能力探针状态徽标、渲染模式、底本清理策略、目录/符号表原位替换）」、「**字体与版面微调**（中文字体族预设+提示、字号统一策略、字号/行距系数、PDF 压缩 DPI）」两张逻辑清晰的卡片，外加美化后的「**高级排版微调**」折叠区；底部固定整齐的「已自定义 N 项 · 恢复默认 · 保存渲染设置」动作栏。 |
| **翻译与 Agent (`TranslationOptionsPanel.tsx`)** | 分为「**翻译策略与规则**（记忆策略、规则模板、译后修复、保留标题不译开关、自定义规则文本域）」与「**多轮 Agent 精翻（实验性）**（引擎选择、条件展开子项、表格 Agent 开关、目录 Agent 开关与多模态警告条）」两张卡片，外加「**高级批处理参数**」折叠区；在顶部增加轻提示引导：“模型 Key、地址与采样温度/并发请前往「API 设置」调整”。 |
| **运行与存储 (`RuntimeOptionsPanel.tsx`)** | 「**运行时资产**」改为双列/结构化资产状态卡（思源宋体 / Typst 各占一卡片行，带清晰状态胶囊徽标：`已就绪` / `应用内置` / `缺失` / `下载中` + 进度条）；桌面模式下方的「**桌面本地运行环境**」使用现代开关行排布代理、流式、私网放行（带警示说明），并与「最大并发任务数」「缓存保留」「TTL」组成整齐栅格，动作区明确区分「保存配置」与「保存并重启本地后端」。 |
| **API 设置 (`CredentialsWorkbench.tsx` + `AiAskOptionsPanel.tsx` + `OcrProviderPanels.tsx`)** | 1. 将 `AiAskOptionsPanel` 美化为与上方卡片协调的独立折叠卡，并补充说明“本卡片由右侧「保存 AI 问答设置」单独保存，与上方「保存」互不冲突”；<br>2. 优化 `OcrProviderPanels.tsx` 中 Paddle VL-1.8 V4 折叠区与 `scan_ocr` 状态徽标，使用统一的开关行与风险警示条（不再挤成一团）；<br>3. 在 `TaskOptionsPanel.tsx` 底部增加轻提示，说明「翻译记忆 / 规则模板 / 多轮 Agent」位于左侧「翻译与 Agent」Tab。 |

---

## 3. 分阶段实施与验收计划（待你确认后执行）

| 阶段 | 内容范围 | 验收标准 |
| --- | --- | --- |
| **Step 1：默认配置优选调优** | 调整 `workflow-defaults.ts`（`DEFAULT_WORKERS = 0`）与 `runtime-settings.ts`（`derivedCacheRetentionDays = 14`、`deepseekStream = true`），同步更新对应前端/桌面单测与文档说明。 | `frontend test`、`desktop test` 与契约单测全绿。 |
| **Step 2：设置 UI 组件与样式重构** | 升级 `SettingsHubDialog.tsx`（窗口尺寸 + 7 个专属图标）、`OptionFields.tsx`（Switch/Section/Disclosure/Alert）、`RenderOptionsPanel.tsx`、`TranslationOptionsPanel.tsx`、`RuntimeOptionsPanel.tsx`、`AiAskOptionsPanel.tsx`、`OcrProviderPanels.tsx` 及 `app-settings.css` / `credential-settings.css`。 | 1. 0 硬编码盲颜色（通过 TSX 颜色棘轮与 token 检查）；<br>2. 0 Tailwind v4 动态类名拼接；<br>3. 既有 DOM 契约与组件测试全绿。 |
| **Step 3：构建同步与视觉审查** | 执行 `npm --prefix frontend run build`、`npm --prefix desktop run verify-frontend-sync`、`npm --prefix frontend run visual:check`；逐张人工核查优化后的全部设置页面截图确认无遮挡/溢出/错位后再更新视觉基线。 | `typecheck`、`frontend test`、`desktop test`、`verify-frontend-sync`、`visual:check` 全量通过。 |

---

## 4. 待确认事项

1. **3 项默认配置调整是否按此落盘**：
   - `DEFAULT_WORKERS`：`100` → **`0`**（自动并发）
   - `derivedCacheRetentionDays`：`0`（永久）→ **`14` 天**
   - `deepseekStream`：`false` → **`true`**
2. 确认后我将安排 Codex 按上述方案实施优化，并在全部测试与视觉检查通过后向你汇报验收。
