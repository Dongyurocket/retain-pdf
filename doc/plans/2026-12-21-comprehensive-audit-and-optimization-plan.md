> Status: Archived (Batch A–E code implementation complete; local verification passed; experiments/ retained for user decision) | Canonical: `doc/README.md`

# RetainPDF v5.0.11 全栈深度体检与分批优化计划（已执行归档）

> **执行状态记录（2026-12-21）**：本计划 Batch A–E 已完成全栈实施并通过本地独立核验（Rust `cargo test` 491/491、Python 渲染 496/496 + schema 194/194 + 翻译 765/765、前端 `typecheck` + 879/879 + `visual:check` 26/26、桌面端 `test` 42/42 + `verify-frontend-sync`、MCP 3/3、`retainpdf-ai` 38/38、架构与文档健康门禁全绿）。以下三项按核查证据暂留未删：
> 1. `backend/rust_api/src/ocr_provider/paddle/{json_sci.json,paddle_ocr_json_split.pdf,json_full.json}`：实证被 `backend/scripts/devtools/tests/document_schema/` 下 5 个回归测试与 fixture 注册表直接引用，保留以确保回归套件完整。
> 2. `backend/scripts/services/rendering/legacy/`：渲染内部 3 处调用已改直导 `pdf_copy`，因 `entrypoints/build_page.py` 及架构检查脚本仍引用转发层，暂留待后续专题迁删。
> 3. `experiments/`：暂未删除或迁出，待用户决策归档方式。
>
> 以下正文保留 `v5.0.11` 原始审查证据与方案设计作为历史归档参考（[Fruncillo 质量修复计划](./2026-12-19-fruncillo-translation-quality-audit-and-fix-plan.md) 已先期落地）。

---

## 导读与总评

### 总体结论：底座扎实，问题集中在少数高影响切口

RetainPDF 在 `v5.0.11` 已经具备非常成熟的产品与工程底座，**无需大规模推倒重构**。以下核心能力经过长期迭代和门禁保护，**现状良好，本计划建议保持不变**：

- **分层架构与机械门禁**：Rust API 的 `routes → facade → services → db` 与 `provider raw → normalized → published → download` 四层边界（`check_architecture.py` 全绿）；Python 流水线五层分层与 Stage Spec 子进程隔离（`check_pipeline_architecture.py` 全绿、`document.v1.json` + `policy.translate` 单入口）。每阶段短生命周期子进程天然保证内存及时回收，**不建议**强行改常驻进程池。
- **可编辑 PDF 清理与缓存基座**：`pikepdf` 内容流级精确删字（`services/rendering/source_cleanup/pdf/`）、扫描件 `Tr=3` 隐藏文本层剥离（`source/preparation/hidden_text_strip.py`）、`source/prewarm*` 与 `visual_profile.v1.json` 双缓存复用、以及 `rpr_fit` 按需运行资产 + 自动回退 Typst 机制。
- **桌面端与安全运行底盘**：Windows 动态 bind 端口探测（`desktop/src/main/port-availability.js` 等）、Electron `safeStorage` 凭证加密（`safe:v1:`）与白名单 `credential_ref` 脱敏落库（[ADR-0008](../adr/0008-credential-redaction-and-allowlisted-credential-ref.md)）、长文档进程超时自适应缩放（`timeout_support.rs:33-40`）、v5.0.11 双模式彻底重跑与原地重渲染 `.previous.pdf` 备份。
- **翻译核心护栏**：DeepSeek 官方前缀缓存预热（`allocation.py:10-16`）、400–403 欠费/鉴权快速熔断、UTF-8 原始字节 SSE 解析与空流单次补偿、`toc-agent` 目录定译复用、续接复核高置信短路。

本次四维度深度体检真正定位到的高价值优化点高度聚焦在 4 个切口：
1. **扫描件 / 图片型 PDF 遮盖效果（核心痛点）**：三条生产渲染主链路实际全部退化为硬边单色实心矩形，既有像素修补与扫描件扩框逻辑处于死路径，叠加背景取色 5 处缺陷导致漏遮、过遮与补丁感强。
2. **设置项隐性断链与高消耗冗余**：少量默认值存在隐性断链或语义反转（如前端填官方默认 `paddle_api_url` 静默废掉自动分片、`timeout_seconds` / `max_retries` / `temperature` 大面积不生效、`reasoning_effort="disabled"` 发非法字面量），同时存在死选项（`precise`、`classify_batch_size` 等）和重复暴露的心智负担。
3. **翻译质量盲区与 Token 降耗**：`direct_typst` 存在硬术语漏检 / 半译漏检 / 货币符号误报三大盲区，响应解析误杀含 `decision`/`translations` 的正常译文；同时 System+User 指令复读、已退役的 8 条合批仍被 `max(8,1)` 触发、接续组盲猜双份输出、异常块 6 轮机械重试带来显著可削减 Token 消耗。
4. **安全打包止血与 Rust 运行态竞态**：桌面构建与 `.dockerignore` 存在本地 `.env` 泄漏与 51.6 MB 重复字体膨胀；Rust `GET` 读路径调用 `repair_trailing_jsonl` 存在并发截断风险，stdout 逐行写库存在写放大。

### 问题链路分布图

```mermaid
flowchart LR
  S1["设置与上传提交 (前端 / 桌面 / Rust)"] --> S2["OCR 与归一化 (Paddle / MinerU / document.v1)"]
  S2 --> S3["翻译与后修复 (Prompt / 批调度 / 校验 / 缓存)"]
  S3 --> S4["源清理与扫描件遮盖 (fill.py / cover_geometry / Typst / rpr_fit)"]
  S4 --> S5["任务运行态、存储与交付 (Rust API / Desktop / Docker / MCP)"]

  S1 -. "paddle_api_url 废分片 / 参数失效反转 / 死设置" .-> S2
  S2 -. "条带扫描漏判 / 伪可编辑跳过 ocr_crop / 扫描件底行截断" .-> S4
  S3 -. "direct_typst 三盲区 / 提示词复读 / 8条合批与盲猜切分 / 缓存在重翻串味" .-> S4
  S4 -. "退化为单色硬矩形 / fill.py 5处缺陷 / 公式 guard 粗暴挖空 / rpr_fit 误走 Typst 公式降级" .-> S5
  S5 -. "GET 读路径写截断 jsonl / stdout 逐行写库 / 51.6MB 重复字体与 .env 打包风险" .-> S5
```

---

## 一、扫描件 / 无文本层 PDF 遮盖效果与识别排版优化（重点专题）

### 1.1 核心发现：生产主链路全部退化为「单色硬边实心矩形」

- **依赖基线红线**：核心 Python 运行依赖仅 `Pillow==10.4.0`、`PyMuPDF==1.26.5`、`fonttools==4.68.0`、`pikepdf==7.2.0`（`pyproject.toml:6-13`、`backend/packages/retainpdf-core/pyproject.toml:10-17`、`desktop/requirements-desktop-windows.txt:4-9`、`docker/requirements-app.txt:4-9`），**核心包不含 `numpy` / `opencv-python` / `scipy`**；仅可选 `scan-ocr` 扩展引入 `onnxruntime` + `rapidocr`。任何主力改进方案都应优先基于现有 `Pillow + PyMuPDF` 零依赖落地。
- **三条既有像素修补 / 扫描件扩框逻辑实际处于死路径**：
  1. `backend/scripts/services/rendering/source/background/image_route.py:19-69`（调 `source/background/patch.py:96-172` 直接改写底图 XObject 像素）仅由 `source/background/source_overlay.py:28-29` 调用；整书 `overlay` 显式传 `apply_source_overlay=False`（`output/typst/overlay_ops.py:378,524`），而 `typst` / `typst_visual` 从不调用。
  2. `source/cleanup/image_page.py:21-43`（`prepare_background_covers` 贴邻近 pixmap）仅在 `route == "text_layer_only"` 可达（`source/cleanup/route_decider.py:17-25`），但 `typst_visual` 传 `strategy="visual_cover"`（`workflow/modes.py:184`），`typst` 传 `None -> "auto"` 或公式页 `"visual_cover"`（`source/background/stage.py:70-82`）。
  3. 扫描件专用扩框函数 `expand_image_page_item_rect`（`IMAGE_ITEM_REDACTION_PAD_X=2.5 / TOP_Y=6.0 / BOTTOM_Y=3.0`，`source/cleanup/redaction_padding.py:43-49`、`source/cleanup/config.py:15-17`）**全仓零调用方**。
- **结果**：当前所有活跃渲染路径——`typst`/`typst_visual`（`visual_cover_execution.py:33-50` + `fill.py:519-527` + `output/typst/emitter.py:37`）、`overlay`（`output/typst/block_renderer.py:78-89,197-203`）与 `rpr_fit`（`backend/rendering-engine/engine/src/retain/job-model.js:219-224` + `output/pdf/overlay-pdf.js:223-225`）——对扫描件均只画**单色实心直角矩形**。

### 1.2 三类症状的代码级根因定位

| 症状类别 | 代码根因与源码位置 | 实际表现 |
| :--- | :--- | :--- |
| **A. 漏遮**（残字、字尾毛刺、边缘露头） | 1. **分条/拼块扫描件路由漏判**：`analysis/profile/image_background.py:20-40` 只查单张最大图（≥75% 面积），漏调 `page_has_tiled_background_images`；叠加 `analysis/profile/kind.py:15-23` 中 `mixed_complex` 死分支，条带扫描件回落为 `"editable_text"`，漏掉隐藏文本层剥离并误走 `overlay`。<br>2. **Typst 盖块裁回 `inner_bbox`**：`output/typst/block_renderer.py:78-89,198-203,221,237,283` 把未外扩的 `inner_bbox` 与 `cover_bbox` 求交，丢弃 `cover_geometry.py` 算出的 1–3pt 外扩；`_build_toc_entry_typst`（`:267-268`）无盖块。<br>3. **扫描件段落底部启发式截断**：无行级 bbox 时 `paddle_normalize.py:221-242` → `paddle/content_extract.py:11-15,137-160` 的 `tighten_text_bbox` 按写死行距 `12.0pt` / 字符宽 `5.2pt` 收缩 `y1`，宽松行距或含行内公式段落易被削掉底行。<br>4. **公式保护区粗暴挖空**：`policy/formula_guard.py:15-16,28-30,85-95` 传入 `text_rects` 却**未使用**，固定外扩 `±8pt`（X）/ `±12pt`（Y）后从相邻文本遮盖框硬扣除（`stage.py:63-66`），公式上下 12pt 正文露字。<br>5. **旋转与兜底盲区**：`rpr_fit` 在 `visual_profile` 未命中时直接退回未外扩原 `bbox` + 纯白 `[1,1,1]`（`job-model.js:219-224`）；`pikepdf_overlay.py:28-30,51-57` 未归一化 `/Rotate != 0` 页面。 | 条带扫描页残留底层英文、字尾/底行露出毛刺、行间公式紧邻正文边缘漏遮。 |
| **B. 过遮**（啃掉表格线、图框、公式） | 1. **无障碍物感知的均匀外扩**：`layout/typography/cover_geometry.py:10-41` 固定外扩 `1.0–3.0pt`，对相邻表格线、框线、插图、非翻译块零感知。<br>2. **矩形合并过度吞噬间隙**：`source/cleanup/item_rects.py:9-17` → `source/rects.py:6-9,36-75` 允许合并后面积膨胀至 `RECT_MERGE_MAX_AREA_GROWTH_RATIO = 2.4` 倍，紧邻多列单元格或标签易吞掉中间竖线/边框。<br>3. **`rpr_fit` 遮盖层不避让障碍物与公式**：`rpr_fit` 仅排译文时避让 `obstacles.py`，画 `page.covers` 直接实心平涂（`overlay-pdf.js:223-225`）。<br>4. **双层叠涂产生回字框**：`stage.py:75` 先在 `cleaned_background_pdf` 涂 `cover_bbox`，`emitter.py:37` 又以 `include_fill=True` 叠画 `inner_bbox`，两次取色稍有偏差即显「嵌套框」。 | 表格竖线/横线被咬断、图框残缺、同块出现内外双色嵌套框。 |
| **C. 补丁感强**（色差方块、灰底/黄纸/渐变失效） | 1. **纯平涂无羽化、无渐变重建**：无法匹配扫描件常见的书脊暗影、四角渐晕、泛黄纸纹与渐变灰底。<br>2. **`source/background/fill.py` 取色 5 处系统缺陷**：<br>　① 框内非白主色抢跑（`fill.py:55-57,299-322,361-365`）：`bin_size=8` 分桶占比 ≥35% 且 `max(RGB) < 0.98` 即不看框外直接返回，泛黄/浅灰纸必触发且相邻块产生肉眼色阶差；<br>　② 固定外环 `MARGIN=6.0pt` 易扫入邻行字/表格线，`spread > 72` 时一刀切截掉最暗 20%（`fill.py:59-79,278-296,377-411`），造成亮白补丁及 `spread=71/73` 跳变；<br>　③ `return robust_fill or _sample_clean_neighbor_fill(...)`（`fill.py:64-70,394-402`）中只要像素 ≥24 `robust_fill` 恒非空，干净邻域兜底实际不可达；<br>　④ RGB 三通道独立取中位数（`fill.py:72-78,289-295,404-410`）拼出伪色相；<br>　⑤ `visual_profile/sampler.py:64` 硬编码 `page_background = (1.0, 1.0, 1.0)`，缺少页级纸张底色锚点。<br>3. **有损压缩割裂**：开启 `pdf_compress_dpi > 0` 时背景图以 JPEG q=78（CMYK q=56）重压（`image_ops.py:14-15,37-69`），与锐利矢量纯色块边界对比强烈。 | 泛黄/灰底扫描书满页「贴膏药」感、相邻段落底色不一致、书脊渐变处断层明显。 |

### 1.3 分档、低成本可落地改进方案

| 档位 | 核心改造方案 | 依赖变化 | 单页额外开销 | 预期收益 |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 0**（立即止血，低风险） | ① `image_background.py` 接入 `page_has_tiled_background_images` 并修复 `kind.py` 死分支；<br>② 修复 `block_renderer.py` `cover_bbox` 裁切、为 `_build_toc_entry_typst` 补遮盖，对背景已预清理页关闭 `emitter.py` 重复 `include_fill`；<br>③ 重写 `fill.py` 取色：常规浅纸关闭框内抢跑、先估页级纸张底色锚点（写入 `visual_profile`）、外环按相对亮度过滤墨迹后取**最近真实像素 / medoid**、修复 `clean_neighbor` 不可达与 `spread=72` 跳变；<br>④ `formula_guard.py` 启用 `text_rects` 动态收缩 guard，避免啃正文；<br>⑤ 扫描件关闭 `tighten_text_bbox` 截断；<br>⑥ `cover_geometry` 与 `rpr_fit` 遮盖框引入障碍物（表格线/公式/非译块）逐边钳位，收紧 `RECT_MERGE_MAX_AREA_GROWTH_RATIO`（`2.4 -> 1.35`）。 | **零新增依赖** | 接近 `0 ms`（去掉双层叠涂反而略快） | 根治条带扫描错路由、公式旁漏遮、色阶跳变、嵌套回字框与过度合并吞表格线。 |
| **Tier 1**（主力解法，性价比最高） | **墨迹连通域掩膜 + 表格线保护 + 四边双线性渐变羽化修补**（纯 `Pillow` + `PyMuPDF`，仅对扫描/图片背景页生效）：<br>1. 按 `cover_bbox + 4pt` 截取局部区域（150–200 dpi）；<br>2. 取四条外边非墨迹像素构造 **Coons / 双线性背景场**（天然还原黄纸/灰底/书脊渐变）；<br>3. 计算 `bg - pixel` 墨迹掩膜，利用行/列长连续暗像素投影**排除贯通横/竖表格线与图框**；<br>4. 仅对文字墨迹掩膜做 `1–2px` 形态学膨胀（彻底吃掉锯齿与字尾毛刺且不碰表格线），以 `2px` 高斯模糊作为 alpha 贴回重建背景（可选叠加微弱纸张噪点抑制平滑塑料感）。 | **零新增依赖**（纯 Pillow `ImageFilter` + PyMuPDF，安装包 `+0 MB`） | 约 `20–80 ms`/扫描页（按块局部裁剪） | 解决约 **80%** 扫描件遮盖痛点：同时消除漏遮、啃线与「贴膏药」硬边色差。 |
| **Tier 2**（可选增强，复杂底纹/照片叠字） | 仅当某块四边像素方差超过阈值（彩底教材、带底纹表格、照片叠字）且环境已安装 `opencv-python-headless` 时，以 Tier 1 墨迹掩膜调用 `cv2.inpaint(..., INPAINT_TELEA, 3)`；未安装时无感回退 Tier 1。 | 可选扩展依赖（不进入核心桌面/Docker 镜像） | 仅触发高纹理块，约 `50–150 ms`/页 | 覆盖扫描杂志、彩底教材、复杂水印表格等极端页面。 |

### 1.4 其他识别与排版渲染现存短板

1. **伪可编辑扫描件跳过 `ocr_crop` 公式编号补强**：`services/document_schema/formula_number_ocr.py:279-281` 以 `if pdf_page.get_text("words"): continue` 一刀切跳过所有含文字层页面，导致带粗糙隐藏 OCR 层的扫描 PDF 永远无法走 `scan_ocr` 补号。建议改为结合 `pseudo_editable_scan` 画像放行。
2. **`rpr_fit` 误走 Typst 公式降级 + 能力割裂**：
   - `output/rpr_fit/renderer.py:87-96` 复用了为 Typst/`mitex` 准备的 `sanitize_typst_markdown_for_compile`（`inline_math.py:455-470` 将 `\mathscr` 降级 `\mathcal`、去 `\left`/`\right` 等），再喂给原生支持完整 LaTeX 的 MathJax，白白损失公式保真度。
   - **字体与能力边界（核验纠偏）**：`rpr_fit` 默认字体为**思源宋体**（`Source Han Serif SC` / `Noto Serif CJK SC`），当用户选择其他字体时，`workflow/engine_dispatch.py:24,35-38` 会触发 `font_unsupported` 自动回退 Typst；同时不支持 `dual` 与 `extract_selected_pages`（`:29-34`）、`output/rpr/text.py:14,76-81` 丢弃行内加粗/斜体、`drawings.json` 400 MB 上限在重矢量书易触发整本回退（`renderer.py:171,288-293`）。
3. **默认 Typst 拟合宏双轨割裂与障碍物盲视**：
   - `output/typst/fit_helpers.py:48-66`（用于默认 `typst`/`typst_visual`）缺少 `overlay` 分支（`:127-166`）的 `4.2pt` 紧急缩字号与行距回弹；
   - `layout/payload/collision.py:13-50` + `collision_context.py:30-45` 仅比较相邻译文块，对插图/表格/行间公式完全盲视，且双栏页左右栏交错排序时同栏上下段无法配对；
   - 建议将 `rpr_fit` 已成熟的译后 `formula_check`（裸 LaTeX / 渲染失败巡检并回贴原公式区）反向移植到默认 Typst 链路。
4. **目录/符号表与实验适配器边角**：`symbol_pages.py:621-623` 强依赖 PDF 文本层 span（扫描件跳过）；`output/toc_replace/plan.py:563-565` 遇 `page.rotation != 0` 整页放弃；`provider_adapters/mineru_content_list_v2_adapter.py:60-77` 将页宽高设为块最大 `x1/y1` 导致后续缩放坐标拉伸（当前主线 MinerU 不走此实验路径，升级前需先修）。

---

## 二、设置项、默认值与高消耗 / 冗余功能体检

### 2.1 P0 级隐性断链、失效与语义反转清单

1. **前端默认填 `paddle_api_url` 静默废掉自动分片与 `>100MB` 豁免**：`frontend/src/js/features/workflow/payload.ts:140-142` 在留空时固定填入 `"https://paddleocr.aistudio-app.com"`；而 Rust `services/job_validation.rs:368`（`>100MB` 豁免）与 `ocr_flow/paddle.rs:97`（`should_chunk_local_paddle_pdf`）均要求 `paddle_api_url.trim().is_empty()` 且从未剥离官方默认域名。结果：**所有前端默认配置提交的 Paddle 任务均无法触发本地分片与大文件豁免**。
2. **LLM 三项请求参数大面积失效或语义反转**：
   - **`timeout_seconds`（默认 120，可选 60/120/180/300）**：`deepseek/client.py:471-472` 仅在调用方入参恰为 `120` 时才套用用户值；但 classic 主链通过 `TimeoutPolicy` 传入 `20–75s`（`translation_client.py:104,143,211,285,323,369`），`engine="agent"` 硬编码 `300s`（`agent_openai.py:22,197`），导致 UI 选 `300s` 在两条主链路**完全不生效**。
   - **`max_retries`（默认 2，可选 0/1/2/3/5）**：classic 主路径显式传 `http_retry_attempts = 1/2` 绕过 `client.py:473`（`if max_attempts is None`）；未传分支把 `max_retries` 原样当 `max_attempts` 传（`translate_only_pipeline.py:417` 少 `+1`），叠加 `client.py:524` 的 `int(max_attempts or HTTP_RETRY_ATTEMPTS)`（`HTTP_RETRY_ATTEMPTS=2`），造成 **UI 选 `0 次（不重试）` 实际跑 2 次（重试 1 次），选 `1 次` 反倒只跑 1 次（0 重试）**。
   - **`temperature`（默认 0.2）**：`client.py:467-468` 仅在调用方传入 `0.2` 时覆盖，而单块/公式/续段/修复/领域推断与 `agent_openai` 几乎全硬编码 `temperature=0.0`，仅 `translate_batch_once`（`:367`）传 `0.2`。
3. **`reasoning_effort="disabled"` 直发非法字面量**：`model-constants.ts:52` + `payload.ts:194-196` → `client.py:512-513` 直接发送 `body["reasoning_effort"] = "disabled"`（Rust 未校验），未映射为 OpenAI `"none"` 或厂商 thinking 开关，主流接口直接返回 HTTP 400。
4. **`workers=0`（自动）对公网第三方 DeepSeek 中转给 `1000` 并发**：`backend/rust_api/src/models/input/resolved.rs:8,55-68` 仅对 loopback/RFC1918/ULA 降为 `4`，只要 `model.contains("deepseek")`（如 OpenRouter / SiliconFlow / 公网中转）即判 `1000`（Python 侧非官方域名虽限初始 `32`，仍易瞬间打爆 429）。
5. **滞后模型名 `deepseek-v4-flash` 残留（已按交叉核验精准定位）**：全仓现行默认模型真源为 **`deepseek-flash`**（`model-constants.ts:1`、`desktop-config.js:6`、`deepseek/client.py:33`、`mcp/retainpdf_mcp.py:143`、`ai_service/config.py:27,54` 均已对齐）；真正滞后残留无效模型名 `deepseek-v4-flash` 的代码位置是 **`docker/delivery/docker/web.env:19`** 与 **`desktop/scripts/prepare-app.mjs:695`**。
6. **“使用最新设置重翻”误命中旧缓存 & 缓存键缺失**：`StageRetryTools.tsx:107-118` 未传 `bypass_cache: true`（Rust `stage_retry.rs:134-140` 仅在 `force_full_reprocess` 时设置），且 `llm/shared/cache.py:78-104` 缺失 `math_mode`、`temperature`、`top_p`、`reasoning_effort`、邻接上下文、`text_flow` 与 `repair_profile`。
7. **`allow_partial_export` 泄漏进上游 LLM 请求体**：`llm/shared/stage_options.py:3-14` 未将 `allow_partial_export`（`translate_only_pipeline.py:185`）列入 `EXTRA_BODY_EXCLUDED_OPTION_KEYS`，开启后会直接透传至上游 HTTP JSON 请求体。
8. **`browserConfig.translationOptions` 双 schema 冲突**：`API 设置` 存 camelCase 任务项（`dialog-values.ts:186-198`），`翻译与 Agent` 存 snake_case 引擎项并在桌面端覆写同一键（`desktop-persistence.ts:98-102`、`desktop-config.js:409-413`）；Web 端清空 `customRulesText` 后因 `dialog-sync.ts:114` 用 `||` 回退，重开对话框会复活已删规则。

### 2.2 跨层默认值差异速览

| 配置项 | 前端 / 桌面端 | Rust API | Python 流水线 | Docker env | 建议统一真源 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `ocr.provider` | `paddle` | `mineru` (`defaults.rs:7-9`) | `mineru` (`stage_specs.py:565`) | `paddle` | 统一为 `paddle` |
| `render.render_mode` | `auto` | `typst` (`defaults.rs:19-21`) | `typst` (`stage_specs.py:414`) | 随前端 | 统一为 `auto` |
| `body_font_size_factor` / `leading` | `0.95` / `1.08` | `0.95` / `1.08` | `1.0 / 1.0` (`stage_specs.py:421`)；`0.9215 / 0.988` (`layout.py:2-3`) | — | 统一为 `0.95` / `1.08` |
| `translation.mode` | `sci` | `sci` | `stage_specs.py:293`=`sci`；内层多处=`fast` | — | 统一为 `sci` |
| `translation.batch_size` | `8` | `8` (`defaults.rs:34`) | `stage_specs.py:291`=`1`；`BatchPolicy.plain_batch_size=1` 但 `batching.py:41` 取 `max` 变回 `8` | — | 见决策项（落地 `1` 或限字数安全小批 `2–4`） |
| `source_cleanup_strategy` | `pikepdf_text_strip` | `pikepdf_text_strip` | `normalize_source_cleanup_strategy("")` 回退 `typst_fill` (`layout.py:68-72`) | — | 空串统一回退 `pikepdf_text_strip` |
| `DERIVED_CACHE_RETENTION_DAYS` | 桌面 `14` 天 | `0`（不清理，`app/cleanup.rs:55-58`） | — | 未设 (`0`) | Docker `app.env` 默认补 `14` |
| `UPLOAD_MAX_PAGES` | — | MinerU `600` / Paddle `999` | — | `300` (`app.env:25`) | Docker 放宽对齐 Provider 上限 |
| `DEEPSEEK_STREAM` / `TRUST_ENV_PROXY` | 桌面均 `true` | — | 默认均 `false` | 未设 | 明确文档或对齐流式默认 |

### 2.3 设置项四栏优化决策表

| 决策分类 | 涉及配置项 | 核心理由与处理方式 |
| :--- | :--- | :--- |
| **一、建议优先修默认值 / 断链** | `paddle_api_url`、`timeout_seconds` / `max_retries` / `temperature`、`reasoning_effort="disabled"`、`workers=0` 公网第三方判据、`web.env` 与 `prepare-app.mjs` 的 `deepseek-v4-flash`、重翻 `bypass_cache`、`allow_partial_export` 排除、`browserConfig.translationOptions` 拆分、`layout_split_formula` 默认勾选对齐 | 属于真实 Bug、参数失效反转或配置覆盖冲突，修复后立竿见影止损。 |
| **二、建议折叠或合并简化** | 合并 `API 设置 → 任务选项` 与 `翻译与 Agent`（消除重复的“自定义翻译规则”双框）；收拢 `top_p`、`batch_size`、4 项 `inner_bbox_shrink_*`、4 项 `layout_deform_*`、`MinerU poll_interval/poll_timeout` 进高级折叠或仅留 API/env；主界面 `渲染模式` 收敛为 3 档（`自动` / `双语对照` / `译文覆盖`）；`compile_workers` 从 UI 移除（`book_renderer.py:637` 直接 `del`，`overlay`/`dual` 已自动封顶）；选择 `rpr_fit` 或 `engine="agent"` 时置灰提示被忽略项（如 `rpr_fit` 仅支持思源宋体，非思源宋体会在 `engine_dispatch.py:24,35-38` 触发 `font_unsupported` 回退 Typst） | 显著降低普通用户心智负担，消除“改了参数却被静默忽略”的困惑。 |
| **三、建议淘汰或标「实验性/高消耗」** | **直接从 UI 淘汰（API 兼容弃用）**：`classify_batch_size`（100% 死配置）、`translationMode="precise"`（无分支且关掉领域推断，质量低于 `sci`）、`toc_context="rules"`（只写诊断不改文档）、`MinerU extra_formats`（零消费纯增耗）、`source_cleanup_strategy` 三个等价死别名（`bbox_text_strip`/`legacy`/`redact_restore_formulas`）。<br>**保留但显式标注「实验性 / 显著增耗」并默认关闭**：`engine="agent"`（全串行 2–4× 耗时/Token 且忽略多数设置）、`tables="agent"`（逐表串行、任一格失败整表回退）、`toc="agent"` + `toc_context="model"`（发 PNG 多模态请求，纯文本 `deepseek-flash` 必报错）、`repair_profile="quality"`（源码注释已指出对警告级英文残留成功率极低）、`context_mode="all"` / `glossary_mode="all"` / `memory_mode="broad"` | 杜绝误选死配置或隐性高消耗选项导致账单暴涨、耗时翻倍或质量倒退。 |
| **四、建议保持不变** | `ocrProvider="paddle"` + `PaddleOCR-VL-1.6`（VL-1.8 跨页三项默认关闭）、`math_mode="direct_typst"`、`render.engine="typst"`（`rpr_fit` 探针解锁）、`context_mode="needed"`、`glossary_mode="matched"`、`repair_profile="fast"`、`font_unify_mode="role_min"`、`pdf_compress_dpi=0`、`symbol_replace=true`、`toc_mode="reflow"`、前端 `render_mode="auto"`、1800s+动态扩容超时、桌面安全默认项（`safeStorage`、`allowPrivateProviderUrls=false`、`maxRunningJobs=4`、`derivedCacheRetentionDays=14`、`translationCacheTtlDays=90`） | 默认主链路经过大量真实样本打磨，稳健成熟。 |

---

## 三、翻译效果增强与 Token 降耗

### 3.1 高 ROI 质量增强（几乎零新增 Token）

1. **修复正常译文误杀与误截**：
   - `llm/shared/response_parsing.py:14-17,77-82`：纯文本译文只要包含英文词 `decision`（如 Markov decision process）、`translations`（刚体平移）或 `item_id`，JSON 解析失败后命中 `_PROTOCOL_SHELL_HINT_RE` 会直接抛 `ValueError`。建议收紧为结构化协议壳特征（如 `"translated_text"\s*:`、`<<<ITEM\b`、代码围栏）。
   - `core/payload/parts/result_entries.py:6-24,61-83`：`salvage_reasoning_leak` 不核对关键词是否来自原文，正常中文段落出现「按照规则」+「更简洁/可译为」即可被截成最后一个引号短语。建议对齐 `self_correction.py:133` 的原文对照与长度护栏，禁用激进引号兜底。
2. **补齐 `direct_typst` 默认模式三大质量盲区**：
   - **硬术语占位冲突且跳过校验**：`single_item_flow.py:128` 在 `direct_typst` 下仍插 `<t1-xxx/>` 占位符，但 `translation_direct_typst_guidance.txt:9` 与 `session_context.py:76` 禁止输出占位符，且 `llm/validation/quality.py:164-165` 直接跳过 `review_placeholders`，模型删改占位符零告警进终稿。
   - **半译英文残留漏检**：`llm/validation/english_residue.py:209` 在 `direct_typst` 下只要含 **1 个汉字**即判非纯英文；而 `looks_like_mixed_english_residue_output`（`:259-264`）将单段残留与**整段 `source_text`** 算 `SequenceMatcher >= 0.82`（`:118-119`），前半段翻译后半段照抄英文完全漏检。建议改为按子句/滑窗对齐源文。
   - **货币 / 变量符号误报**：`direct_typst_math.py:44-51` 将原文 `$50`、`$12.59` 判为奇数 `$`，向 Prompt 注入错误「OCR 丢失 `$`」提示（`prompt_protocols.py:58-59`）并触发最多 6 轮重试。可直接复用 `backend/translation-agent/retainpdf_translation_agent_engine/agent_flow.py:249` 已实现的 `escape_currency`。
3. **修复上下文窗口方向、分句、缓存键与兜底质量**：
   - **前文窗口截掉紧邻段**：`services/context/windows.py:53-62,126` 拼 `[item_{i-2}, item_{i-1}]` 后从左截前 360 字符，应改为**从右截取尾部 360 字符**保留紧邻 `item_{i-1}`，并排除接续组成员防重复拼接。
   - **分句劈开公式与缩写**：`common.py:18` 的 `SENTENCE_SPLIT_RE` 会劈开 `$f(x;\theta)$` 与 `Fig. 1` / `et al.`，且 `sentence_level.py:143` 漏 `restore_runtime_term_tokens`。
   - **兜底与术语精度**：`services/finalization/untranslated.py:119,201-244` 兜底请求补回领域指导/术语/`direct_typst` 规则并修复接续组重复写成员块；`core/terms/glossary.py:16,139-142` 支持首字母大写与常见复数匹配；删除 `rule_profile_computational_chemistry.txt:22` 会污染译文的 `[possibly inaccurate]` 要求；择优把 `translation-agent` 零 LLM 成本的 `extract_abbreviations` 接入现已闲置的 `AbbreviationEntry`（`execution_plan.py:105-114`）。
4. **打通多模型 / 推理模型 / 思考模型与兼容代理**：
   - `deepseek/client.py:206-214,467-471,503,507,519-520,564-571,646-661`：按模型族豁免 OpenAI `o1`/`o3`/`gpt-5` 的 `temperature=0.0` 防 400；全链剥离 `<think>...</think>` 防止本地 Qwen3/R1/QwQ 思考过程泄漏进译文；非流式 `message.content` 加 `None` 防空；流式补 `stream_options={"include_usage": true}`；进程内缓存 `(base_url, model)` 的 `json_schema` 能力避免中转网关每次先打必败 400；修正 `domain_inference_system.txt:10-13` 等处的中文/`$...$` 硬编码冲突。

### 3.2 高消耗低收益机制精简（预计单本 500 块立省 ~15–25% Token、异常重试降 50–70%）

1. **提示词去重 + 守住前缀缓存命中率**：
   - `translation_task_plain_text.txt:1-12` 几乎逐条复读 `translation_system_plain_text.txt:1-17`（位于 user 轮次无法命中前缀缓存），且「只输出纯译文 / direct_typst」单请求重复 **4–5 遍**，每块白烧约 200–300 非缓存输入 Token（500 块文档约 10–15 万 Token）。将静态规范统一沉入 system、精简 user 模板。
   - 统一把逐块动态命中的术语与记忆放进 **user 侧**（补全 `prompt_protocols.py:184-206` 对 `_scoped_terms_guidance` 的消费，移出 `batched_plain.py:47`、`plain_text_retry_actions.py:40,83`、`direct_typst_repair.py:77`、`sentence_level.py:115,137` 中把 `merged_guidance` 塞入 system 的做法），避免击穿 DeepSeek 前缀缓存。
2. **停用接续组盲猜 JSON 双份输出**：`prompt_protocols.py:240-270` 的 `group_member_json_user_prompt` 不传各 member 原文却让模型同时吐 `translated_text` + `member_translations`（**输出 Token 翻倍**且 JSON 下 LaTeX 反斜杠易损，`cache.py` 缓存还丢弃 `member_translations`）。建议改用纯文本整段翻译 + `core/payload/parts/group_split.py` 按公式锚点与比例切分（与 `translation-agent` 一致，立省 50% 输出 Token）。
3. **解决 8 条合批配置矛盾 & 收敛机械重试风暴**：
   - `control_context.py:63-68` 已因协议破壳率将 `plain_batch_size` 设为 `1`，但 `batching.py:41` 用 `max(configured=8, 1)` 仍按 8 条（最高 9600 字）压进 25s 超时，超时后整批退尾队列逐条重译（2× Token）。建议统一落地单条或按总字符 ≤2000 限流的 2–4 条安全小批。
   - 去重 `translation_client.py:76-151` 逐字 100% 相同的两份函数；将 `MathDelimiterError` 的 3+3=6 轮同参 `temp=0.0` 重试收敛为 1 次带错误反馈的定向修复；补齐 `TruncatedTranslationError` 捕获。
   - 修复 `workflow/phases/repair.py:320-331` 漏传 `max_items`（原意 `fast=4` 实际跑 `64`）并去掉 `translate_only_pipeline.py:488-496` 对同一批未解决项的无上限二刷；将 `batch_runner.py:327-352` 早期尾队列改为非阻塞或主队列末期再排，避免满载时叠加 1.5× 并发。
4. **移除意外跨服务商调用与空转开销**：
   - 删除 `workflow/phases/repair.py:144-169` 在非 DeepSeek 任务下检测本机 `DEEPSEEK_API_KEY` 擅自切往 `api.deepseek.com` 的逻辑（隐私与意外计费风险），并修复 `garbled_reconstruction.py:211,219,332,358` 先还原再校占位符的自拒计数 bug。
   - 明确处置默认空转的 `job_memory`（`pending_units.py:189-203` 默认 `snapshot_readonly`，新任务无旧文件且不写回）、未接线的 `single_slow`（`batching.py:135-140`）以及 `engine="agent"` 前期白跑并被丢弃的 `infer_domain_context` / 上下文窗（`execution_plan.py:53`、`agent_flow.py:829`）；`domain_context.py:35-42` 对前 2 页加 4000 字符截断并移除 Windows 无效的 `SIGALRM`。

---

## 四、整体架构、性能热点与交付清理

### 4.1 桌面端、Docker 与安全止血（最高 ROI，半天内可完成）

1. **消除 51.6 MB 重复字体与本地 `.env` 打包泄漏风险**：
   - `backend/fonts/SourceHanSerifSC-{Regular,Bold}.otf` 与 `desktop/assets/fonts/` 中同名文件 SHA-256 完全一致（重复 47.75 MB）；打包时 `desktop/package.json:40` 的 `"assets/**/*"` 将 `desktop/assets/fonts/`（51.6 MB）打进 `app.asar`，`prepare-app.mjs:821-831` 又复制一份到 `extraResources`。移除重复副本并排除 `assets/fonts/**` 可**立减安装包约 51.6 MB**（同步清理 `desktop/assets/tray/nina.v@example.com`）。
   - `desktop/scripts/prepare-app.mjs:712-715` 无 `filter` 整体复制 `backend/scripts`，不仅将 299 个文件 / 57,953 行 `devtools/` 塞进安装包，且**本地打包时会把 `backend/scripts/.env/*.env` 密钥直接打进安装包**；同时 `:549-573` 把 `frontend/src/`（3.09 MB）与 `frontend/tests/`（4.92 MB）打进 `app.asar`，`:628-686` 含已失效的旧 `.js` 改写死逻辑，`:695` 残留 `deepseek-v4-flash`。必须加复制白名单/过滤。
   - **修复桌面主进程崩溃与串行启动**：`desktop/main.js:248` 引用未声明变量 `appRoot`（仅 `:49` 传属性 `{ appRoot: __dirname }`，开发态回退路径必报 `ReferenceError`）；`:542,562,620-629` 将 `retainpdf-ai` 与 `rust_api` 健康等待改为并行。
2. **修复失效 `.dockerignore` 与 Docker 交付功能断裂**：
   - `.dockerignore:9-18` 仍写旧目录名（`front_docker/`、`rust_api/target`、`desktop_app/`），导致 `backend/rust_api/target`、`backend/scripts/.env`、`auth.local.json`、`data/`、`experiments/`、`**/node_modules` 全进构建上下文且有 `.env` 入镜像风险。
   - `docker/Dockerfile.app:102-117` 未复制 `backend/{table-agent,toc-agent,translation-agent,config}`（启用 Agent 即 `ModuleNotFoundError`）且未打包/启动 `ai_service`（`/api/v1/ai/ask` 在 Docker 恒 502）；`docker/Dockerfile.web:20-33` 仅删 `node_modules` 与 4 个文件，直接把 `frontend/src/` 和 `tests/` 暴露在 Nginx 根下。

### 4.2 Rust API 关键热点、竞态与磁盘盲区

1. **移除读路径写截断竞态 + 消除 JSONL `O(N^2)` 扫描**：
   - `services/jobs/live_stage/pipeline_events.rs:61-63` 在只读 `GET` 接口调用 `repair_trailing_jsonl(path)`（`job_events/jsonl.rs:39,52` 以写模式打开并 `set_len` 截断尾部），前端每 `1000ms` 轮询（`runtime-polling-state.ts:3`）且列表页逐条重拉全量事件（`presentation/listing.rs:25-28,67`），存在截断 Python worker 正在写入行的竞态风险。同时写路径 `jsonl.rs:28` 每次追加 1 条都全文件重解析。
   - **修法**：读路径改为纯容错解析（忽略末尾未换行残行、严禁打开写句柄）；写路径不再每次全文件扫描（仅启动恢复或仅校验末行）。
2. **节流 Worker stdout 落库 & 停止非终态全量 `stat` / 重插**：
   - `process_runner/io_support.rs:38-59` 每读一行 stdout 都在 Tokio 异步任务同步调 `persist_runtime_job_with_resources`（`job_events.rs:139-147` 委托 `:23-36`）→ 连开 2 次 SQLite 连接、对 ~17 个路径做 `std::fs::metadata`（`storage_paths/registry.rs:25-267`）、再全删重插 `job_artifact_entries`（`db/job_writes.rs:366-395`），且无界缓存全量 stdout/stderr 存入 `jobs.result_json`。
   - **修法**：普通日志行内存聚合 + 节流持久化（仅阶段/进度变更或按 `500ms–1s` 刷盘），非终态跳过 `collect_job_artifact_entries` 与表重插，并限制落库 `stdout/stderr` 上限。
3. **修复失败上传孤儿文件与重复 zip**：
   - `services/jobs/creation/upload.rs:61-85` 先写盘再校验大小/页数/PDF 合法性，失败返回 `Err` 却**未删目录也未入库**，`db/retention.rs:90-147` 永远不会回收。应改为先检查大小、任一失败立即 `remove_dir_all`。
   - `services/artifacts/bundle.rs:37,180-197` 持全局单锁全量读内存压缩，且额外往 `rendered/<job_id>.zip` 写第二份立刻又被 `intermediates.rs:89-95` 当废弃清理的副本；建议移除重复副本并流式写入。
4. **释放 Tokio 线程阻塞与优雅停机**：
   - `execution_queue.rs:21-38` 取消每 `250ms` 新开 SQLite 轮询，改为 `tokio::select!` 等信号量 + 取消 `Notify`；
   - `derived_artifacts/{preview,side_by_side,pdf}.rs` 迁入 `spawn_blocking`（`preview.rs` 补临时文件原子 rename 与同路径去重锁；`pdf.rs:50-54` 兼容 Windows `qpdf.exe`）；
   - `main.rs:16-21` 在 Unix 增补 `SIGTERM` 监听，避免 Docker 停机直接硬杀。
5. **可选磁盘 TTL 清理（中长期）**：为 `formula_cache`（`png_renderer.py:15`）、`data/downloads/<job_id>.zip`、`preview-*.jpg` 与陈旧 Failed/Canceled 目录补充按天 TTL 可选清理。

### 4.3 死代码、MCP、AI Service 与 CI 清理

- **确认可归档/删除的死代码**：`frontend-react/`（324 文件 / 9,376 行 / 3.66 MB，最后提交 2026-06-14，全仓零引用）；`backend/rust_api/src/ocr_provider/paddle/{json_sci.json,paddle_ocr_json_split.pdf,json_full.json}`（约 1.55 MB 未引用样例）；`backend/scripts/services/rendering/legacy/`（Phase 4B 后仅剩 85 行转发层，可直接改 4 处调用点后删除）；`experiments/`（76.55 MB，大于整个 `backend/`，建议后续独立归档或移出主仓库）。
- **MCP & AI Service 轻量修复**：`mcp/retainpdf_mcp.py` 补端口失效自动重探（`:151`）、复用 `AsyncClient`（`:187` 等）、修复 `provider == "mineru"` 误回退 `paddle_token`（`:234`）、切离已废弃 `/reader/ai/chat`（`:536`）；`backend/ai_service/retainpdf_ai/app.py:400-405` 补 SSE 断连取消信号避免客户端中止后继续烧 LLM 轮次。
- **依赖真源与 CI 门禁补齐**：统一根 `pyproject.toml` 与 `backend/packages/retainpdf-core/pyproject.toml` 的版本及 Python 约束，将 `desktop/requirements-ai-service.txt` 纳入同步脚本并停止维护已放弃的 macOS/POSIX desktop requirements；补齐 PR CI 对 `desktop npm test`、`frontend typecheck/test`、`ai_service pytest` 与全量 `cargo test` 的覆盖，并修复 `release-desktop.yml:146,185,193` 漏检依赖与重复烟测、`frontend/scripts/build-css.mjs:49-68` `--watch` 误用 `spawnSync`。

---

## 五、分批可执行路线图（Batch A–E）与待你拍板的决策清单

每批次相互解耦、可独立 PR 合入与验收；所有工作量均为**方案估值**，具体排期由你拍板决定。

| 批次 | 主题与目标 | 核心改动范围 | 预估工作量（方案估值） | 预期收益 | 风险边界 | 验收命令 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Batch A** | **安全止血、打包瘦身与 P0 设置断链修复** | `.dockerignore`、`desktop/package.json`、`desktop/scripts/prepare-app.mjs`、`desktop/main.js`、`docker/delivery/docker/web.env`、`frontend/src/js/features/workflow/payload.ts`、`backend/rust_api/src/services/job_validation.rs`、`backend/rust_api/src/models/input/resolved.rs`、`backend/scripts/services/translation/llm/providers/deepseek/client.py`、`stage_options.py`、`StageRetryTools.tsx`、`dialog-sync.ts` | **1–1.5 天** | 消除 `.env` 打包泄漏风险、安装包立减 ~51.6 MB、修复 `appRoot` 崩溃、恢复前端 Paddle 自动分片与大文件豁免、修复 `timeout`/`max_retries`/`temperature`/`reasoning_effort` 与重翻缓存命中 | 极低；均为明确 Bug 或构建过滤修复，无架构破坏 | `npm --prefix desktop test`<br>`npm --prefix desktop run verify-frontend-sync`<br>`npm --prefix frontend run typecheck && npm --prefix frontend test`<br>`cargo test --manifest-path backend/rust_api/Cargo.toml`<br>`python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/translation` |
| **Batch B** | **扫描件遮盖 Tier 0 + Tier 1 升级与关键排版修复** | `services/rendering/analysis/profile/{image_background,kind}.py`、`source/background/{fill,stage}.py`、`source/cleanup/{item_rects,visual_cover_execution}.py`、`source/rects.py`、`policy/formula_guard.py`、`layout/typography/cover_geometry.py`、`output/typst/{block_renderer,emitter,fit_helpers}.py`、`visual_profile/sampler.py`、`document_schema/formula_number_ocr.py`、`output/rpr_fit/renderer.py` + 新增纯 Pillow 局部墨迹掩膜/渐变修补模块 | **4–6 天**（Tier 0 1–2 天 + Tier 1 3–4 天） | 零新依赖彻底改善扫描件/图片型 PDF 的漏遮、啃表格线与色差补丁感；打通伪可编辑扫描件 `ocr_crop`；消除 `rpr_fit` 公式降级泄漏 | 中等；影响扫描件视觉输出，需在 3–5 份真实扫描样本（白底、黄纸、灰底表格、条带扫描、公式密集页）做前后对照验收 | `python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/rendering`<br>`python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/document_schema`<br>`python backend/scripts/devtools/check_pipeline_architecture.py` |
| **Batch C** | **翻译质量增强与 Token 降耗** | `foundation/prompts/translation_*.txt`、`llm/shared/{response_parsing,prompt_protocols,cache,control_context}.py`、`core/payload/parts/result_entries.py`、`llm/validation/{quality,english_residue}.py`、`services/context/windows.py`、`services/translation/workflow/{batching,batch_runner,phases/repair}.py`、`entrypoints/translate_only_pipeline.py`、`llm/providers/deepseek/{client,translation_client}.py`、`core/terms/glossary.py`、`services/finalization/untranslated.py` | **3–4 天** | 消除正常译文误杀/误截与 `direct_typst` 三盲区；打通思考/推理模型；单本 500 块降 ~15–25% Token、异常重试降 50–70% 并保护前缀缓存；移除静默切 DeepSeek 计费风险 | 中等；涉及 Prompt 与校验阈值，须跑全套翻译回归 + 1–2 份论文真样本回放对比 | `python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/translation`<br>`python backend/scripts/devtools/check_pipeline_architecture.py` |
| **Batch D** | **Rust API 竞态/热点加固与磁盘清理** | `backend/rust_api/src/services/jobs/live_stage/pipeline_events.rs`、`job_events/jsonl.rs`、`job_runner/process_runner/io_support.rs`、`job_runner/execution_queue.rs`、`services/jobs/creation/upload.rs`、`services/artifacts/bundle.rs`、`services/derived_artifacts/{preview,side_by_side,pdf}.rs`、`main.rs`、`app/cleanup.rs` | **2–3 天** | 根除轮询读路径截断 jsonl 竞态与 stdout 逐行写库写放大；消除失败上传永久孤儿文件与重复 zip；释放 Tokio 线程阻塞并补 Linux `SIGTERM` | 中低；纯内部执行与存储加固，不改变对外 HTTP API 契约 | `python backend/rust_api/scripts/check_architecture.py`<br>`cargo test --manifest-path backend/rust_api/Cargo.toml` |
| **Batch E** | **设置中心瘦身、死代码清理与 Docker/MCP/CI 对齐** | `frontend/src/pages/home/features/{settings,credentials}/`（合并 Tab、淘汰死配置、标注实验性 Agent）、删除 `frontend-react/` 与 `rendering/legacy/` 与大体积死样例、`docker/{Dockerfile.app,Dockerfile.web,delivery/docker/app.env}`、`mcp/retainpdf_mcp.py`、`backend/ai_service/retainpdf_ai/app.py`、`.github/workflows/*` | **2–3 天** | 大幅降低设置中心心智负担；仓内减负 330+ 死文件；修通 Docker 下 Agent / AI 问答并收紧 Web 暴露面；修复 MCP 端口重探与 MinerU token bug；补全 PR CI | 中等；前端设置重构需更新视觉回归基线（`visual:check`）；删 `frontend-react/` 为不可逆清理 | `npm --prefix frontend run typecheck && npm --prefix frontend test && npm --prefix frontend run visual:check`<br>`npm --prefix desktop run verify-frontend-sync`<br>`python backend/scripts/devtools/check_docs_health.py` |

---

### 待你拍板的 8 项关键决策清单

在启动任何代码实施前，请审阅并拍板以下决策（其余明确 Bug 可默认纳入对应批次）：

- [ ] **1. 扫描件遮盖档位选择（Batch B）**：是否按 **Tier 0 + Tier 1（纯 Pillow 零新依赖墨迹掩膜 + 表格线保护 + 四边渐变羽化）** 作为主力落地，暂不引入 `opencv-python-headless`（Tier 2 留待极端彩底/照片叠字需求再按需加装）？
- [ ] **2. `translation.batch_size` 路线选择（Batch A / C）**：当前 `BatchPolicy` 注释称已退役多条合批（`plain_batch_size=1`），但实际仍因 `max(8, 1)` 跑 8 条合批。你倾向 **① 彻底统一改为 `batch_size=1`（逐块直发，协议最稳且前缀缓存命中最高）**，还是 **② 保留按总字符 ≤2000 限流的 2–4 条安全小批**？
- [ ] **3. `workers=0` 公网并发默认策略（Batch A）**：仅对官方 `api.deepseek.com` 放高并发（如上限 `64`–`128` 替代当前 `1000`），公网第三方中转站（OpenRouter / One-API 等）改为保守初值 `8`–`16` + 自适应爬升，是否认可？
- [ ] **4. LLM 请求参数 `temperature` 策略（Batch A）**：修复 `timeout_seconds` 与 `max_retries` 穿透生效无异议；对于 `temperature`，你希望 **① 允许用户覆写全部翻译块温度（推理模型自动豁免）**，还是 **② 锁定公式/结构化块为 `0.0` 并只在纯正文生效（或收进高级区）**？
- [ ] **5. 设置中心精简与死配置退场范围（Batch E）**：是否同意从 UI 移除 5 项死/负收益配置（`classify_batch_size`、`precise` 模式、`toc_context="rules"`、`MinerU extra_formats`、`compile_workers`），并把 `API 设置 → 任务选项` 中的翻译行为项合并回 `翻译与 Agent` Tab（只保留唯一一份自定义翻译规则）？
- [ ] **6. `job_memory` 翻译记忆去留（Batch C / E）**：当前因 `snapshot_readonly` 默认全程空转。你倾向 **① 保留但改为轻量 user 侧注入以保护前缀缓存**，还是 **② 简化/默认关闭，仅保留命名术语表 + 零成本自动缩写扫描（`extract_abbreviations`）**？
- [ ] **7. 历史目录与大文件清理边界（Batch E）**：是否同意直接删除已废弃 6 个月的 `frontend-react/`（324 文件 / 3.66 MB）和 `backend/rust_api/src/ocr_provider/paddle/` 下未引用样例（1.55 MB）？`experiments/`（76.55 MB）是保留在仓库还是迁出独立归档？
- [ ] **8. 实施优先顺序**：建议按 **`Batch A → Batch B → Batch C → Batch D → Batch E`** 推进（或若最急于改善扫描件体验，可 **`Batch A + Batch B`** 先行）。请确认期望启动的批次范围。
