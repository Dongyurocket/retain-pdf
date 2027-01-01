> Status: Code-Complete & Verified (v2 — 已完成全栈实施与 Codex 两轮终验全部 11 项残余收口) | Scope: RetainPDF Lite 全栈架构、排版保留质量、翻译质量、UI 美观度与交互体验深度审阅与优化方案 | Baseline: `91639a96f` (`lite-v1.0.1-1-g91639a96f`，标签 `lite-v1.0.1` 对应 `c44df1305`)

# RetainPDF Lite 全栈深度审阅与优化实施方案（v2 立项修订版）

> **最终实施与独立验证摘要（2027-01-02）**：
> - **全栈落地 + 两轮 Codex 独立终验缺陷 100% 收口**：已完成首轮全栈落地、Codex 首轮审核全部 9 组阻断缺陷 + P1 回归修复，以及 Codex 二轮终验检出的全部 **11 项边缘残余**（独立 OCR `-ocr` 统一保留与空归属防误取消、强删超时保留 PID 防二次绕过、持久化 `pid_created_at` 与 Windows 重启恢复禁杀未登记进程、桌面自动清理强制完整 `runtime_id`+`counts_valid`+`db==="ok"`、主进程与前端 `renderConfig` 全递归敏感项清理 + 外部复用后端持久 `pendingRestartRequired`、`render_config.previous.meta.json` + `rendered/reader-layout.previous`/`.absent` 跨引擎原子回滚与链接/布局失败传播、MCP 重发现失败零回退旧地址与严格健康识别、`shutdown_noise` 严检归属、资产锁心跳防空读与检错、双价格 `$100...$200` 间合法 JSON 零误修、`books.rs` 精确调用基线）。
> - **本地独立全栈自动化门禁 100% 通过（合计 3,419 项通过，0 失败）**：
>   - **格式与架构守卫**：`git diff --check HEAD` exit 0；`check_architecture.py` 通过（5 类守卫 + `books.rs: 1` 精确基线）；`check_pipeline_architecture.py` 与 `sync_python_requirements.py --check` 通过；
>   - **Rust API**：`cargo test` **564 passed, 0 failed**（零编译警告）；
>   - **Python 流水线 & Agent**：`translation-agent` **153 passed**；全量 `run_python_tests.py` **1,696 passed, 2 skipped, 0 failed**；
>   - **MCP 双端**：`mcp/test_retainpdf_mcp.py` **22 passed**；`mcp/node` **10 passed**（`server.cjs` 174.9 KB，42/42 对齐）；
>   - **Frontend & Desktop**：`typecheck`、`build`、`frontend test` **911 passed, 0 failed**；`desktop sync-frontend`、`verify-frontend-sync`、`desktop test` **63 passed, 0 failed**；`css-color-literals-baseline.json` 归零至 **0**。
> - **仍属外部实机/发版阶段的验证边界**：Chromium 浅色/`night`/Portal/FAB 视觉截图基线刷新、真实长文档滚动内存峰值、MinerU/Paddle 真实黄金 PDF 目视抽检、PaperQuay 10 接口真实联调、Windows NSIS 安装/升级/卸载与 Lite+Classic 真实双启验收。

## 1. 执行摘要、审阅方法论与交付总策略

### 1.1 三轮审阅与交叉实证过程

本方案基于当前工作区 `HEAD`（`91639a96fa45c45142af6033bb22a0e6e1cccf72`，与 `lite-v1.0.1` 标签 `c44df1305` 仅差 README 与桌面包元数据），在 `2026-12-29` 完成 `B0–B6` 双轨实施后的代码上，先后经过**三轮只读、源码级对抗审阅**（全程未修改任何仓库业务代码）：

1. **第一轮（Gemini 5 路并行专项探查）**：`render-auditor`、`trans-auditor`、`backend-auditor`、`ui-auditor`、`ux-auditor` 独立审计五大领域，共提出 **85 项业务发现 + 8 项架构守卫盲区**（合计 93 项）。
2. **第二轮（Gemini 3 路并行对抗核验）**：`core-verifier`、`sys-verifier`、`web-verifier` 逐行复核源码路径与调用链，剔除误报与死类引用，并挖出多处跨层交接缺陷。
3. **第三轮（Codex `auto/gpt-6.3-astra` 独立 Red-Team 复核 + 主审二次抽核）**：针对 v1 方案开展隔离内存复现（Python 内存样例、Node/JSDOM 模拟桌面桥接、合成 PDF 缓存传输样例）并直接对照 `C:\dev\PaperQuay` 生产消费者核验。本轮额外挖出 **3 项阻断级桌面端 P0 遗漏**、**2 项高危 P1 遗漏**，否决/收窄了数处过度放大或误判项，并拦截了 **6 处直接落地会导致严重回归的修复设计陷阱**。

> **与 `2026-12-29` 归档计划的增量边界**：`direct_typst_math.py`（矩阵 `\\` 与金额 `$`）、离线 `side_by_side_pdf.py` 选页合并、`rpr_fit/report.py`（`overflow_right_pt`）已落地且未回归；本方案聚焦上述之后的真实增量缺陷与系统性架构缺口。

### 1.2 双批次交付策略（核心立项原则）

遵循 Codex Red-Team 建议，将本计划拆分为**两个独立可验收的交付批次**，避免高风险重构与新增 UX 功能阻塞核心可靠性止血：

- **交付批次一（Release Track 1：可靠性、安全与结果正确性）**：
  - 优先解决**生产桌面动态端口加载、桌面凭证明文落 `localStorage` 与首次配置持久化、Lite/Classic 同机隔离、任务强删防复活（兼容 OCR 子任务首次创建）、终态死信与部分导出契约、长段/硬术语缓存污染、选页错页、`dual` 崩溃、跨书状态串台**。
  - **硬约束**：所有新增 UI/UX 特性（PDF 大纲、250% 缩放、多文件队列、全面 Tailwind `@layer` 迁移等）**一律不得阻塞批次一发布**。
- **交付批次二（Release Track 2：排版保真度、视觉体验与工程治理）**：
  - 以量化黄金样本、视觉回归与确定性竞态测试为门禁，分 PR 推进几何清源、中文/公式拟合、暗色与视觉 Token 统一、Lite 死样式瘦身、Windows 进程治理、阅读器体验增强与架构守卫清零。

---

## 2. P0 级阻断与高危缺陷总表（经三轮实证校准，共 14 项）

> 说明：相对 v1 列表，本表**新增 3 项 Codex 隔离复现实锤的桌面端 P0**（`P0-D1/D2/D3`），**前移 1 项前端跨书串台为 P0**（`P0-F1`），将 6 项触发面受限或非必现阻断项校准归入高优 P1（见第 9 节变更追溯表）。

| 编号 | 所属维度 | 问题简述（已核准触发边界） | 权威源码位置 | 用户体感危害 |
| :--- | :--- | :--- | :--- | :--- |
| **P0-D1** | **桌面/前端（新增）** | 生产首页在首次网络请求前未加载桌面动态端口，41000 被占时仍打向硬编码 `41000` | `desktop/scripts/prepare-app.mjs:656-671`、`frontend/src/js/config/runtime.ts:4-6,50-62`、`pages/home/entry.tsx:25-26`、`RuntimeOptionsPanel.tsx:23-28` | Lite 退避至 `41200` 启动后首页冷启动即连错端口（Classic 或失败），直到打开设置中心才恢复 |
| **P0-D2** | **桌面/安全（新增）** | 桌面凭证经前端影子配置 `persistShadowConfig` 明文写入 `localStorage`（击穿 ADR-0008） | `desktop/src/main/desktop-config.js:304-310`、`frontend/src/js/config/desktop-persistence.ts:69-71,125-126,159-166`、`storage.ts:95-116,197-201`、`persisted-config.ts:62-65` | 加密后的 OCR/DeepSeek 密钥被完整明文复制到 `retainpdf.browser.config.v1` |
| **P0-D3** | **桌面/前端（合并升级）** | 生产入口未传 `initialDesktopMode` 致首次配置 `firstRunCompleted` 永不持久化，且保存凭证丢弃 `backendRestartRequired` | `pages/home/entry.tsx:25`、`composition.ts:71-89`、`create-credentials.ts:73-85,141`、`desktop-persistence.ts:56-66`、`desktop/main.js:544-553` | 首次向导状态丢失；任务运行中改 Key 谎报“已保存”，实则未生效且无重启提示 |
| **P0-B3** | **后端/桌面** | `/health` 缺身份指纹且 `stale-backend-cleanup` 按进程名查杀，Lite 与 Classic 同机并存被击穿 | `rust_api/src/routes/health.rs:11-19`、`desktop/main.js:176-193,274-318`、`stale-backend-cleanup.js:106-120` | 同机运行 Classic 时 Lite 误杀 Classic 后端、报错退出或跨库复用（须与 P0-D1 同批修） |
| **P0-B1** | **后端** | `DELETE /api/v1/documents/:id?force=true` 不取消/不等待子进程退出，下一次运行态写入经 UPSERT 复活已删任务 | `rust_api/src/services/library/documents.rs:145-184`、`db/job_writes.rs:166-196,399-428` | 强删任务后后台持续扣费，下一次状态落盘将被删任务复活成孤儿 DB 行 |
| **P0-R1** | **渲染** | `render_mode="dual"` 传入未定义参数 `fast_save` 必崩 `TypeError`，且双栏左/右文档打开同一路径 | `rendering/workflow/modes.py:47-64`、`output/typst/book_renderer.py:565-586`、`executor.py:412` | 双语对照模式 100% 崩溃；修复签名后清源路径下左栏原件也会受损 |
| **P0-R2** | **渲染** | 原地重渲染预热缓存指纹漏 8 项排版/字体参数 + `prewarm_cache` 旧值优先覆新值（注：`render_config.json` 快照漂移拆归 P1） | `rendering/source/prewarm_fingerprint.py:58-92`、`prewarm_manifest_io.py:321-323,414-419`、`overlay_source_cache.py:114-160`、`prewarm_cache.py:102-128` | 调字号/行距/字体原地重渲染命中旧规格，产出 PDF 与修改前完全一致 |
| **P0-R4** | **渲染** | 选页输出（输出页序变化）且产生实际目录/符号替换项时，`apply_toc_replace` 直接用源页号写错页或越界丢块并污损 `reader-layout` | `rendering/workflow/render_only.py:140`、`output/toc_replace/apply.py:129-146`、`executor.py:137`、`rpr_fit/renderer.py:519-529` | 选页翻译命中目录/符号替换时跨页错写或静默丢失正文块 |
| **P0-T1** | **翻译/OCR** | MinerU 归一化将 `title` / `image_caption` / `table_caption` / `image_footnote` / `table_footnote` 5 类全部标 `policy.translate=False` 丢弃，且将 `type=text, sub_type=ref_text` 误作正文翻译 | `services/mineru/document_v1.py:124-226`、`document_schema/contract_v1.py:89-146`、`mineru_content_list_v2_adapter.py:130-141` | MinerU 链路标题与图表注 100% 漏译，参考文献段落消耗大量 Token 误译 |
| **P0-T2** | **翻译** | 终态未译兜底 `_mark_final_dead_letter` 调 `mark_keep_origin` 洗白死信，击穿严格导出门禁 | `translation/services/finalization/untranslated.py:173-177,340-358`、`artifacts/status.py:58-89,293-304`、`test_final_untranslated_recovery.py:78-83` | 翻译失败块被洗白为“策略允许跳过”，静默导出大段未译英文 PDF |
| **P0-T4** | **翻译** | 硬术语提前还原再入缓存必现 `PlaceholderInventoryError` 自毁 + 4 处漏 `bypass_cache` + 缺 `extra_body`/术语/Prompt 维度致脏缓存复用（单条键分裂低命中拆归 P1） | `orchestration/batched_plain_single.py:49-391`、`direct_typst.py:114`、`llm/shared/cache.py:130-165`、`tables_stage.py:254`、`agent_flow.py:630-644` | 开启强制重译仍污染共享缓存；改硬术语/`extra_body`/表格术语复用脏译文 |
| **P0-T5** | **翻译** | `direct_typst_long_text` 部分子块失败拼接英文原文，却被 `metadata.py` 覆写为 `translated` 写入全局缓存，且 `is_blocking_untranslated` 不阻断 `partially_translated` | `orchestration/direct_typst_long_text.py:119-150`、`metadata.py:90-103,119-127`、`artifacts/status.py:81-89` | 半漏译长段绕过严格导出并长期污染跨任务缓存 |
| **P0-X1** | **跨层（翻译↔渲染）** | `allow_partial_export` 写入 `〔未翻译〕` 与渲染清源策略冲突（`render_item` 照常渲染，但 `cleanup_policy` 判不擦除原文） | `artifacts/status.py:160-210`、`rendering/layout/payload/render_item.py:110-126`、`rendering/policy/cleanup_policy.py:185-203` | 启用部分导出时未译块原字未擦又叠印新字，造成双层重影（须与 P0-T2 绑定落地） |
| **P0-F1** | **前端（前移）** | `BookDetailDialog` 读取全局 `statusCard` 致跨书状态串台；看历史书停掉后台运行任务轮询；`retryStage` 误用全局书目元数据 | `BookDetailDialog.tsx:50-54,88-101`、`create-library-domain.ts:64-85`、`job-runtime/controller.ts:217-226,307-368` | 后台跑书 A 时打开书 B/C 详情会展示书 A 产物、中断书 A 轮询甚至触发错书重试 |

---

## 3. 专题一：排版保留与 PDF 渲染质量优化方案

### 3.1 核心渲染缺陷止血（P0，批次一优先）

1. **修复 `render_mode="dual"` 崩溃与左栏原件引用（P0-R1）**
   - **方案**：为 `book_renderer.py:565-586` `build_dual_book_pdf` 补齐 `fast_save`、`source_text_precleaned_page_indices`、`visual_profile_path`、`visual_cover_page_indices` 参数；左侧原文文档显式打开未清源的 `indent_detection_pdf_path`，右侧译文使用清源后的 `source_pdf_path`；并在 **`executor.py:137` 剔除原块之前** 决定 `dual` 模式关闭原位 `toc_replace`，同时补齐双栏链接坐标偏移。
   - **拆包原则**：将 `dual` 最小崩溃修复与后续大规模排版拟合重构拆开，独立小 PR 快速落地。

2. **重构原地重渲染分层缓存失效契约（P0-R2）**
   - **关键纠偏（防退化）**：[prewarm_manifest_io.py:321-323,414-419](file:///C:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/source/prewarm_manifest_io.py#L321-L323) 已有两套指纹比较规则，修改指纹时必须**严格分离**：
     - **Layer 1（源 PDF 清理缓存 `render_source`）**：仅依赖源 PDF 哈希、页面范围与清源策略，**绝不因调字号/行距/字体失效**；
     - **Layer 2（版面几何与排版缓存 `payload_prewarm` / `overlay_source`）**：纳入 8 项 layout/font 参数（含 `effective_inner_bbox` 等派生几何结果与 `font_family`）；
     - **严禁“新值为空就回退旧值”**：修正 `prewarm_cache.py:102-128`，显式区分 `UNSET`（本轮未计算）与 `empty`（本轮已计算为空集合），杜绝旧数据复活；
     - **P1 配套**：Rust `stage_retry.rs:84-105` 重渲染提交时同步重写 `artifacts/render_config.json` 保持快照一致。

3. **统一零基页码映射与原子产物提交（P0-R4）**
   - **关键防踩坑**：已有 [page_map.py:9-20](file:///C:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/document/page_map.py#L9-L20) 的 `RenderPageMap.target_page_for_source()` 返回的是 **1 基页码**，不可直接用于 PyMuPDF（0 基索引）。
   - **方案**：在 `RenderPageMap` 新增显式 `target_page_index_for_source(source_page_idx) -> int | None`（0 基），统一驱动 `apply_toc_replace`、`relocate_translated_links` 与 `reader-layout`；将 **PDF、`reader-layout/`、`render_config.json` 视为同一代次产物**（`engine_dispatch.py:108-116,163-168` 延后至全部后处理成功后再原子替换旧 `reader-layout/`，失败时整组回滚）；`apply_toc_replace` 接入 `visual_profile` 文字色与 `context.typst_font_family`，且对 `report["failed"]` 条目回流主渲染。

### 3.2 排版保真度与源清理质量提升（P1，批次二）

| 编号 | 缺陷与精准位置 | 修正后修复设计（含防踩坑红线） |
| :--- | :--- | :--- |
| **P1-R0** | **`preserve_line_breaks` 无逐行坐标多行分支裸露 Markdown/公式**（原 P0-R3 校准；`block_renderer.py:311-346`、`block_markup.py:114-126`） | 保留已有真实行框分支的 `pdftr_fit_single_line_markdown`（`block_renderer.py:117-138`）；仅对无逐行坐标且含换行的分支改为 `block(cmarker.render(line, math: mitex))`，送入前转义行首块语法（`- `、`1. `、`# `）并接入专用多行字号/行距二分拟合。 |
| **P1-R1** | **Typst 第 3/5 级公式降级将 `\cmd` 印成 `"x"`**（`sanitize_steps.py:21-57`、`formula_cost.py:15-24`） | 解耦展示回退与宽度估算；在 `sanitize_steps.py` 内实现纯 Unicode 数学符号降级（零跨层违反 `rendering.py`），更进一步的原图裁剪回贴上提至 `book_renderer.py`/`overlay_ops.py` 复用 `output/rpr_fit/formula_check.py`。 |
| **P1-R2** | **Windows 下 Typst `image()` 相对路径反斜杠与跨盘符错误**（`source_pages.py:57,92`、`emitter.py:21-35`） | 优先将外部资源放入受控编译工作目录（规避 `os.path.relpath` 跨盘符抛 `ValueError`），统一 `Path(...).as_posix()` + `escape_typst_string`。 |
| **P1-R3** | **`typst` 背景模式 `suppress_cover_fill=True` 清空矢量兜底遮盖 + 忽略 `typst_fill`**（`book_renderer.py:720`、`emitter.py:36-46`、`modes.py:176`、`stage.py:61,76-89`） | `emitter.py` 仅对非兜底块抑制填充（保留 `block.use_cover_fill`）；`typst_fill` 跳过源层破坏性删字并开启视觉覆盖。 |
| **P1-R4** | **overlay 逐页回退丢 `include_cover_rect=True` + 共享 `book-sanitize` 竞争**（`overlay_ops.py:283,432,567`、`overlay_book.py:67`、`page_compile.py:42`） | 全链路透传 `include_cover_rect`；补传任务级隔离 `temp_root`。 |
| **P1-R5** | **`pikepdf_text_strip` 非标准 CTM/Tm 10× 错位、`+240pt` 跨栏续删、`Tr 4..7` `q_depth==0` 毁整页路径**（`text_ops.py:92-149`、`stream_engine.py:38,55-58,135,218`） | 从 `user_a/b/c/d` 算真实缩放字高与旋转框；**CID 字体严禁简单按字符数折半**，改由字体映射/字宽/文本矩阵判断，无法可靠判定时保守保留文本并回退遮盖；`_LineContinuationState` 严限于 TOC 或不越栏宽/保护块边界；`clip_text_removed_depth` 仅 `q_depth > 0` 生效。 |
| **P1-R6** | **`path_removal` 误删三线表/分数线 + `formula_classifier` 误删含英文条件公式**（`path_removal.py:67-76`、`drawing_classifier.py:15-16,87-92`、`formula_classifier.py:48-57`） | `rect_is_text_like_fill_path` 排除极细长分割线（`w/h > 8` 或 `h < 2.5pt`）并要求主体面积 ≥60% 在 strip 框内；`formula_classifier` 在含核心数学结构时不因 `\text{total error}`/`subject to` 解除保护。 |
| **P1-R7** | **行内公式归一化破坏 `\left`/`\right` 配对、漏 `tabular`、丢 `\textbf`/`\mbox`**（`inline_math.py:39,426-434`、`latex_normalizer.py`） | 移除平衡后局部剥离（或在平衡前仅整对转换），补齐 `\lfloor`/`\rfloor`/`\|`/`\lvert`/`\rvert`/`tabular`；`\textbf`→`\mathbf`、`\mbox`→`\text`；`OPERATOR_SPACING_RE` 跳过 `\text`/`\mathrm`/`\label`。**红线**：不在上述文件新增 `$` 裸正则。 |
| **P1-R8** | **Typst 文本盒拟合 6 处失准**（`chinese_body_fit.py`、`block_renderer.py`、`collision.py:82-92`、`leading_fit.py:42-55`） | **严格分步且与清源几何拆 PR**：① 先修 `chinese_body_fit.py`（按 `\n` 分段、区分全半角标点、提公式宽上限、扣首行缩进）；② TOC 用 `min_font_pt`；③ 移除 `block_renderer.py:362` 标题高度扩展截断；④ `plain` 加下限与多行拟合；⑤ `BODY_LEADING_MAX` 联动 `BODY_LEADING_FACTOR`；⑥ **最后**以黄金样本量化验收后再将 `collision.py:83` 从 `1.65` 调至 `1.15–1.20`。 |
| **P1-R9** | **浅色高亮框刷白 + 彩色标题变黑字**（`fill.py:424-436,473`、`color_adapt.py:397-426`） | 将 `max(fill) >= 0.98` 改为低饱和度近白判定（`min(fill) >= 0.95` 且通道差 `< 0.06`）；`color_adapt.py` 补传 `background=fill` 并允许浅底无 text span 标题采样前景主色。 |

### 3.3 渲染架构债与极端大书稳定性（P2，批次二）

- **P2-R1**：`source_cleanup/planning/planner.py:92-100,143-167` Form XObject 规划复用 `PageBBoxResolver` 背景图与不安全矢量探测。
- **P2-R2**：`engine_dispatch.py:122-131` 透传 `context.typst_font_family`；`apply_toc_replace` 成功后联动 `add_reader_layout_toc`；契约文档与 UI 明确标注 `rpr_fit` 不生效参数。
- **P2-R3**：Rust `job_validation.rs:200-275` 增加 `typst_font_family` 字符白名单；Python `source_pages.py:21`/`emitter.py:23` 经 `escape_typst_string` 输出含 CJK/符号/数学后备的 Typst 字体数组。
- **P2-R4**：清理或接入 `modes.py` 4 处 `request_chat_content_fn=None` 死代码；补齐 `block_view.py` 字段拷贝、收敛 `page_specs.py` 与 `blocks.py` 双轨漂移、删除死函数 `compile_background_pdf_resilient`。
- **P2-R5**：`sanitize_steps.py:74-96` 坏块定位改为二分（O(k log N)）；`source/background/stage.py` `finally` 删 `.background-source.pdf`；`rpr_fit/renderer.py:553-567` 公式重排改为受影响页局部重排；`source_cleanup/pdf/document.py` `deadline` 透传至 `plain_page_rects` 与单页 worker。

---

## 4. 专题二：翻译质量与 OCR 归一化优化方案

### 4.1 漏译、门禁与缓存污染止血（P0，批次一优先）

1. **修复 MinerU 归一化 5 类块丢弃与参考文献误译（P0-T1）**
   - **精准边界**：实测 `title`/`image_caption`/`table_caption`/`image_footnote`/`table_footnote` 5 类均被跳过，`type=text, sub_type=ref_text` 被误作正文翻译（而 `type=ref_text` 本身已被标为 `metadata` 跳过）。
   - **方案**：在 `mineru/document_v1.py` 与 `mineru_content_list_v2_adapter.py` 中显式对齐 Paddle 契约：为上述 5 类输出规范 `layout_role`/`semantic_role`/`policy.translate=True`（**保留标题用户开关与普通学术页底 `footnote` 的独立可配置策略，不强译所有 footnote**）；识别 `sub_type == "ref_text"` 映射为 `reference_entry`（`policy.translate=False`）；`page_aside_text` 映射为 `metadata`（`policy.translate=False`）。

2. **绑定修复死信洗白门禁（P0-T2）+ 部分导出重影（P0-X1）+ 既有测试契约**
   - **必须同 PR 绑定落地**：
     1. `untranslated.py:340-358` `_mark_final_dead_letter` 改调 `mark_translation_failed_policy_state(item)` 并记录 `dead_letter=True`、更新诊断 `final_status`；`artifacts/status.py` `is_allowed_untranslated` 对 `dead_letter=True` 恒返回 `False`；
     2. 同步修订明确断言“死信不阻断”的既有单测 [test_final_untranslated_recovery.py:78-83](file:///C:/Users/yusen/Downloads/retain-pdf/backend/scripts/devtools/tests/translation/test_final_untranslated_recovery.py#L78-L83)；
     3. [rendering/policy/cleanup_policy.py:185-203](file:///C:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/policy/cleanup_policy.py#L185-L203) `item_is_marked_non_translated` 对 `item.get("partial_export_marker") is True` 返回 `False`（允许正常擦除/遮盖原文，消除 `〔未翻译〕` 双层重影）；
     4. 本地 CLI 入口 `book_pipeline.py:121-128` 同步复用 `run_export_gate`（注：Rust 在线 Book 已走 `translation_flow_stage.rs:84-93` 独立 Translate 阶段）。

3. **统一翻译缓存读写对象契约与版本隔离（P0-T4）**
   - **精准边界**：正常批量读写（`batched_plain_cache.py:41-49,82-93`）已统一使用 `context.cache_guidance`；键分裂仅发生在 `batched_plain_single.py` 单条回退路径（归入 P1 优化命中率）。P0 止血聚焦**脏缓存复用与硬术语自毁**：
     - 缓存统一保存**还原前的 protected 译文**（含 `<t1-xxx/>`），命中后先过校验再按当前映射做一次还原；
     - **升级缓存版本号**以隔离既有脏缓存；
     - 补齐 `batched_plain_single.py` 4 处 `bypass_cache` 透传，补齐 `cache.py` `extra_body` 与全量 prompt 文件哈希、`tables_stage.py` 术语表与 `force_full_reprocess`、`agent_flow.py` 断点 `glossary_entries` 指纹。

4. **修复长段部分失败污染缓存并补齐严格导出阻断（P0-T5）**
   - **关键防踩坑**：
     1. 严禁在 `direct_typst_long_text.py` 直接写 `final_status`（触犯 `check_pipeline_architecture.py` `translation_field_writers.py` 白名单），须给白名单内 `result_payload.py:result_entry` 增加可选 `final_status` 与 `degradation_reason` 参数；
     2. **仅设 `partially_translated` 不足以阻断严格导出**：[artifacts/status.py:81-89](file:///C:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/artifacts/status.py#L81-L89) 的 `is_blocking_untranslated` 当前仅检查 `KEPT_ORIGIN`/`FAILED`/空 `TRANSLATED`；必须扩展其按降级原因区分「保留失败原文子块（阻断导出、拒绝入全局缓存）」与「一般格式清洗降级」。

### 4.2 翻译精度、续接、术语与契约优化（P1–P2）

- **P1-T0（非 `"text"` 块绕过残留校验，原 P0-T3 校准）**：`english_residue.py:338`、`quality.py:78`、`direct_typst_long_text.py:19` 与 `direct_typst_recovery_handlers.py:25-39` 改按归一化角色（`block_kind=="text"` + `policy_translate is not False`，覆盖 `abstract`/`title`/`caption`/`list`）判断；明确 `english_residue.py:246-255` 单汉字短路仅影响 predominantly-English 检查（已有混合语言检查兜底长段），可改为中英占比联合阈值提升短残段检出率。
- **P1-T1（JSON LaTeX 反斜杠损坏，`response_parsing.py:49-66,192-194`）**：**关键纠偏**——当模型输出 `\frac`/`\beta` 时，`json.loads` 往往语法成功（转为 `\x0c`/`\x08` 控制字符）并在第 49–66 行直接返回，根本不会进入第 194 行修复函数！不能靠单条正则解决，须在解析后检测公式/文本字段中的异常控制字符（`\x08`/`\x0c`/`\t`+字母/`\n`+LaTeX 命令），保留真实换行与合法 JSON，无法确定时触发受控重试。
- **P1-T2（续接判定 `last_word` 笔误，`continuation/rules.py:139`）**：新增 `first_word(stripped)` 替换 `last_word(stripped[:32])`。
- **P1-T3（续接组公式权重 35:1 失真，`group_split.py:21-35,88-137`）**：参考 `translation-agent/units.py` 的 `prose_length` 对齐源/译权重，引入共享公式/占位符单调锚点；禁止因 `$` 失衡清空后续页。
- **P1-T4（公式保护边界与 `<t1-xxx/>` 泄漏，`formula_protection.py`、`plain_text_retry_actions.py:55-90`、`translation_client.py:124`）**：平衡括号扫描替代 `LATEX_FORMULA_RE`、先识 `$$...$$` 与句尾货币 `$50`、移除 `merged_left_fragment` 取消保护；**在 `try_raw_plain_text_fallback` 补齐 `restore_runtime_term_tokens` 杜绝 `<t1-xxx/>` 漏出成稿**；为 unstructured 重试提供真正简化 prompt。
- **P1-T5（术语表 `preserve` 空 target 丢弃与 Agent `LOCKED` 约束）**：`normalize_glossary_entries` 对空 target 的 `preserve` 回填 `target=source`、`usage.py` 按 `source` 统计、`build_glossary_guidance` 加 token 上限；Agent 保留 `match_mode`/`context`、截断排序严格让 `LOCKED` 优先于 `APPROVED`，`LOCKED` 违背升格可重试 `error`。
- **P1-T6（双栏上下文错栏与指代词，`services/context/windows.py:13-16,129`）**：按 `continuation_reading_order` 取邻块；`CONNECTOR_START_RE` 补充高频指代与转折词。
- **P1-T7（归一化后处理与参考文献/脚注契约统一）**：在 **`services/document_schema/`**（严禁放 `ocr_provider/` 违背 `providers.py` 边界）抽离统一 `postprocess_normalized_document()` 供 `normalize_pipeline`/`paddle_normalize`/`mineru/job_flow` 共用；参考文献标题保留 `structure_role="reference_heading"` 与 `markers.reference_start`；`_looks_like_metadata_text` 加上页首/页尾/首末页位置约束；清理 `policy/config.py:264` 未导入符号导出。
- **P1-X2（`table-agent` `tables.v1.json` 产物消费与文案对齐）**：当前已默认 `off` 且在 `TranslationOptionsPanel.tsx:246-250` 标注实验性；须明确开启后的真实消费者（接入 `rpr_fit/reader_layout.py:510` `add_reader_layout_tables` 或 Typst 表格渲染，或核实并修正 UI 中“回退经典译文”的描述与产出说明）。
- **P2-T1 / P2-T2**：统一 `batched_plain_single.py` 单条回退缓存键提升命中率；`scoped_to_item` 统一读原始 `source_text` 并改有界加锁 LRU；`RepairAgent` 覆盖续接组并校验目标问题消除；`tables_stage` 兼容非拉丁文与 MinerU 表题；Agent `SUB_TYPE_CLASS` 补齐 `reference_entry`/`code_block`/`table_of_contents`/`toc_entry`/`symbol_entry`。

---

## 5. 专题三：Rust 后端、Electron 桌面端、MCP 与系统架构方案

### 5.1 桌面端启动、凭证与双轨并存止血（P0，批次一优先）

1. **生产首页动态端口前置加载 + Lite/Classic 同机隔离（P0-D1 + P0-B3，必须同 PR 绑定）**
   - **前端入口修复**：在 `pages/home/entry.tsx:25`、独立 `detail`/`reader` 入口及软打开 iframe 初始化任何网络请求之前，优先完成桌面运行配置与有效 `apiBase` 加载（不再依赖挂载设置面板后才拉取），并接入主进程重启后 `apiBase` 变更推送刷新；
   - **后端身份与独占锁（关键防踩坑）**：
     - `routes/health.rs:11-19` 向后兼容地增量追加 `edition: "lite"` 与规范化实例标识（避免 Windows 路径大小写/盘符/长路径/重解析点导致 Rust 与 Node 自算 SHA256 不一致）；
     - 后端持有**数据目录级独占锁**（防止旧 Lite 后端未带新字段时，新 Lite 退避至 `41200` 形成双后端并发写同库）；
     - 仅在同时验证身份、所属进程与启动记录一致时才允许清理同实例残留；**身份不明或查询活跃任务失败（`main.js:176-183`）时一律禁止自动终止进程**；
     - `main.js:555-556` 显式手动重启与 `desktop-config.js:432-445` 自动重启共用同一套运行/排队任务检查。

2. **彻底清除桌面凭证 `localStorage` 明文影子副本 + 首次配置与热重启闭环（P0-D2 + P0-D3，必须同 PR 绑定）**
   - **零明文原则**：桌面模式下 `persistShadowConfig` 与 `persisted-config.ts` **严禁**将 `paddleToken`/`mineruToken`/`modelApiKey` 写入 `localStorage`（仅持久化非敏感字段），敏感凭证留在主进程 `safeStorage` 与受控内存，并妥善处理旧版 `localStorage` 中已遗留明文密钥的一次性清理、显式清空、解密失败（保留磁盘原 `safe:v1:` 密文）与保存失败回滚；
   - **生产入口桌面模式对齐**：修复 `entry.tsx:25` → `composition.ts:71-89` 桌面模式探测与首次向导 `firstRunCompleted` 持久化（将真实生产入口纳入 `desktop-first-run-smoke.mjs` 回归）；
   - **单次原子 IPC + 重启反馈**：合并配置与凭证保存为单次原子 IPC；`desktop-persistence.ts:56-66` 保留 `backendRestarted`/`backendRestartRequired`/`credentialStorageWarning`，当 `backendRestartRequired === true` 时明确给出 warning 提示与一键重启入口。

3. **强删运行中任务防僵尸复活（P0-B1，兼容 OCR 子任务首次创建）**
   - **架构红线 + 关键防踩坑**：
     1. `services/library/documents.rs` 严禁引入 `AppState` 或直接 import `crate::job_runner::*`，须经由 `LibraryRouteDeps.jobs: JobsFacade<'a>`（`routes/common.rs:219`）与 `runtime_gateway` 执行取消与进程终止；
     2. **严禁把所有运行期落盘一律改成 `UPDATE`**：[translation_flow_child.rs:86-105](file:///C:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/job_runner/translation_flow_child.rs#L86-L105) 的 OCR 子任务通过运行期持久化首次插入 DB，且 `job_writes.rs:181-193` 保护同代次已取消状态。必须显式区分「主任务/OCR 子任务/派生任务的首次创建」与「已有任务运行态更新（行不存在则拒绝写回，同时保留同代次取消保护）」；
     3. 强删两步走：先锁定文档/任务删除资格（阻断新重跑/派生）→ **不持 SQLite 写事务或全局互斥锁**的情况下异步取消并等待子进程退出 → 删除 DB 记录与磁盘目录；
     4. 修复 [job_events.rs:43-64](file:///C:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/job_events.rs#L43-L64)，确保在数据库确认写入成功后再执行旧 PDF 恢复等文件系统副作用。

### 5.2 安全、进程治理、发布一致性与架构守卫（P1–P2）

| 编号 | 缺陷域与关键位置 | 修正后落地方案 |
| :--- | :--- | :--- |
| **P1-B0** | **Electron 第二实例无所有权校验删 `runtime-ports.json`**（原 P0-B2 校准；`desktop/main.js:141-148,513-524`） | 仅在 `gotSingleInstanceLock === true` 且本实例写入过端口文件，且 `runtime-ports.js` 核验 `pid === process.pid` 与启动实例标识后才删除；补齐真实双进程启动退出验收。 |
| **P1-B1** | **ADR-0008 多处后端脱敏遗漏**（`job_writes.rs:276-308,367-379`、`failure_ai_diagnosis.rs:76-92,125-133`、`replay.rs:47-73`、`stage_specs.rs:108,339`、`models/redaction.rs:14-36`） | `prepare_job_write_with_artifacts` 先脱敏再 `sync_runtime_state()`，全覆盖 `stage_detail`/`failure_json`/`runtime_json`/`translation.options`；`failure_ai_diagnosis` 请求/响应落盘前与 `replay` 全部错误路径统一脱敏。 |
| **P1-B2** | **Windows 子进程树隔离缺失 + 辅助子进程泄漏 + `taskkill` 128 处理**（`worker_process.rs:109,251-308`、`failure_ai_diagnosis.rs:118`、`replay.rs:42`、`upload.rs:245-256`） | **拆包实施**：PR-1 补齐辅助 `Command` `kill_on_drop(true)` + 超时 + 限流、AI 诊断移出 `job_slots`、异步 `taskkill`（**不无条件吞掉退出码 128，须核验进程是否已退出且归属本次执行，保留权限失败日志**）；PR-2 独立落地 Windows Job Object (`KILL_ON_JOB_CLOSE`) + `CREATE_NO_WINDOW`。 |
| **P1-B3** | **取消状态机事件与静默子进程缺口**（`control.rs:70-116`、`execution.rs:66-109`、`io_support.rs:148-165`） | 原子取消保留取消前快照传给事件发射器以修复 `job_canceled` 丢事件；在 `execution.rs` `select!` 接入 `cancel_notify` 覆盖无 stdout 的静默子进程，同时**保留 `io_support.rs:203-205` 允许 `normalizing` 阶段受控完成的既有语义**。 |
| **P1-B4** | **非 UTF-8 输出误判失败 & `shutdown_noise` 误判真失败**（`io_support.rs:124,139`、`completion.rs:94-126`） | 管道读取改 `read_until(b'\n')` + `from_utf8_lossy`；`is_shutdown_noise` 排除含 `Traceback` 的 stderr，产物检查经 `resolve_data_path` 解析并校验结构化完成事件或本次运行更新后的 mtime。 |
| **P1-B5** | **Lite 历史 `favorites` 删锁**（`services/library/documents.rs:133-139`） | 在 Lite 版移除 `favorites_count_for_document > 0` 409 拦截（或在 `force=true` 下级联清理残余 `favorites` 行）。 |
| **P1-B6** | **`stdout_parser` 硬编码 MinerU 误判与阶段劫持**（`stdout_parser/{failure,stage_rules}.rs`） | MinerU 文本正则仅限 `ocr.provider == "mineru"` 且处于 OCR 阶段激活。 |
| **P1-B7** | **存储/安全/并发 5 处边界**（`multipart.rs`、`path_ops.rs`、`retention.rs`、`cleanup.rs`、`downloads/markdown.rs`） | multipart 文本字段加 1 MB 上限；`events_jsonl` 纳入路径归一化；`cleanup_orphaned_uploads` 用 `IMMEDIATE` 事务 + 条件删除；定期清理入 `spawn_blocking` 并清理超时 `.incoming/*.part`（**严禁让定期清理持有全局 `IN_PLACE_RERUN_LOCK`，改为短时登记受保护任务集合 + 删前复核代次**）；`markdown_image_download` 补 `canonicalize` 防符号链接逃逸。 |
| **P1-B8** | **可选运行时资产并发吞请求 & 120s 锁踩踏**（`runtime_assets/{mod,download,store}.rs`） | 锁细化至 `asset_id` 粒度（冲突返 `409`）；解压校验期定期刷新锁心跳；启动清孤儿 `.tgz`/`.staging`；原子切换前检句柄占用并支持 HTTP `Range` 续传。 |
| **P1-B9** | **Electron 原子配置与 `safeStorage` 降级保护**（`desktop-config.js:187-446`、`desktop-windows.js:71-80`） | 临时文件 + `renameSync` 原子写；解密失败时保留原 `safe:v1:` 密文（防最小化托盘等无关保存抹密）；把 `RETAIN_DEFAULT_*` 与 6 项 `desktopRuntimeConfig` 纳入重启检测。 |
| **P1-B10** | **MCP 端口发现安全、`auto-launch` 超时与 `PYTHONPATH` 覆盖**（`mcp/*/config.*`、`capabilities.rs:117-130`） | **先无密钥探测免鉴权 `/health` 验证候选服务身份与 loopback 限制后再附 API Key**（修正当前 `config.py:211` / `config.mjs:251` 盲发 Key）；`tryLaunchDesktopApp` 默认等待提至 45–60s；`capabilities.rs:121` 向现有 `PYTHONPATH` 前置拼接 `scripts_dir`。 |
| **P1-B11** | **新增：`session_ocr_secrets` 写入早于事务接受**（`job_writes.rs:131-145,273-276`、`rows.rs:187-193`） | 将进程内凭证缓存更新绑定到**已接受的 SQLite 事务结果**，按代次隔离并在终态清理，避免被拒绝的冲突/旧代次写入污染缓存。 |
| **P1-REL1** | **新增：Lite/Classic 发布工作流产物身份未校验**（`.github/workflows/release-desktop.yml:33-46,202-208,234-242`、`desktop/package.json:34-35,74-79`） | 在版本解析阶段强校验源码 `appId`/产品名/安装包名与标签轨道（`lite-v*` vs `v*`）及 `make_latest` 一致性，阻断在 Lite 源码上误发 Classic Latest。 |
| **P1-X4** | **`410 Gone` 响应信封补全（向后兼容）**（`routes/common.rs:22-34`） | **保留现有顶层字段不破坏类型**，增量补齐 `error: { code: "feature_retired", details: { feature, replacement: "PaperQuay" } }`，使 MCP 与前端 `http.ts` 可结构化识别。 |
| **P2-B1–B3** | **契约漂移与死代码收口** | `build_simple_app` `/health` 免鉴权；`timeout_detail_for_stage` 按阶段文案；MCP `action='rerun'` 文档对齐；修 `stage_specs.rs`↔`stage_specs.py` 3 处漂移并让 `check_stage_specs_contract.py --strict` 接入 Rust 生成的无密钥合成样本；清理 `render_stage.py:79` 函数属性传态、`render_plan.py:55` 空 dict `max()`、`doc/core/api/index.md` 过期路由与 `port-occupant.js` 重复模块。 |

### 5.3 架构守卫升级策略（存量棘轮制，严禁一刀切爆红）

鉴于存量代码已存在违规（如 `render_mode.py:6` 直接 `import fitz`），所有新增架构守卫一律按**「建立精确存量基线清单 → 禁止增量 → 随迁移 PR 逐项清零（禁止扩大永久白名单）」**实施：

- **`check_architecture.py`**：① `stdout_parser` 不得直连具体 `ocr_provider`；② `services/library` 不得绕过 `JobsFacade` 删 `jobs`；③ `services`/`job_runner` 派生子进程须带 `kill_on_drop` 与超时；④ Lite 活跃代码禁增对退役表依赖；⑤ `JobArtifacts` 路径字段归一化完备性。
- **`architecture_checks/{pipeline,rendering}.py`**：① `check_render_pipeline_facade_boundary` 覆盖全量 `runtime/pipeline/**`；② 禁止函数可变属性回传状态；③ `check_stage_specs_contract.py --strict` 校验 `checked > 0`、`skipped == 0` 与消费端一致性。

---

## 6. 专题四：UI 美观度、视觉设计系统与 CSS 工程架构方案（批次二，分 PR 落地）

### 6.1 高优视觉与浮层可用性修复（P1）

- **P1-U0a（`night` 暗色主题可读性修复，原 P0-U1 校准）**：替换 `status-card.css:62,213-218,557-564`、`library-shell.css:1058,1115`、`library-card-badge.ts:18`、`upload-workflow.utilities.css:72` 中的不透明 `bg-white`/`text-white`/`color-mix(..., white)` 为语义 Token（实测 `#e8e6e3` 与纯白对比度仅 `1.246:1`）；`tailwind-theme.css:104` 默认边框改 `var(--line)`、`@custom-variant dark` 适配 `.theme-dark`/`[data-theme-group="dark"]`、`sonner.tsx` 跟随主题。**门禁防误伤**：`tsx-color-literals.test.mjs` 扩至 `.ts`；`css-color-literals.test.mjs` 按 CSS 声明值与 `@apply` 参数解析拦截 `white`/`black`（**严禁直接词边界扫裸词 `white` 以免误伤 `white-space`**）。
- **P1-U0b（详情页事件流 Portal 样式与滚动修复，原 P0-U2 校准）**：`styles/pages/detail/events.css:1-44` 前缀由 `.detail-page` 改为 `.detail-body`（兼容 Radix Portal），`.detail-event-payload` 改独立 `--code-bg` Token；为 `modal.css:30-52` 中间容器 `.desktop-shell`/`.desktop-body` 补齐 flex 高度约束与可收缩滚动链。
- **P1-U0c（阅读器 FAB 与悬浮窗视口双轴钳制，原 P0-U3 校准）**：`ReaderFab` 与 `ReaderFloatShell` 均按**实测菜单/面板宽高**做双轴视口钳制（避免硬编码 `248px` 翻转后在窄屏另一侧再溢出），默认 `top >= 60px` 避开顶栏。
- **P1-U1–U7 & P2-U1（视觉统一与响应式，拆独立 PR）**：
  - **字体栈 PR**：`tokens.css` 统一 Windows 原生字体栈（`Segoe UI Variable Text` / `Microsoft YaHei UI` / `Cascadia Mono`），删 `credential-settings.css:2035` 自造字体与 8 处硬编码等宽栈；
  - **Token 与书架质感 PR**：统一弹窗 `--panel-radius`、按钮 `--btn-radius`、背板 `--dialog-scrim` 与关闭钮；修 `LibraryToolbar.tsx:58` 「批量」激活态（`bg-primary`）、抬升 `/45` `/55` 弱对比度至 WCAG AA、`BookListRow` 状态徽标移出 44px 缩略图、`book-detail.css:296-303` 移除报错区 `18px` 硬裁；统一 Lite 文案；
  - **阅读器与详情响应式 PR**：`react-pdf.css:129` `padding-top` 提至 `60px`、恢复 `6–8px` 细滚动条、快捷键面板居中 clamp、`ReaderModeTabs` 宽屏显文字标签；建立统一 `--z-*` 阶梯并收紧墨家 fg 断点（`>1360px`）；修详情页中窄屏布局、按钮主次与返回主页；三页 HTML `<head>` 补 5 行同步内联防 FOUC 脚本。

### 6.2 Lite 死样式瘦身与 Tailwind 4 层序渐进收敛（独立 PR，按实测设预算）

- **死样式与 `mojia.css` 瘦身**：拆分 `mojia.css` 为纯 Token + 仅主页加载的装饰图（删已下线 `categories`/`favorites` WebP）；剔除 `entries/{home,reader}.css` 中确认零消费者的 Lite 已下线 AI/合集/收藏 CSS 与 `@source "../../partials/**/*.html"`；`reader-legacy.css` 改 `@import "tailwindcss/utilities"` 去重 Preflight；清理后同步归零 `css-color-literals-baseline.json`（**不得自动刷新基线掩盖新增违规**），并按**原始字节 / Gzip 字节 / 按页实际加载字节**分别统计设定预算。
- **Tailwind 4 渐进收敛（可延期项，严禁一把梭）**：先改安全项（去重 `--color-muted`、`@utility grid` 改 `.form-grid`、修 `&html`），再按 `detail → reader → home` 分 3 个独立 PR 迁 `@layer`，每步必过 `visual:check`（浅色 + `night`）+ `css-page-namespace.test.mjs`。

---

## 7. 专题五：前端交互逻辑、状态架构与阅读器 UX 方案

### 7.1 交互状态机与核心 Bug 修复（批次一/二）

1. **跨书状态隔离与单任务轮询解耦（P0-F1，批次一）**
   - `BookDetailDialog` 所有全局 `statusCard` 派生值加 `cardMatchesBook` 身份守卫；`BookDetailRightTabs` 仅在 `[open, resetKey]` 变化时重置 Tab；
   - 区分「历史终态只读查询」与「活跃运行任务跟踪」，打开已完成书详情/阅读器不再调用 `jobRuntimeFeature.startPolling` 中断后台运行任务轮询；
   - `retryStage` 传入显式 `jobId` 时按目标 `jobId` 从 `recentJobsStatePort` 解析书目元数据，不再错用全局 `prevSnapshot`。

2. **阅读器 `fileCache` Worker Detach 修复 + 防缓存头（P1-F0，原 P0-F2 校准，批次一/二）**
   - **关键防踩坑**：已被 pdf.js Worker transfer detach 的 `Uint8Array` 再执行 `new Uint8Array(cached.data)` 会直接抛 `TypeError`！
   - **正确方案**：在**首次传给 pdf.js Worker 之前**保留安全副本，或更简洁地取消模块级整份 `Uint8Array` 缓存并在 `retryPane` 时重新拉取；同步在 Rust `routes/job_helpers.rs:43-65` `stream_file` 补 `Cache-Control: no-store` 且 PDF URL 拼 `updated_at`。

3. **Lite 410 收口、页码输入、吞错契约与中文错误码（P1-F2，批次二）**
   - 移除 `BookDetailDialog` 的 410 `collectionsCtl.listCollections()` 调用与 legacy 阅读器 `/api/v1/favorites` 调用；
   - 修复 `StatusCardMain.tsx:112` `"cancelled"` 拼写为 `"canceled"`、`BookDetailDialog.tsx:95` `canTranslate` 补齐已取消状态、`StatusCardEmbedded` 对齐终态与 `canRetry` 守卫；
   - 修复 `HeroUpload` 页码 `onInput` 钳制（移至 `onBlur`/提交前）与 `use-book-detail-translate.ts:43-47` 结束页无法退格清空；
   - **修复吞错契约**：不仅要让 `StageRetryTools.tsx:129-134` 等待结果再关窗，还须同步修改 **`job-runtime/controller.ts:402-423`** 让失败路径返回显式失败结果（不再吞异常导致弹窗误判成功），并复用父级 `capability`、`ArtifactExportPanel` 接入 `updatedAt`；
   - 修复 `OptionalAssetInstallControl.tsx:73-128` 展示 `latestAsset.error` 并在失败态复位请求标志；修 `RenderOptionsPanel.tsx:212` 与 `RuntimeOptionsPanel.tsx:79` `tone="error"`；建立前端统一 Rust `AppError.code` 中文映射表。

4. **阅读器隐藏栏虚拟化、滚动抖动与监听清理（P1-F3 / P1-F4，批次二）**
   - `PdfDocumentPane.tsx:299-315` `!visible` 返回空集而非全集；为 L394 离屏占位 `<div>` 缓存稳定 `RefCallback`；调整 `PdfPageSlot.tsx:64-81` 第二道可见性观察器时**必须同步验证活跃 `<canvas>` 与文本层数量**；
   - `use-reader-zoom.ts:46-54` 改为缩放前经 `useReadingAnchor.lockFromShell()` 锁定页级锚点；
   - 向 `CredentialsWorkbench` 透传 `active` 控制探测；`bindRecentJobsFeatureEvents` 返回 `dispose()` 接入 `create-lifecycle.ts`。

### 7.2 体验升级与可延期 UX 特性（批次二后期 / 可延期）

- **必做体验修复（P1-UX）**：高代价操作（`bypass_cache` 重翻、重启后端、取消运行中任务）补应用内确认与运行态护栏；设置中心增加 `dirtyTabs` 离开确认保护；「仅收藏到书架」更名「仅加入任务列表」+ Toast；修取消失败按钮锁死、乐观 UI 回滚死代码、阅读器输入框 `Escape` 误退出、`ReaderMarkdownPanel` `ObjectURL` 泄漏、上传 `AbortController`、提交防重入、空筛选空态与 `DetailApp` 自动刷新。
- **可延期增强项（不阻塞核心发布）**：PDF 拖拽与多文件顺序入队；阅读器 **250% 缩放**（**前置条件：完成隐藏栏虚拟化与画布像素内存预算验收——250% 缩放单页像素面积为 6.25×**）、`Ctrl+滚轮`、方向键平滑滚动、顶栏文档标题、可折叠 PDF 大纲侧栏与阅读器内快捷重渲染/局部区域对照抽屉。

---

## 8. 重排后五阶段路线图、PR 绑定矩阵与可执行验收门禁

### 8.1 PaperQuay 零破坏冻结清单（已核对 `C:\dev\PaperQuay/electron/backend/retainPdfIntegration.cjs`）

在满足以下全部冻结项的前提下，**PaperQuay 侧保持 0 项必改**：

1. **10 条既有 HTTP 端点路径、鉴权与信封冻结**：`GET /health`（免鉴权，仅可增量追加可选字段）、`GET /api/v1/capabilities`、`POST /api/v1/uploads`、`POST /api/v1/jobs`、`GET /api/v1/jobs/:id`、`POST /api/v1/jobs/:id/cancel`、`GET /api/v1/jobs/:id/stage-actions`、`POST /api/v1/jobs/:id/retry-stage`（含 `409 derived_job_active` 与关联活动任务 ID）、`GET /api/v1/jobs/:id/pdf`、`GET /api/v1/jobs/:id/pdf/side-by-side`。
2. **语义行为冻结**：保留凭证引用能力字段与环境引用白名单；保留任务状态拼写（如 `"canceled"`）、原地重渲染 ID 语义、派生任务 ID、幂等键重放、历史产物可读性、PDF 字节响应与 HTTP `Range` 下载行为；`runtime-ports.json` 保留原字段并兼容不识新身份字段的旧消费者。

### 8.2 重排后五阶段排期（双批次，4 轨并行约 4–7 周 / 67–105 人日）

| 交付批次 | 阶段 | 核心工作内容 | 估算人日 | 阶段退出验收门禁 |
| :--- | :--- | :--- | :---: | :--- |
| **批次一** | **Phase 0：基线纠偏与门禁前置** | 为每个确认 P0 建失败复现样例；清理 `visual-check.mjs` 退役场景并补 `night`/Portal/FAB/长文档场景；建立 Rust/Python 新架构守卫**存量基线清单（禁增量）**；冻结 PaperQuay 契约测试。 | 4–6 | 全部 P0 有可自动执行的失败复现；既有架构脚本全绿。 |
| **批次一** | **Phase 1：安全、启动、生命周期与导出底线** | P0-D1+P0-B3（动态端口前置加载 + 双版本身份与数据目录锁）；P0-D2+P0-D3（零明文 `localStorage` + 首次配置 + 单次原子 IPC + 重启提示）；P0-B1（强删防复活，兼容 OCR 子任务首次创建）；P0-T2+P0-X1+P0-T5（死信门禁 + 部分导出清源 + 长段失败阻断与缓存）；P0-R1（`dual` 最小崩溃修）；P1-REL1（发布标签身份校验）。 | 15–23 | 首个改后端身份的 PR 即完成 Lite/Classic 两种启动顺序实测；生产首页 41000 被占冷启动连 41200 通过；凭证零明文测试通过；强删/取消/OCR 子任务确定性竞态测试全绿。 |
| **批次一** | **Phase 2：排版缓存、选页映射、OCR/翻译核心与跨书隔离** | P0-R2（分层缓存失效与 `UNSET`/空值区分）；P0-R4（0 基 `RenderPageMap` + TOC/链接/`reader-layout` 原子提交）；P0-T1（MinerU 5 类块与 `ref_text`）；P0-T4（硬术语保护态缓存 + 缓存升版 + `bypass_cache`）；P0-F1（跨书串台与后台轮询隔离）；P1-F0（阅读器 PDF 重试与 `no-store`）；P1-T0/T1/T4/T5（残留校验、JSON LaTeX、`<t1-xxx/>` 零泄漏、术语表）；P1-B1/B11（后端全脱敏 + 凭证缓存事务绑定）。 | 18–28 | 选页、重渲染缓存分层命中、MinerU+Paddle 双源黄金样本全部量化指标通过；PaperQuay 10 条路径真实联调通过。 |
| **批次二** | **Phase 3：排版保真度、UI 美观与进程稳健化** | P1-R0–R9（几何清源、公式归一化、中文/TOC/标题/碰撞拟合、浅色底纹）；P1-T2/T3/T6/T7（`first_word`、续接公式权重、双栏上下文、归一化统一后处理）；P1-U0a–U7（暗色可读、Portal 事件流、FAB 钳制、Windows 字体、Token 与响应式）；P1-B0/B2–B10/X4（Windows 进程/Job Object 拆包、取消、UTF-8、资产锁、MCP 发现、410 增量信封）；P1-F2–F4（410 收口、页码、吞错契约、中文错误码、隐藏栏虚拟化、设置 `dirtyTabs` 与确认护栏）。 | 18–28 | 黄金 PDF 量化排版审计通过；`visual:check`（浅色+`night`+边界/滚动/对比度断言）全绿；热重启与取消实测通过。 |
| **批次二** | **Phase 4：CSS 分层、可选 UX 增强与发版长尾** | Lite 死 CSS 与 `mojia.css` 瘦身；按 `detail→reader→home` 渐进迁 `@layer`；P2 架构长尾与守卫存量清零；可选 UX 增强（拖拽队列、内存验收后 250% 缩放、大纲与快捷重渲染）；Windows 安装/升级/卸载/回滚与双版共存实机验收。 | 12–20 | 全仓门禁全绿（Rust + Python + MCP + Frontend + Desktop + Docs Health + `check_stage_specs_contract.py --strict`）；Windows 安装包实机验收通过。 |

### 8.3 必须绑定与必须拆开的 PR 边界

- **6 组必须绑定在同一 PR**：
  1. 死信状态 + 严格导出 + 部分导出标记 + `cleanup_policy` 渲染清源 + 诊断状态 + `test_final_untranslated_recovery.py` 旧测试契约；
  2. OCR 子任务首次创建 + DB 迟到写入保护 + 同代次取消保护 + `job_events` 确认后回滚 + 删除竞态测试；
  3. Lite 身份识别与数据目录锁 + 端口退避 + 生产首页前置动态端口加载 + 主进程重启后地址刷新；
  4. 桌面模式探测 + 凭证零明文安全存储 + 首次配置 `firstRunCompleted` + 单次原子保存 IPC + 重启反馈；
  5. 0 基 `RenderPageMap` + TOC/符号表 + 内部链接 + `reader-layout` + 输出失败原子回滚；
  6. 翻译缓存版本号 + 保护文本存储 + 缓存命中还原 + `bypass_cache` 透传。
- **5 组必须拆开的 PR**：
  1. `dual` 最小崩溃修复 ⊥ 大规模排版拟合重构；
  2. Windows Job Object 改造 ⊥ 普通子进程超时与非 UTF-8 日志解码；
  3. Windows 字体栈 / 视觉 Token 统一 / 死 CSS 删除 / Tailwind `@layer` 分页重排（四项各自拆 PR）；
  4. 清源几何算法改动 ⊥ 正文碰撞阈值 `collision.py` 调紧；
  5. 现有阅读器 Bug（重试/虚拟化/FAB） ⊥ 新功能（大纲/250% 缩放/快捷重渲染）。

### 8.4 必补可执行验收门禁（10 项）

| 门禁域 | 必须满足的可观测断言 |
| :--- | :--- |
| **架构守卫** | 新守卫配存量基线清单禁增量，随迁移 PR 清零（禁扩永久白名单）。 |
| **Stage Spec** | 用 Rust 生成无密钥合成样本跑 `check_stage_specs_contract.py --strict`，断言 `checked > 0`、`skipped == 0` 且字段全被消费。 |
| **翻译质量** | 单测覆盖可恢复/不可恢复/预算耗尽/合法跳过/部分长段/全文失败/部分导出与重载后状态。 |
| **排版保真量化** | 黄金样本除人工抽检外，程序化记录页数与源页映射、文本块放置数、未放置 ID、占位符残留（0）、链接目标、重复文字、保护区像素变化、实际字号与行距响应。 |
| **重渲染分层性能** | 同一 PDF 连续测同参数 / 仅改字号 / 仅改字体 / 仅改清源策略 / 切引擎 / 故障回滚，分别断言清源缓存命中与排版重算行为。 |
| **任务生命周期竞态** | 可控阻塞点覆盖排队、OCR 子任务、无 stdout 进程、取消与自然结束并发、强删后迟到写入，校验 DB/PID/磁盘文件/取消事件。 |
| **桌面端冷启动** | 生产首页默认入口测试模拟 `41000` 被占、`41200` 启动、首次配置、密钥清空、解密失败、运行中保存与重启刷新。 |
| **视觉与布局回归** | 删除退役 AI/收藏场景，补齐 `night`、Portal 长列表、FAB 四角、窗口缩放、长文档隐藏栏，叠加边界/滚动/对比度程序断言。 |
| **CSS 体积预算** | 分别汇报原始、Gzip 与按页加载字节；按清理零消费规则后的实测设定预算，禁止自动刷新基线掩盖违规。 |
| **双轨与发布** | 首个改后端身份的 PR 即测 Lite/Classic 两种启动顺序；发布前校验标签/元数据/`make_latest` 与安装包安装/升级/卸载/回滚。 |

---

## 9. 附录：第二、三轮对抗复核剔除与边界校准追溯表

1. **已否决/剔除项（`REFUTED`，避免团队投入）**：
   - `toc_agent` `fixed_translations` `%04d`/`%03d` 键位宽失效（原 P1-X3）：实测 `execution_plan.py:112` → `toc_stage.py:175` → `json_extractor.py:218` → `agent_flow.py:435` 已有 metadata 传递，`p001-b0007` 转 `p001-b007` 仍保留定译（仅作续接组/旧断点例外排查）；
   - 上传超大小限制换引擎无法重选同名文件：`HeroUpload.tsx:161` 已在 `onClick` 清空 `fileInput.value`；
   - 阅读器 `fileCache` 跨书内存无上限泄漏：主页经 `SoftReaderHost.tsx:28-33` 挂独立 `<iframe>` Realm，关闭即销毁；
   - `rerun`/`resume`/`retry-stage` 缺失 `IdempotencyLink::record_job_id`：已在 `routes/jobs/query/actions.rs:32,45,59` 正确调用；
   - `job-dialogs.utilities.css` / `#load-more-jobs-btn` / `tooltip.tsx` / `routes/library.rs` (`books.rs`)：均属零引用死代码或已 410 退役，直接清理而非按线上故障修补。
2. **v1 → v2 关键优先级与根因校准**：
   - **新增 P0**：`P0-D1`（生产首页动态端口未前置加载）、`P0-D2`（桌面凭证明文写入 `localStorage`）、`P0-D3`（生产入口首次配置 `firstRunCompleted` 丢失 + 重启提示断链）；
   - **前移 P0**：`P0-F1`（原 `P1-F1` 跨书串台与后台轮询中断）；
   - **由 P0 校准为高优 P1**：`P0-R3`→`P1-R0`（仅无行框换行分支）、`P0-T3`→`P1-T0`（单汉字仅影响 predominantly-English）、`P0-B2`→`P1-B0`（静态证据不足以证必删）、`P0-F2`→`P1-F0`（限定 Worker detach 后重试且不可直接拷贝已 detach buffer）、`P0-U1/U2/U3`→`P1-U0a/b/c`（收窄至实际视觉/Portal/双轴钳制问题）。
