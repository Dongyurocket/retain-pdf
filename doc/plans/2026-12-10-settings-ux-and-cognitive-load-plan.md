> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/frontend/README.md`

# RetainPDF 全设置中心美观度与低心智负担优化计划方案（定稿）

> **文档性质**：已定案的全量 UI/UX 审计与分阶段实施计划（仅更新计划文档，当前未修改任何业务源码与构建产物）。  
> **创建日期**：2026-12-10（同日按已确认产品决策完成定稿）  
> **基线版本**：`main` @ `0d26530af`（`v5.0.2` 发布基线）  
> **已确认决策（2026-12-10）**：  
> 1. **API 地址展示方式**：**不折叠**。OCR 的「API 地址」与翻译模型的「基础 API 地址 / 完整请求地址」保持外露直填，通过重排字段顺序、精简提示文案与缩短占位符降低视觉干扰。  
> 2. **AI 问答独立模型保存策略**：**双向同步保存**。保留折叠卡内「保存 AI 问答设置」独立按钮（兼容既有组件测试），同时让上方主「保存」按钮同步持久化已修改的 AI 问答草稿，消除误点丢失改动。  
> 3. **任务选项中「自定义翻译规则」重复项**：**稳妥同步 + 快捷跳转**。本轮保留两处共享同一底层配置，明确标注同步关系，并提供一键跳转至「翻译与 Agent」入口。  
> 4. **词表 / 术语表命名**：全设置中心统一为 **「术语表」**（左导航、页头、卡片说明、按钮及任务选项标签全面对齐，同时保留 `data-settings-tab="glossary"` 与 `#glossary-btn` 契约）。  
> **审计范围**：`#app-settings-dialog` 全部 7 个设置 Tab（API 设置含任务选项与 AI 问答独立模型、翻译与 Agent、渲染与排版、运行与存储、术语表、外观、更新）及复用的「调整排版并原地重渲染」弹窗。  
> **核心目标**：在不破坏既有 DOM/组件测试契约的前提下，解决跨面板的**信息分层失衡、工程术语直出、控件风格分裂、图底对比不足、保存心智割裂**五类系统性问题，让日常配置一眼看懂、高级调参按需展开、全弹窗观感高度统一。

---

## 0. 全局审计总览（7 个 Tab + 原地重渲染弹窗）

在 `v5.0.1` / `v5.0.2` 完成基础字体按钮标尺拉齐与 `rpr_fit` 按需安装闭环后，逐页核查真实渲染截图（`frontend/tests/visual/baseline/settings-*.png`、`render-retry-options.png`）及对应源码，定位出 **5 类全站共性问题** 与 **各 Tab 具体痛点**：

| 设置页 / 弹窗 | 现状评级 | 核心问题摘要 | 优化优先级 |
| --- | --- | --- | --- |
| **API 设置 → OCR 卡片** | 痛点最集中 | 缺 Token 标签；高频/低频倒置；暴露 `use_layout_deform` / `layout_split_formula` / `ocr_crop` 变量名；旧原生 checkbox 与全站胶囊开关分裂；4 层嵌套圆角 + 孤字折行；4 个无默认值/单位的空白阈值未与开关联动；MinerU 裸 `<details>` 且残留无效的 `no_cache / cache_tolerance` 孤立说明；校验结果藏在 18px 圆点 tooltip 中。 | **P0** |
| **API 设置 → 翻译模型与接口** | 高频核心页 | `Base URL` + `Full URL` 配有 4 行偏长解释且中英括号重复，视觉较挤；placeholder 在窄列被截断；模型名无常用预设易手打拼错；校验详情/余额同样隐藏在 18px 圆点 tooltip 里。 | **P0** |
| **API 设置 → AI 问答独立模型** | 易误操作 | 折叠头徽标写死「默认复用翻译模型」（开启独立模型后仍不更新）；关闭开关时 4 个禁用输入框仍占位；裸 `<p role="status">` 空态占位；与上方主「保存」按钮形成双保存心智冲突。 | **P0** |
| **API 设置 → 任务选项** | 信息过载 + 割裂 | 与「翻译与 Agent」拆裂翻译配置且 `自定义翻译规则` 重复；所有下拉项带英文枚举前缀（`sci (...)`、`needed (...)`、`matched (...)`）；10 个平铺选择框无基础/进阶分层；重置按钮点击后无状态反馈。 | **P1** |
| **翻译与 Agent** | 空间浪费 + 噪音 | `700px` 宽窗格内单列超长下拉框拉满，首屏看不到下半区 Agent 选项；未开目录 Agent 也常驻多模态提示；`翻译批大小 / 分类批大小` 缺默认值与风险说明；缺「非默认计数」与「恢复默认」动作栏统一。 | **P1** |
| **渲染与排版（含原地重渲染弹窗）** | 轻度冗余 | 页头与表单首行重复说明“原地重渲染”；使用默认 `Typst` 时仍叠两块灰框展示 `rpr_fit` 未就绪与探测详情（原地重渲染弹窗里尤为喧宾夺主）；第 40 行残留裸 `<p role="alert">`；4 个高级文本框收缩系数无单位/默认引导且单列竖排；原地重渲染弹窗主按钮仍为 48px 过粗胶囊。 | **P1** |
| **运行与存储** | 整体较好，细节待齐 | 暴露 `TTL` 缩写；3 个开关行缺统一副标题插槽导致私网说明视觉脱节；动作栏靠左对齐（其余 Tab 均靠右对齐）；接入 3 个资产后 2 列网格出现 `2+1` 右下空洞。 | **P2** |
| **术语表（原“词表”） / 更新** | 门厅过简 + 命名不一 | 导航写「词表」、页头写「术语表」前后不一；「更新」Tab 仅放一颗孤立按钮，不直接展示当前版本与最近检查状态，多一次二层弹窗点击。 | **P2** |
| **外观** | 标杆体验 | 视觉直观、即时生效、无心智负担，无需改动。 | 保持 |

---

## 1. 五类跨页面系统性问题与统一设计标准

为避免“头痛医头、修完一页另一页又不一致”，先确立全设置中心统一遵循的 5 条体验与视觉规范：

### 1.1 控件原语彻底统一（消灭“两代 UI 同框”）
- **问题根因**：
  - [OcrProviderPanels.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx#L46-L62) 仍使用浏览器原生方框 checkbox（`.credential-option-checkbox`），而渲染/翻译/运行/AI 问答均已使用 [OptionFields.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/OptionFields.tsx#L68-L78) 的 `.setting-pill-switch`。
  - [OcrProviderPanels.tsx#L221](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx#L221) 的 MinerU 折叠区是裸 `<details>`（漏挂 `className="setting-disclosure"`）。
  - [AiAskOptionsPanel.tsx#L35](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/AiAskOptionsPanel.tsx#L35) 与 [RenderOptionsPanel.tsx#L39-L40](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RenderOptionsPanel.tsx#L39-L40) 仍残留裸 `<p role="status">` / `<p role="alert">`。
- **统一标准**：
  1. 全设置中心布尔开关一律采用胶囊开关行（`ToggleField` / 等效非受控 Switch 样式），并为 `ToggleField` 扩展可选 `description?: string` 副标题与紧凑模式，解决开关与其解释文案分离的问题。
  2. 所有折叠区统一使用 `.setting-disclosure`（单行短标题 + 右侧动态状态/计数角标），禁止在折叠区内再套第二层带边框圆角的 `<details>`（最多 2 层圆角：卡片 → 折叠区，内部分组用轻分隔线 + 缩进实现）。
  3. 所有状态/警告提示一律条件渲染 `<SettingAlert tone="...">`，禁止渲染空 `<p role="status" />`。

### 1.2 折叠区图底对比与数字输入框打磨
- **问题根因**：
  - [credential-settings.css#L1135](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/pages/home/credential-settings.css#L1135) 中 `.setting-disclosure` 底色为 `color-mix(in srgb, var(--bg) 55%, var(--paper))`，而内部输入框底色是 `var(--bg)`，导致未聚焦的输入框几乎融进容器底色（OCR 4 个变形阈值与渲染高级参数均出现“灰块无边界、聚焦突跳黑框”观感）。
  - `type="number"` 展示浏览器原生粗笨上下微调箭头（spinbutton），视觉生硬。
- **统一标准**：
  - `.setting-disclosure` 内部的 `input:not([type="checkbox"])`、`select`、`textarea` 统一使用 `background: var(--paper)` + `1px solid var(--line)`，建立清晰的“浅灰容器 + 亮底控件”层次。
  - 统一隐藏或弱化原生数字框 spinbutton 箭头，所有数字项通过 `placeholder` 或副标题标明默认值与允许范围。

### 1.3 语义化警示色（修复经典主题下警告条“灰扑扑”）
- **问题根因**：
  - [credential-settings.css#L1215-L1219](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/pages/home/credential-settings.css#L1215-L1219) 中 `.setting-alert-warning` 使用 `var(--accent)` 混色，在默认 `classic` 黑白主题中 `--accent` 为深灰/黑色，混出的警告条与普通灰框无异，缺乏性能风险辨识度。
- **统一标准**：
  - 在 5 套主题样式（`frontend/src/styles/themes/*.css` 及 `_contract.css`）补齐语义令牌 `--warning` 与 `--warning-bg`（暖琥珀系，亮/暗主题均保证 AA 对比度，严格遵守 TSX 零硬编码色值棘轮规则）。
  - `.setting-alert-warning` 采用 `border-left: 3px solid var(--warning)` + 柔和暖底 + 前置 `⚠` 语义视觉标记；支持可选行内操作插槽（如「一键关闭跨页项」），让警告可立即化解。

### 1.4 文案去工程化与“人话优先”原则
- **统一标准**：
  1. **禁止向最终用户直出内部代码变量名**：清理 `use_layout_deform`、`layout_split_formula`、`ocr_crop`、`direct_typst` 等直出字段名，改用自然中文描述（对必须保留向后兼容测试断言的字段，按 §3 同步更新测试或通过语义属性承载）。
  2. **清理下拉选项中的英文枚举前缀**：如将 `sci (学术科技专业模式，默认)` 简化为 `学术科技模式（默认）`，`needed (按需上下文，默认推荐)` 简化为 `按需注入前文（推荐）`，`TTL` 改为 `缓存保留时长`。
  3. **有默认值和范围的数字框必须明示**：不再出现“光秃秃的空白数字框”，统一标明留空默认行为、单位或推荐范围（如 `留空自动`、`0–1`、`默认 0.95`、`默认 8 句/批`）。

### 1.5 底部动作栏与信息层级统一
- **统一标准**：
  - **高频基础项置顶、低频/中转/专家项默认折叠**：普通用户打开任意 Tab，首屏只需面对 2–4 个真正需要决定的配置项。
  - **底部动作栏右对齐统一**：所有带保存的面板统一使用 `.capability-actions-bar`（左侧放非默认计数徽标/轻状态，右侧依次放次按钮「恢复默认」+ 主按钮「保存…」），修复「运行与存储」按钮靠左与「翻译与 Agent」缺重置按钮的不一致。

---

## 2. 逐 Tab 详细诊断与改造方案

### 2.1 「API 设置」→ OCR 卡片（[OcrProviderPanels.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx)、[providers.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/providers.ts)）

#### 已核查问题
1. **Token 输入框缺失字段标题**：第 185–202 行 `<label>` 内直接渲染密码框，没有可见的 `Access Token` 标签，填完后仅剩一排黑点。
2. **主次倒置 + 检测动作过远**：极低频的 `API 地址` 占在顶部第二位；`检测 Paddle` 按钮在整张卡片最底端，展开高级参数后与 Token 隔开一屏，且校验结果文字藏在 18px 圆点 `title` 里（用户不悬停就看不到具体报错）。
3. **代码变量名直出 & 冗余作用域提示**：直接显示 `use_layout_deform 与 layout_split_formula 仅在 PaddleOCR-VL-1.8（DocLayoutV4）生效`（选 VL-1.8 时还提醒仅 VL-1.8 生效）和 `扫描件公式编号识别（ocr_crop）`。
4. **旧原生 checkbox + 开关无分组 + 警告打断列表且不可一键解决**：6 个原生复选框挤成竖列，VL-1.8 跨页警告插在列表正中间，只提示约 100× 耗时风险，未提供快捷关闭按钮。
5. **4 层嵌套圆角 + 孤字折行 + 黑盒阈值不联动**：
   - `PaddleOCR 版面（DocLayoutV4）与后处理参数` 在窄列里被折成两行，最后一个“数”字单独掉行；
   - 内层 `<details>版面变形阈值</details>` 再套一层圆角边框，且关掉「版面变形检测」时依然显示；4 个阈值输入框无单位、无 `placeholder`、单列竖排拉爆左栏高度，导致与右侧 DeepSeek 卡片严重高低失衡。
6. **MinerU 分支遗漏缺陷**：
   - 第 221 行 `<details>` 漏写 `className="setting-disclosure"`；
   - 第 222 行提示 `no_cache / cache_tolerance 仅远程 URL 生效`，但 [providers.ts#L180-L185](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/providers.ts#L180-L185) 的 `MINERU_ADVANCED_OPTIONS` 中**根本没有这两个字段**，属于历史残留的孤立误导提示；
   - `禁用公式识别` / `禁用表格识别` 采用反向否定勾选语义，认知成本高。
7. **底部 `ocr_crop` 死胡同提示**：常驻在「检测 Paddle」正上方，仅标“未安装可选组件”，无用途解释也无安装指引。

#### 改造设计
1. **精简核心主区并理顺优先级（API 地址不折叠，重排顺位）**：
   - 字段顺序调整为：`OCR 引擎` → `Access Token`（补齐可见标题 + 右侧行内「获取 Token」链接）→ `模型`（给选项加直白后缀，如 `PaddleOCR-VL-1.6（稳定默认）`、`PaddleOCR-VL-1.8（新版版面）`）→ `API 地址`（**保持直接可见不折叠**，收短提示为单行 `留空使用官方公共端点`，减少视觉占位）。
   - 将「检测连接」按钮与可读的一行内联反馈（如 `✓ Token 有效` / `! Token 无效`，仍保留 `#browser-paddle-validation` id 与 `title` 契约）移至卡片头部右侧或 `API 地址` 下方、高级折叠区上方，形成“填凭据与地址 → 一键测连通”的紧凑闭环，不再被高级参数推到整屏最底端。
2. **重构高级折叠区（最多 2 层圆角、零孤字）**：
   - 标题精简为单行：`高级参数` + 右侧动态角标（VL-1.8 显示 `DocLayoutV4`、其余 VL 显示 `识别与后处理`、有自定义项时附计数）。
   - 所有布尔项改为紧凑型胶囊开关行（保留 `<input type="checkbox">` id 与非受控 `ref` / `data-option-present` 契约），按语义分成两组（用轻分隔线 + 小组标题，不套二层边框）：
     - **版面与识别增强**（VL-1.8 下含「版面变形检测」「独立公式拆分」「印章识别」，各附极短人话副标题）；
     - **跨页后处理**（`跨页重组`、`跨页合表`、`标题层级重建`；VL-1.8 下小组标题标注 `VL-1.8 建议关闭`）。
   - 警告条紧贴「跨页后处理」组底部，使用新暖琥珀警示样式，并附轻量按钮 **「一键关闭跨页项」**（点击同步将 3 个 checkbox 置为 `false` 并触发 `changed`）。
   - **变形阈值条件联动 + 2×2 网格**：仅在勾选「版面变形检测」时展示（取消内层 `<details>` 圆角框，改为轻缩进参数组 + 2×2 双列网格），顶部一句「留空均使用模型默认阈值」，每框补齐范围/单位 `placeholder`（如 `0–1，留空自动`、`角度，留空自动`）。
3. **清理 MinerU 与 `ocr_crop` 遗留**：
   - MinerU 折叠区补齐 `className="setting-disclosure"`，删除不存在字段的 `no_cache / cache_tolerance` 孤立文案；为「禁用公式/表格识别」补充清晰副标题（避免破坏 `browser-mineru-option-disableFormula` 契约 ID 的同时降低理解成本）。
   - 将 `扫描件公式编号增强` 移入高级折叠区底部，文案去代码名并说明可选属性（`扫描件公式编号增强：未启用（可选，不影响常规翻译）`）。

---

### 2.2 「API 设置」→ 翻译模型与接口卡片（[DeepSeekPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/DeepSeekPanel.tsx)）

#### 已核查问题
1. **双地址暴露造成心智负担**：`基础 API 地址 (Base URL)` 与 `完整请求地址 (Full URL，可选)` 以及 4 行说明文字占满卡片下半区，90% 使用 DeepSeek 官方接口的用户不需要关心中转拼接规则；`Full URL` 的 placeholder 在窄列被硬截断（`.../v1/chat/c`）。
2. **标签中英括号冗长**：`模型名称 (Model)`、`API 密钥 (API Key)` 等重复标注增加视觉杂乱。
3. **纯手打模型名易出错**：没有常用模型快捷候选（如 `deepseek-chat`、`deepseek-reasoner`、`deepseek-flash`）。
4. **检测状态与余额藏在 tooltip**：`#browser-deepseek-validation` 仅渲染 18px 圆点，校验成功后的 `余额 CNY 88.00` 或失败原因不悬停就看不见。

#### 改造设计
1. **与左卡（OCR）保持对称直出（双地址不折叠，精简标签与提示）**：
   - 字段顺序与左卡节奏对齐：**模型名称**（附加 `<datalist>` 常用官方模型预设，如 `deepseek-chat`、`deepseek-reasoner`、`deepseek-flash`，仍支持任意自定义模型名）→ **API 密钥**（配右侧「获取 Key」链接）→ **基础 API 地址**（**保持直接可见不折叠**）→ **完整请求地址（可选）**（**保持直接可见不折叠**）。
   - 去掉标签冗余英文括号（如 `模型名称`、`API 密钥`、`基础 API 地址`、`完整请求地址（可选）`）；
   - 缩短 `Full URL` 占位符防止窄列截断（如 `留空则使用基础地址`），并将两条双行说明精简为各一行直观短提示（`自动拼接 /chat/completions；自定义地址不查官方余额`、`填写后优先请求该完整端点`），大幅减轻视觉压迫感。
2. **检测结果内联可见**：
   - 将 **检测 DeepSeek** 旁边的校验结果从“仅 18px 图标 + hover tooltip”升级为 **图标 + 一行简明内联结果文字**（成功时直接展示余额，错误时直接显示简要原因），同时完整保留 `#browser-deepseek-validation` id、`title` 与低余额充值链接契约。

---

### 2.3 「API 设置」→ 阅读 AI 问答独立模型（[AiAskOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/AiAskOptionsPanel.tsx)）

#### 已核查问题
1. **状态徽标写死失真**：第 23 行写死 `<span className="setting-disclosure-badge">默认复用翻译模型</span>`，即便用户开启独立模型并保存后，角标依然显示“默认复用翻译模型”。
2. **关闭态暴露 4 个灰色禁用框**：`useSeparateModel === false` 时仍渲染整个 2×2 `<fieldset disabled>`，制造无效视觉噪音。
3. **双保存心智冲突**：紧挨着上方主「保存」按钮下方，用户改完 AI 问答极易误点上方黑色大按钮导致未保存。
4. **细节瑕疵**：第 35 行裸 `<p role="status">{status}</p>` 空态占位；4 个输入框缺 `placeholder`；按钮贴在输入框下缺乏 `.capability-actions-bar` 呼吸感。

#### 改造设计
1. **动态状态角标**：开启时显示 `已启用独立模型`（高亮态），关闭时显示 `复用翻译模型`。
2. **条件展开表单**：仅当 `value.useSeparateModel === true` 时渲染 4 个独立凭据框（关闭时只留简洁的一行说明 + 开关，清爽无噪音）；同时给 4 个输入框补上简洁 `placeholder`，并将 `AI Full URL` 标注为「可选，优先于 Base URL」。
3. **视觉隔离、统一动作栏与主保存双向同步**：
   - 底部按钮放入标准 `.capability-actions-bar`（右对齐，保留「保存 AI 问答设置」独立保存入口以兼容独立操作与既有测试）；
   - **主保存同步落盘**：在 `CredentialsWorkbench` 与 `AiAskOptionsPanel` 之间建立轻量草稿同步回调（如可选 `flushRef`；独立挂载测试时无父级亦可自洽运行），点击上方主「保存」按钮时自动将已修改的 AI 问答草稿一并持久化并触发 `notifyCredentialsChanged()`，同时文案更新为“点击此处可单独保存；点击上方「保存」也会同步保存本区改动”，彻底消灭误点丢改动；
   - 将第 35 行裸 `<p role="status">` 改为条件渲染的 `<SettingAlert tone={...}>`。

---

### 2.4 「API 设置」→ 任务选项子 Tab（[TaskOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/TaskOptionsPanel.tsx)、[model-constants.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/model-constants.ts)）

#### 已核查问题
1. **与「翻译与 Agent」割裂 + 字段重复**：`自定义翻译规则` 在两处同时存在；上下文策略、词表注入、翻译专业模式留在「API 设置 → 任务选项」，而翻译记忆、规则模板、译后修复在「翻译与 Agent」，靠静态提示条互相指路。
2. **下拉文案充斥英文枚举前缀**：`sci (...)`、`precise (...)`、`fast (...)`、`needed (...)`、`matched (...)`、`direct_typst`、`auto / disabled / low / medium / high`、`Temperature` / `Top P` / `Workers` / `Prompt Guidance`，增加阅读噪音。
3. **10 个下拉项全部平铺无分层**：低频的 `Top P`、`单次请求超时`、`网络错误重试次数` 与高频的 `翻译专业模式`、`思考强度`、`公式模式` 占据同等视觉权重；且卡片网格在 `#app-settings-dialog` 下 3 张卡排布不均。
4. **重置按钮无反馈**：点击 `重置翻译参数为默认值` 后无任何确认/待保存提示。

#### 改造设计
1. **选项文案全面去枚举化并统一「术语表」命名**（修改 [model-constants.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/model-constants.ts) 展示 `label`，不改 `value` 契约）：
   - 例：`学术科技模式（默认）`、`精细翻译`、`快速通用`、`直出公式（推荐）`、`占位保护`、`自动并发（默认）`、`按需注入前文（推荐）`、`智能匹配术语表（默认）`、`跟随模型默认 / 关闭思考 / 轻度思考 / 中度思考 / 深度思考`。
   - 字段标签去掉冗余英文括号（如 `采样温度`、`思考强度`、`并发请求数`、`公式模式`、`术语表注入策略`）。
2. **分层与栅格均衡**：
   - 将「常用任务参数」（翻译模式、公式模式、思考强度、并发数、上下文策略、术语表注入策略）排成均衡 2 列；
   - 将极少调整的「采样与网络容错」（温度、Top P、超时、重试次数）收进 `.setting-disclosure` 折叠区（摘要角标提示 `默认推荐` 或自定义数），页面高度与认知负荷双降。
3. **重置反馈与重复字段稳妥同步引导**：
   - 点击「重置翻译参数为默认值」后显示轻提示 `<SettingAlert>`（“已恢复推荐默认值，点击下方「保存」生效”）；
   - 「自定义翻译规则」卡片保留共享同一底层配置，明确标注“与「翻译与 Agent」中的自定义翻译规则同步共用”，并把底部的静态 `.setting-guidance` 升级为带可点击跳转按钮的轻引导（点击直接切到左侧「翻译与 Agent」Tab）。

---

### 2.5 「翻译与 Agent」Tab（[TranslationOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/TranslationOptionsPanel.tsx)）

#### 已核查问题
1. **单列超宽表单，首屏效率低**：在 `700px` 宽内容区里所有短下拉框横向拉满，导致「多轮 Agent 精翻」被挤到视口下半区以下，必须滚动才能看全。
2. **无关提示常驻**：第 53 行“模型辅助目录识别需要支持视觉输入的多模态模型……”在未开启「启用目录与符号表专项 Agent」时依然常驻占用 2 行。
3. **高级参数黑盒**：`翻译批大小`、`分类批大小` 仅展示数字框，未说明默认值（`8` / `12`）与调大/调小的权衡。
4. **底部动作栏与「渲染与排版」不统一**：缺少非默认计数徽标与「恢复默认」按钮；顶部指路条只是死文本，不能一键跳转到「API 设置」。

#### 改造设计
1. **紧凑双列字段栅格**：
   - 「翻译策略与规则」卡片内：`翻译记忆` + `专业规则模板` 并排一行，`译后修复` + `保留原文章节/文档标题不译` 紧凑排布，下方全宽放置 `自定义翻译规则`（加简洁 `placeholder`），整体高度缩短约 35%，首屏可完整浏览「多轮 Agent 精翻」。
2. **条件披露说明 & 开关副标题**：
   - 为「先通读后翻译」「启用翻译审校」「表格专项 Agent」「目录与符号表专项 Agent」补充一句话副标题说明适用场景与耗时代价；
   - 仅当 `options.toc === "agent"` 时再显示目录多模态辅助说明（选 `model` 时用温和警示强调需视觉模型）。
3. **高级参数补解释 + 2 列网格**：`翻译批大小（默认 8）`、`分类批大小（默认 12）` 并排 2 列，补一行简明说明（每批打包段落数，过大可能增加格式错位风险）。
4. **交互闭环对齐**：顶部引导条增加「前往 API 设置」快捷按钮；底部 `.capability-actions-bar` 补齐 `默认参数 / 自定义 N 项` 徽标与「恢复默认」按钮。

---

### 2.6 「渲染与排版」Tab 与 原地重渲染弹窗（[RenderOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RenderOptionsPanel.tsx)）

#### 已核查问题
1. **首屏说明重复**：页头副标题已写“已有译文也可原地重渲染”，表单第 113 行紧接着又写一行“适用于后续任务；已有译文可通过‘调整排版’原地重渲染”。
2. **`rpr_fit` 未就绪状态占位过重**：默认已选且正常的 `Typst` 下方连续叠放两个灰框（`rpr_fit 暂未就绪，请使用 Typst。` + `> 环境探测详情`），视觉上很像报错，在「调整排版并原地重渲染」弹窗（`render-retry-options.png`）中更是喧宾夺主。
3. **裸 `<p role="alert">` 残留**：第 39–40 行未使用 `<SettingAlert tone="error">`。
4. **术语与数值缺上下文**：`rpr_fit` 无通俗定位；`正文字号系数` / `正文行距系数` 缺少推荐范围提示；高级区 4 个 `文本框水平/垂直收缩` 与 `密集文本框水平/垂直收缩` 单列竖排且无单位/作用说明。
5. **原地重渲染弹窗按钮过粗**：`render-retry-options.png` 底部全宽按钮高达 `48px`，与设置中心统一的 `34px` 按钮尺度不协调。

#### 改造设计
1. **去重首行说明**：删除第 113 行冗余段落（信息已完整覆盖在 `PaneHead`）。
2. **收拢 `rpr_fit` 未就绪提示（严守 `rprReason` DOM 可测契约）**：
   - 为引擎选项补充直白后缀：`Typst（默认，稳定推荐）`、`rpr_fit（实验性精准版面引擎，不可用）`。
   - 将两块分离的灰框合并为**单行紧凑提示 + 内嵌可展开详情**（例如单层 `.render-probe-details` 摘要直接写 `rpr_fit 暂未就绪（当前使用 Typst）· 查看探测原因`，展开后显示 `{rprReason}`——体积砍半、不再像报错、同时 100% 保留 `document.body.textContent.includes("缺少 Node")` 测试契约！）。
   - 在 `compact` 模式（原地重渲染弹窗）中，当当前选中 `Typst` 时进一步收窄该条为极轻量的单行折叠提示；同时将第 40 行改为 `<SettingAlert tone="error">`。
3. **数值提示与 2×2 高级网格**：
   - `正文字号系数` / `正文行距系数` 附轻提示（如 `默认 0.95`、`默认 1.08`）；
   - 高级折叠区内的 4 个收缩系数改为 **2×2 紧凑双列网格**，并加一句总说明（微调译文框相对原框的内边距收缩，留默认即可）。
4. **统一原地重渲染弹窗按钮尺度**：收敛为 `36px` / `13px` 协调高度，不再出现 48px 巨型黑条。

---

### 2.7 「运行与存储」Tab（[RuntimeOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RuntimeOptionsPanel.tsx)）

#### 已核查问题
1. **专业缩写与开关说明脱节**：`翻译 / 领域 / Agent 缓存 TTL` 暴露 `TTL` 缩写；3 个开关行中只有第 3 个下面跟了一段独立 `<p>`，间距上容易误看成下方数字网格的说明。
2. **动作栏对齐方向不一致**：`.runtime-actions` 靠左对齐，与其余设置 Tab 的右对齐保存栏不统一。
3. **3 资产卡片出现 `2+1` 空洞**：纳入 `rpr_fit` 后共 3 张资产卡，2 列网格下第二行右侧留白明显。

#### 改造设计
1. **文案自然化 + 开关内嵌副标题**：
   - `翻译 / 领域 / Agent 缓存 TTL` → `翻译与 Agent 缓存保留`；
   - 3 个 `ToggleField` 均使用新 `description` 插槽（例如流式请求附“长段落翻译更稳定，推荐开启”；私网连接附“仅用于本机/局域网 Ollama 或自建 OCR 服务”），删除游离的独立说明段落。
2. **统一动作栏与 3 列资产卡**：
   - 底部动作栏统一改为右对齐（次按钮 `仅保存` / `保存运行设置` + 主按钮 `保存并重启本地后端服务`，保留原按钮文案兼容测试）；
   - `.runtime-assets-grid` 在宽屏下根据卡片数自适应（`repeat(auto-fit, minmax(195px, 1fr))`），2 张时等分 2 列、3 张时自动平铺 3 列，彻底消除右下空洞。

---

### 2.8 「术语表」「更新」「外观」三个轻量 Tab（[SettingsHubDialog.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/SettingsHubDialog.tsx)、[AppUpdateBanner.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/app-update/AppUpdateBanner.tsx)）

#### 已核查问题
1. **导航与页头命名冲突**：左侧导航叫「词表」（[SettingsHubDialog.tsx#L131](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/SettingsHubDialog.tsx#L131)），右侧页头却叫「术语表」（[SettingsHubDialog.tsx#L141](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/SettingsHubDialog.tsx#L141)），说明正文与按钮又切回「词表 / 打开词表」（已核查 `frontend/tests/` 仅按 `#glossary-btn` 与 `data-settings-tab="glossary"` 断言，其余模块如 `GlossariesDialog` 均已叫「术语表」）。
2. **「更新」Tab 信息过空**：右侧窗格只显示一颗孤立的「检查更新」按钮，连**当前版本号**都不直接展示，必须再点开二层弹窗才能看到。
3. **「外观」Tab**：体验已很优秀，保持不变。

#### 改造设计
1. **全设置中心统一命名为「术语表」**：
   - 左侧导航标签：`术语表`（保留 `data-settings-tab="glossary"`）；
   - 页头标题与说明：`术语表`；卡片说明文案与按钮文案统一改为 `术语表决定翻译时的固定译法与保留词...`、`打开术语表`（保留 `#glossary-btn`）；
   - 任务选项中的「术语词表注入策略」同步统一为 `术语表注入策略`。
2. **充实「更新」Tab 信息卡**：
   - 在 [AppUpdateBanner.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/app-update/AppUpdateBanner.tsx) 的 Tab 内入口处，将孤立按钮升级为一张结构化版本状态卡（复用 `.credential-card` / `.setting-section` 规范）：直接展示 **当前版本号**、**最近检查状态/新版本角标**、以及原来的 `#app-update-btn`（「检查更新 / 查看更新详情」）按钮，无需多点一层就能看到当前版本，同时完整保留 `#app-update-dialog` 契约。

---

## 3. 测试契约保护与同步清单

实施时必须严格守住以下 DOM / 组件测试契约，并在文案 intentionally 优化时同步更新对应测试断言（禁止静默跳过）：

| 测试文件 | 必须保持的硬契约 | 需同步核对/更新的文案断言 |
| --- | --- | --- |
| [credentials-dialog-component.test.mjs](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/tests/credentials-dialog-component.test.mjs) | `#app-settings-dialog`、`#browser-credentials-dialog`（`setupMode` 独立小窗样式不受影响）、全部 `CREDENTIAL_DOM_IDS`（含 `#browser-paddle-token`、`#browser-paddle-validate-btn`、`#browser-paddle-validation` `.title`/`.is-valid`/`.is-error`、`#browser-api-key`、`#browser-deepseek-validation`、`#browser-deepseek-top-up-link`、`#browser-mineru-option-*`、`#glossary-btn`、`#app-update-btn`） | 无（保留原有 id 与 `title` 语义，新增内联可见文案不影响原有断言） |
| [phase1-options-component.test.mjs](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/tests/phase1-options-component.test.mjs) | `probe.count() === 1`、`document.body.textContent.includes("缺少 Node")`、`compact` 模式保留字号/行距系数、`aria-label` 字段映射 | **L322–325**：若将 Paddle 折叠标题简化为 `高级参数` 并移除 `use_layout_deform`/`layout_split_formula` 英文变量名直出，需同步更新该单测断言为新文案/徽标契约 |
| [phase2-components.test.mjs](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/tests/phase2-components.test.mjs) | `browser-paddle-option-merge_tables` 默认值与切换逻辑、`data-option-present` 缺省不落盘、阈值草稿保存、`PP-StructureV3` 隐藏无效控件 | **L71 / L80**：保留性能风险告警核心语义（`≥2 页`/`100×`/`CPU` 或同步更新正则）；若移除 `ocr_crop` 英文括号，同步更新 L80 断言 |
| [phase3-components.test.mjs](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/tests/phase3-components.test.mjs) | `NumberField` 空草稿防 `NaN`、`SettingAlert` 四态 `role`、Runtime 资产轮询与单卡安装、`AiAskOptionsPanel` 独立保存与事件派发 | 若 `AiAskOptionsPanel` 开启开关前隐藏 `<fieldset>`，注意测试 L161 已是先点击开关再填 4 项，**天然兼容**；按钮文案「保存 AI 问答设置」「下载 / 重试缺失资产」「安装 rpr_fit」保持不变 |
| [visual-check.mjs](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/scripts/visual-check.mjs) | `settings-ocr-v4`、`settings-ai-model`、`settings-translation`、`settings-rendering`、`settings-runtime`、`settings-desktop-runtime`、`render-retry-options` 及卡片防溢出断言 | 展开态选择器如依赖 `> details` 需同步核对；全量人工审图通过后再 `--update` 基线 |

---

## 4. 分阶段实施路线与验收标准

### Phase A：公共原语与主题视觉令牌补齐（全站底座）
- **涉及文件**：
  - `frontend/src/styles/themes/{_contract,classic,jiangnan,mojia,night,seacliff}.css`
  - `frontend/src/styles/pages/home/credential-settings.css`、`app-settings.css`
  - [OptionFields.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/OptionFields.tsx)
- **内容**：
  1. 补齐 5 套主题的 `--warning` / `--warning-bg` 语义令牌，升级 `.setting-alert-warning`（暖琥珀 + 左色条 + 图标 + 可选右侧操作槽）；
  2. 修复 `.setting-disclosure` 内部输入框/下拉框底色（`var(--paper)`）与清晰边框，弱化原生数字框箭头；
  3. 扩展 `ToggleField` 支持可选 `description` 副标题与紧凑行样式；新增可复用非受控开关行样式供 `OcrProviderPanels` 使用。
- **验收**：5 套主题下警告条与折叠区输入框对比度清晰；通过 TSX 主题盲颜色棘轮与 Tailwind v4 类名检查。

### Phase B：API 设置全域精修（OCR + 翻译模型 + AI 问答 + 任务选项）
- **涉及文件**：
  - [OcrProviderPanels.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx)、[providers.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/providers.ts)
  - [DeepSeekPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/DeepSeekPanel.tsx)
  - [AiAskOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/AiAskOptionsPanel.tsx)
  - [TaskOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/TaskOptionsPanel.tsx)、[model-constants.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/model-constants.ts)
- **内容**：
  1. 落地 §2.1–§2.4 全部重构（OCR 保持 `API 地址` 外露、重排核心顺位 + 中/顶部检测内联闭环 + 单层高级区 + 胶囊开关分组 + 警告一键关闭 + 变形阈值条件联动 2×2 网格 + MinerU 清理；DeepSeek 保持双地址外露、精简提示防截断 + 模型预设 + 内联校验余额/报错；AI 问答动态角标 + 条件展开 + 与主「保存」双向同步；任务选项去英文枚举前缀 + 基础/进阶分层 + 重置反馈 + 跨 Tab 同步提示与跳转）。
- **验收**：默认折叠态下左右两张 API 卡片高度基本对齐、首屏清晰；主「保存」能同步落盘 AI 问答改动且独立按钮继续有效；`#browser-credentials-dialog` 首次配置门小窗不受破坏；同步更新后的组件测试全绿。

### Phase C：翻译、渲染、运行与轻量 Tab 体验收口
- **涉及文件**：
  - [TranslationOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/TranslationOptionsPanel.tsx)
  - [RenderOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RenderOptionsPanel.tsx)
  - [RuntimeOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RuntimeOptionsPanel.tsx)
  - [SettingsHubDialog.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/SettingsHubDialog.tsx)、[AppUpdateBanner.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/app-update/AppUpdateBanner.tsx)
- **内容**：
  1. 落地 §2.5–§2.8（翻译 2 列紧凑网格 + 条件提示 + 跨 Tab 快捷跳转 + 重置/非默认徽标；渲染去重说明 + 合并 `rpr_fit` 单层提示 + 2×2 收缩网格 + 原地重渲染按钮尺度拉齐；运行与存储开关副标题 + 右对齐动作栏 + 3 卡自适应网格；术语表命名统一 + 更新版本状态卡）。
- **验收**：
  - `npm --prefix frontend run build`、`typecheck`、`test` 全量通过；
  - `npm --prefix desktop run verify-frontend-sync` 与 `npm --prefix desktop test` 通过；
  - `npm --prefix frontend run visual:check` 生成全部设置截图，逐张人工审图确认 5 项视觉指标（无溢出、无孤字折行、图底对比清晰、左右列均衡、警告色辨识度高）后再更新基线。

---

## 5. 已定稿决策清单

| 编号 | 决策项 | 定稿结论 | 落地落点 |
| --- | --- | --- | --- |
| **1** | **API 地址展示方式** | **不折叠**（直接外露） | OCR 卡片按 `引擎 → Token → 模型 → API 地址 → 检测` 排布；DeepSeek 卡片保持 `基础 API 地址` 与 `完整请求地址（可选）` 外露，精简标签与单行短提示、缩短 placeholder 防截断。 |
| **2** | **AI 问答独立模型保存** | **双向同步** | 保留折叠卡内「保存 AI 问答设置」独立按钮，同时让 `CredentialsWorkbench` 主「保存」按钮同步落盘已修改的 `aiAskConfig` 草稿。 |
| **3** | **重复的「自定义翻译规则」** | **稳妥同步 + 快捷跳转** | 保留任务选项与「翻译与 Agent」共享同一配置，清晰标注同步关系并提供一键跳转至「翻译与 Agent」按钮。 |
| **4** | **词表 / 术语表命名** | **全设置中心统一为「术语表」** | 统一左导航、页头、启动卡说明/按钮及任务选项标签，严守 `data-settings-tab="glossary"` 与 `#glossary-btn` 契约。 |

> **下一步**：待你下达开始实施指令后，按 Phase A → Phase B → Phase C 顺序推进代码改造，并完成前端构建、组件单测、桌面同步校验及视觉回归逐图人工核验。
