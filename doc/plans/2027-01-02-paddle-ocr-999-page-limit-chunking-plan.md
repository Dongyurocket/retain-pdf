> Status: Approved (Final — Antigravity × Codex Medium 两轮联审定稿) | Scope: 方案 I — PaddleOCR 本地自动分片突破 999 页限制与超长文档全链路加固实施计划 | Case Baseline: 1169 页 PDF（*Fundamentals of Aerodynamics, 7th Ed.*）详情页「翻译整本」400 拦截 | Baseline Commit: `0ef6f98dd`

# 方案 I：突破 PaddleOCR 999 页限制与超长文档全链路加固详细计划方案

## 1. 问题背景、可行性结论与源码级根因取证

### 1.1 场景与可行性结论

用户在文献库详情页对 1169 页教材（*Fundamentals of Aerodynamics, Seventh Edition*）点击「翻译整本」时，界面报错：

```text
提交失败: 400 PaddleOCR API 限制: PDF 页数必须不超过 999 页; 当前文件为 1169 页
```

**结论：有办法彻底解决，且无需重构整个 OCR 流水线。**

经 Antigravity 与 Codex（Medium 推理强度）双视角源码级审阅确认：
1. 项目**已经内置** PaddleOCR 本地分片上传与结果合并基础链路（Rust 侧 `run_local_paddle_chunks` + `merge_paddle_chunk_payloads`，Python 侧 `paddle_chunked.py`），原先为突破 Paddle 单文件 `100MB` 上限引入，实际送给 PaddleOCR 官方 API 的每个分片只有 10–20 页、≤50 MiB，上游 API 从未直接收到 1169 页整本文件。
2. 但当前仅在校验层豁免了 `paddle_max_bytes`，**保留了 `paddle_max_pages = 999` 的硬拦截**，且分片实现、选页语义、重试与断点恢复在 >999 页大书场景下存在 **4 项 P0 发布阻断缺陷**与 **6 类稳定性/性能短板**。
3. **禁止“只改校验放开 999 页”的草率修法**：否则用户会从“提交瞬间收到 400”恶化为“消耗数百页付费/每日 OCR 额度后中途失败、进度跳变、选页静默丢页或结果页码错位”。方案 I 通过 **6 个有序 Batch（B0→B5）**系统性消除全部阻断点，在 B2+B3 筑牢正确性与断点恢复底盘后再正式对外放开超 999 页自动分片能力。

### 1.2 源码级根因链条与 P0 阻断项清单

详情页「翻译整本」的实际后端调用链：
1. `frontend/src/pages/home/features/library/detail/use-book-detail-translate.ts:50-87` → `frontend/src/pages/home/features/library/domain/controller.ts:201-227` 调用 `POST /api/v1/documents/{id}/translate`。
2. `backend/rust_api/src/services/library/translate.rs:13-42` 绑定文档已存的 `upload_id`，将 `workflow` 归一为 `Book` 或 `Translate`，转交 `JobsFacade::create_submission`。
3. `backend/rust_api/src/services/jobs/creation/prepare.rs:116-134` 加载 `UploadRecord` 后调用 `validate_mineru_upload_limits`。
4. `backend/rust_api/src/services/job_validation.rs:370-443` 命中 `OcrProviderKind::Paddle` 分支：即使 `chunked_upload == true`，仅把 `max_bytes` 置 `0`，仍原样传入 `limits.paddle_max_pages`（默认 `999`，来自 `config/provider.rs:68`），按整本 `upload.page_count`（1169）直接返回 400。

本次联合源码审计额外定位的 **4 项 P0 发布阻断项**与 **6 类核心缺陷**：

| 级别 | 编号 | 问题摘要 | 源码位置 | 影响 |
|---|---|---|---|---|
| **P0** | **B-1** | `validate_upload_limit` 未判断 `max_pages > 0` | `backend/rust_api/src/services/job_validation.rs:436-441` | 若简单传 `max_pages = 0`，将反向拒绝所有 ≥1 页的 PDF |
| **P0** | **B-2** | BookDetail 选页同时传 `ocr.page_ranges` 与 1-based `translation.start_page/end_page` | `frontend/src/pages/home/features/library/detail/use-book-detail-translate.ts:66-72`、`backend/rust_api/src/worker_command/stage_specs.rs:132`、`backend/scripts/services/translation/workflow/page_range.py:4-9` | 物理切页后的子集再次按 0-based 裁剪：`1-500` 静默丢第 1 页，`501-1000` / `1000-1169` 直接报 `Invalid page range` 崩溃 |
| **P0** | **B-3** | 分片结果仅拒绝“少页”不拒绝“多页”，且合并用 `max()` 掩盖页数异常 | `backend/rust_api/src/job_runner/ocr_flow/paddle_markdown.rs:22-39, 62-87, 146-151` | 某分片多返回 1 页会导致与下一分片页索引静默重叠错位 |
| **P0** | **B-4** | `HTTP 400 + code=10010 (QueueFull)` 被 `http_status` 与 `provider_message` 双重短路判为不可重试；且无跨作业分片缓存与图片持久化 | `backend/rust_api/src/job_runner/ocr_flow/paddle_retry.rs:84-124`、`backend/rust_api/src/job_runner/ocr_flow/paddle.rs:149-217` | 1169 页长任务遇队列满立即失败、遇每日额度耗尽（`12001`）丢失全部已完成分片，或次日重试时远程图片签名 URL 过期 |
| **P1** | **B-5** | 三个创建入口准入判断不一致；`page_ranges` 与独立 `Ocr` 被排除在分片外 | `bundle.rs:53-60`、`prepare.rs:109-112, 126-133`、`paddle/client.rs:36-64`、`paddle.rs:76-107` | 即使勾选 `1-500` 页也会在 1169 页原书上被拒；子集页数 ≠ 原书页数时强制禁用分片 |
| **P1** | **B-6** | `lopdf::Document::load` 在 Tokio 异步线程串行重复加载拆片 117+ 次 | `paddle.rs:94-170`、`page_subset.rs:31-105` | 大教材切分耗时高、峰值内存高，并阻塞 Axum 健康检查与轮询 |
| **P1** | **B-7** | 分片轮询结束后每片均调用 `materialize_paddle_markdown_artifacts` | `paddle.rs:455-460, 204-213` | 重复覆盖 `md/full.md` 与 `md/images/page-1..N`，图片被双倍下载/写盘 |
| **P1** | **B-8** | 分片进度用单片 `extracted_pages/chunk_pages` 覆盖整本进度 | `paddle.rs:425-436`、`status.rs:18-29` | 进度条在 1169 页任务中反复 0%→100% 归零跳变数十至上百次 |
| **P1** | **B-9** | 固定 `start_page * 1000` 偏移存在块 ID / 分组 ID 碰撞风险 | `paddle_markdown.rs:20, 98-115`、`continuation.py:34-42` | 单页超 1000 块或稀疏 ID 导致跨页续接误合并无关段落 |
| **P1** | **B-10** | 进程默认超时上限偏紧（Book/Translate 封顶 4h、Render 固定 30m）且前端未感知页数分片能力 | `timeout_support.rs:20-41`、`execution.rs:85-99`、`capabilities.rs:190-199`、`upload-limits.ts:6-20`、`upload-constants.ts:3`、`upload/controller.ts:289-432` | 1169 页翻译/渲染易误超时；上传入口三轮前端校验仍硬拦截 >999 页 |

---

## 2. 方案 I 核心共识决策总览（I-D1 ~ I-D10）

经 Antigravity 与 Codex 联合审阅，确立以下 10 条核心设计决策作为实施唯一依据：

| 编号 | 决策主题 | 最终拍板方案 |
|---|---|---|
| **I-D1** | 自动分片覆盖范围 | 官方 Paddle 本地上传的 `Book`、`Translate`、独立 `Ocr` 以及**指定 `page_ranges`** 统一支持有界自动分片并豁免整本 999 页/100MB 限制 |
| **I-D2** | 共享页码解析与两阶段送件校验 | 抽离纯数值 `PageSelection` 共享模块；全局上传限制独立保留；非分片本地选页按「创建期有效页数 + 送件期实际子集大小」两阶段校验；明确拒绝不支持的 Paddle 远程 URL + `page_ranges` 组合 |
| **I-D3** | PDF 切片引擎与分层边界 | 采用 **PyMuPDF 单进程批量切片**（经既有 `worker_command` 契约接入），单次打开源 PDF、逐片流式写盘并输出 `chunks.manifest.json`，Rust 保持网络、重试、取消、缓存与合并控制权 |
| **I-D4** | 分片粒度与并发策略 | 默认 `RUST_API_PADDLE_CHUNK_PAGES=20`、`RUST_API_PADDLE_CHUNK_MAX_BYTES=50MiB`（递归二分，服从服务端/模型上限与 `no_cache` 附加字节）；并发首版默认 `1`，B5 压测后提升至 `2`（同账号共享限流器）；**禁止投机式重复提交** |
| **I-D5** | 跨作业分片缓存与分类重试 | 在 `DATA_ROOT/cache/paddle_ocr_chunks/v1/<scope>/` 建立私有内容寻址缓存 + 作业级恢复记录，区分 `ocr_ready` 与 `assets_ready` 立即持久化临时图片 URL；修复 `400+10010` 重试短路，`12001` 立即止损并保留已完成分片供新 job 跨日续跑 |
| **I-D6** | 严格合并、确定性 ID 重映射与单次发布 | 分片强制校验 `returned == expected_pages`；以按原始分片顺序确定的 `(chunk_index, original_id) -> new_id` 双命名空间映射替代固定 `start_page * 1000`；分片阶段不发布 Markdown，所有分片完成后顺序流式合并并**一次性发布** `result.json` 与 `md/`（图片并发默认 4 / 上限 8） |
| **I-D7** | 下游兼容性与阶段化超时预算 | 保持 Python `:03d` 最小宽度格式（天然支持 4 位页码 `1000+` 且不破坏旧缓存）；进程默认超时按「实际处理页数 × 阶段」独立扩展（Book/Translate 默认上限提高至 24h，独立 Render 按页扩展最高 8h），保留显式超时与单次 LLM 请求超时隔离 |
| **I-D8** | Capabilities 向后兼容与前端 UX | 保留 `max_bytes` / `max_pages` / `supports_auto_chunking` 原义，新增可选 `auto_chunking` 细化对象；新前端仅在 `auto_chunking.bypasses_max_pages === true` 时放行 >999 页；分离「入库全局上传限制」与「OCR 引擎翻译限制」；补充超长文档与断点恢复提示 |
| **I-D9** | 根治 BookDetail 选页二次裁剪 | 新前端选页仅提交 `ocr.page_ranges`（不叠加 1-based `translation.start_page/end_page`）；后端保持严格 API 语义（不静默扩大 MCP/API 合法双范围请求），在创建阶段按 `effective_selected_page_count` 校验显式翻译范围并在 OCR 扣费前返回清晰 400 诊断；`artifact_job_id` 复用任务完整保留翻译范围 |
| **I-D10** | 门禁与单一发布开关闭环 | 以单一后端功能开关统一控制「创建期页数豁免 / runner 超长分片 / capabilities `bypasses_max_pages` 声明」：B4 测试环境开启完成 1169 页合成全链路与协议兼容验收，B5 通过 Windows 桌面与 Linux Docker 真机冒烟、跨重启恢复及资源基准后正式默认开放 |

---

## 3. 详细模块级技术设计

### 3.1 共享页码解析与统一准入/送件校验矩阵（I-D1, I-D2）

#### 3.1.1 共享纯逻辑层（严守 `check_architecture.py`）
为避免 `services` 反向依赖 `job_runner`，将 `backend/rust_api/src/job_runner/ocr_flow/page_subset.rs:107-152` 的纯范围解析下沉至共享模块 `backend/rust_api/src/models/page_selection.rs`（仅数值计算，无 PDF I/O、无 DB、无异步运行时）：

- **`PageSelection`**：
  ```rust
  #[derive(Debug, Clone, PartialEq, Eq)]
  pub struct PageSelection {
      pub total_pages: u32,
      pub selected_pages: Vec<u32>, // 1-based、升序去重
  }
  impl PageSelection {
      pub fn parse(spec: &str, total_pages: u32) -> Result<Self, String>;
      pub fn effective_page_count(&self) -> u32 { self.selected_pages.len() as u32 }
      pub fn is_subset(&self) -> bool { self.selected_pages.len() < self.total_pages as usize }
  }
  ```
  兼容空字符串与 `"all"`（大小写无关）表示全本；拒绝 `0`、越界、逆序（`start > end`）及空结果；对重叠区间（如 `"1,3-5,4-7,1000-1169"`）自动去重升序。
- **`PaddleSubmissionPolicy`**：收口于 `backend/rust_api/src/ocr_provider/paddle/client.rs`（替换易传错的 `ocr_then_translation: bool`）：
  ```rust
  #[derive(Debug, Clone, Copy, PartialEq, Eq)]
  pub enum PaddleSubmissionPolicy {
      BoundedLocalChunks,
      SingleUpload,
  }
  ```
  判定规则：
  - 仅在同时满足以下条件时返回 `BoundedLocalChunks`：
    1. 本地文件来源（`source_url.trim().is_empty()`）；
    2. 官方默认 Paddle 端点（`is_default_or_empty_paddle_api_url(paddle_api_url)`）；
    3. 非 `transport=official_cli`；
    4. `workflow` 属于 `Book | Translate | Ocr`（不再排除 `Ocr`，也不再要求 `page_ranges.is_empty()`）；
    5. 服务端显式策略 `paddle_chunk_policy` 未指定为 `single_upload`（服务端仍保留 `bounded_local_chunks` / `single_upload` 覆盖权，且客户端禁止伪造，延续 `provider_config.rs:86` 的 server-owned 锁定）。
- **`ProviderLimitBound` / `validate_upload_limit` 修复（根治 B-1）**：
  显式使用 `Option<u64>` / `Option<u32>`（或 `max_pages > 0 && effective_pages > max_pages`），彻底杜绝 `max_pages == 0` 拒绝所有 PDF 的缺陷，并明确环境变量 `RUST_API_PADDLE_MAX_PAGES=0` 的语义为“不限页数”（仍受 `max_input_images` 物理上限约束）。

#### 3.1.2 统一校验与送件矩阵

| 场景 | 自动分片 | 创建期页数校验 | 创建期大小校验 | 送件期（子集生成后）校验 |
|---|---|---|---|---|
| 官方 Paddle，本地整本 `Book`/`Translate`/`Ocr` | **是** | 豁免整本上限（按单片 ≤ `effective_chunk_pages`） | 豁免整本上限（按单片 ≤ `effective_chunk_max_bytes`） | 单片超限二分，单页超限明确报错 |
| 官方 Paddle，本地指定 `page_ranges` | **是** | 解析并校验范围合法性；豁免整本 999 页 | 豁免整本 100MB | 对实际子集执行批量切片与单片校验 |
| Paddle 自定义 `paddle_api_url` / `official_cli` / `single_upload` | 否 | 校验 `effective_page_count <= paddle_max_pages` | 整本按 `upload.bytes`；子集暂缓至送件期 | 校验实际子集 PDF 页数与字节数 ≤ 供应商上限 |
| MinerU 本地整本 / 指定 `page_ranges` | 否 | 校验 `effective_page_count <= mineru_max_pages` | 整本按 `upload.bytes < mineru_max_bytes`；子集暂缓至送件期 | 校验实际子集 PDF 页数与字节数 < `mineru_max_bytes` |
| Paddle 远程 URL（`source_url`） | 否 | 若 `page_ranges` 非空（且非 `all`），**创建期明确 400 拒绝**并提示“Paddle 远程链接暂不支持指定页码范围，请上传本地 PDF” | 由上游决定 | 保持原远程直传 |
| MinerU 远程 URL | 否 | 沿用 MinerU 远程 `page_ranges` 契约 | 沿用现有逻辑 | 沿用现有逻辑 |
| Local / Command OCR | 不适用 | 保留本地引擎规则 | 保留本地引擎规则 | 保留本地引擎规则 |
| **全局上传限制**（`RUST_API_UPLOAD_MAX_PAGES` / `MAX_BYTES`） | **始终独立保留** | `upload.rs` 校验原始上传页数 | `upload.rs` 校验原始上传字节数 | — |

#### 3.1.3 统一全部入口与移除阻塞分支
- 统一 `prepare.rs:109-112`（`Ocr`）、`prepare.rs:126-133`（`Book|Translate`）与 `bundle.rs:53-60`（此前漏掉 `Translate`），全部经同一个 `validate_provider_submission_limits(...)` 决策入口。
- `translation_flow_child.rs:67-81` 与 `paddle.rs:76-107` 复用同一 `resolve_paddle_submission_policy(...)`。
- 移除 `paddle.rs:99-103` 的 `if pages != uploaded.page_count as usize { return Ok(false); }` 阻塞逻辑——物理切页后的子集 PDF 若页数 > `effective_chunk_pages` 或体积 > `effective_chunk_max_bytes`，同样进入分片流程。

---

### 3.2 根治 BookDetail 选页二次裁剪（I-D9，P0）

#### 根因回顾
- `frontend/src/pages/home/features/library/detail/use-book-detail-translate.ts:66-72` 在勾选「指定页码范围」后同时发送 `ocr.page_ranges = "${s}-${e}"` 与 `translation = { start_page: s, end_page: e }`。
- `transport.rs:25-54` 先把本地 PDF 物理裁剪成 `e - s + 1` 页的子集文件（0-based `0 .. (e-s)`），再把 1-based 的 `translation.start_page / end_page` 原样写进 `translate.spec.json`（`stage_specs.rs:132, 246, 328`），Python `page_range.py:4-9` 按 0-based 闭区间解析，导致 `1-500` 丢弃第 1 页、`501-1000` 与 `1000-1169` 直接抛出 `Invalid page range` 失败。

#### 双端彻底修复（严守既有 MCP/API 双范围语义）
> **语义约束**：MCP 已独立公开 `ocr.page_ranges` 与 `translation.start_page/end_page`（`mcp/retainpdf_mcp/tools/library.py:127-144`、`jobs.py:164-181`、`client.py:746-749`、`test_retainpdf_mcp.py:721-746`）。例如调用方先 OCR 原书第 `501-1000` 页、再指定仅翻译该子集的 0-based 第 `10-19` 页，属于合法用法，后端**绝不可**无条件把显式翻译范围清零扩大为全子集 500 页（否则将产生意外翻译费用）。

1. **前端修复（`use-book-detail-translate.ts`）**：
   - 详情页对馆藏文档发起翻译且勾选「指定页码范围」时，**仅提交** `payload.ocr = { page_ranges: `${s}-${e}` }`，不再附带 1-based `payload.translation.start_page / end_page`（使用默认 `0 / -1` 翻译全部已切页子集）。
2. **后端严格校验与防误扣费（`prepare.rs` / `job_validation.rs`）**：
   - **不静默扩大翻译范围**；且绝不将 `"all"`、全本范围（`1-N`）或任意非空字符串等同于物理切页（统一依据 `PageSelection::is_subset()` 判定）。
   - 当请求同时携带本地 `ocr.page_ranges`（解析出 `effective_selected_page_count`）与显式非默认 `translation.start_page / end_page` 时，保留现有「子集 0-based 坐标」语义，但在**创建阶段（消耗任何 OCR 额度之前）**校验 `start_page` / `end_page` 对 `effective_selected_page_count` 的合法性；若越界（例如旧版前端发来 `ocr.page_ranges="501-1000"` 且 `start_page=501`），立刻返回清晰 400 诊断提示，避免先耗尽 500 页 OCR 额度后在翻译阶段崩溃。
   - **完整保留 `artifact_job_id` 复用场景**：基于已有 `document.v1.json` 重翻译时，原有 `translation.start_page / end_page` 语义完全不受影响。
   - 与 `services/derived_artifacts/side_by_side.rs:171-173` 保持语义一致：双语对照渲染不再对已切页子集二次套用原始页码。
   - 补充覆盖「合法双范围（如 OCR `501-1000` + 翻译子集 `10-19`）」、「越界双范围创建期 400 拦截」、「`ocr.page_ranges="all"` 非子集」及「`artifact_job_id` 复用」的回归测试。

---

### 3.3 PyMuPDF 单进程批量切片、分片粒度与并发架构（I-D3, I-D4）

#### 3.3.1 PyMuPDF 单进程批量切片器（取代 117 次同步 `lopdf::load`）
- **新增轻量 Python 切片入口**：`backend/scripts/entrypoints/run_split_paddle_chunks.py`（核心纯实现下沉至 `backend/scripts/services/ocr_provider/paddle_chunk_splitter.py`，复用 `paddle_chunked.py` 的确定性 `fitz` 序列化规则，遵循 `check_pipeline_architecture.py` 分层要求）。
- **经既有 `worker_command` 契约接入**（遵循 `check_architecture.py:722-747, 891-920` 对命令构造与子进程超时的门禁，禁止在 `paddle.rs` 散落 `Command::new`）：
  - 输入：`--spec <job_root>/specs/split_paddle_chunks.spec.json`（含 `source_pdf`、`output_dir`、`pages_per_chunk`、`max_chunk_bytes`、`reserve_tail_bytes`）。
  - 执行流程：
    1. **单次** `fitz.open(source_pdf)` 打开已准备好的实际源 PDF（若含 `page_ranges`，此时已是 `transport.rs` 产出的子集 PDF）。
    2. 按连续区间 `[start, end)`（0-based 半开）提取子文档：`insert_pdf` → `set_metadata({})` → `tobytes(garbage=4, deflate=True, no_new_id=True)`。
    3. 内存中每次只持有**当前单片 bytes**；若 `len(bytes) + reserve_tail_bytes > max_chunk_bytes`：
       - 若 `end - start == 1`，立刻返回结构化错误（指明该物理页超出单分片字节上限）；
       - 否则递归二分 `[start, mid)` 与 `[mid, end)`。
    4. 通过临时文件 + 原子 rename 落盘至 `tmp/chunk-<idx:04d>.pdf`，同时计算 `chunk_pdf_sha256` 与字节数后立即释放该片内存。
    5. 全部切完后原子写出 `chunks.manifest.json`：
       ```json
       {
         "splitter_contract_version": 1,
         "source_total_pages": 1169,
         "pages_per_chunk": 20,
         "max_chunk_bytes": 52428800,
         "chunks": [
           {
             "chunk_index": 0,
             "start_page": 0,
             "end_page": 20,
             "page_count": 20,
             "rel_path": "tmp/chunk-0000.pdf",
             "bytes": 1842100,
             "pdf_sha256": "..."
           }
         ]
       }
       ```
  - **Rust 侧治理**：
    - `kill_on_drop(true)` + Windows `CREATE_NO_WINDOW`，绑定任务取消信号（取消时立即终止切片子进程并清理临时目录）与有界超时（按页数给足余量，如 `max(120s, total_pages * 1s).min(900s)`）。
    - 读取 `chunks.manifest.json` 后强制验证：区间从 `0` 开始连续覆盖至 `source_total_pages`、无空洞无重叠、每个 `rel_path` 无路径穿越且文件实际字节数 ≤ `effective_chunk_max_bytes`。
    - 纯单元测试中不依赖 Python 时，保留独立单测或通过 mock/fixture 验证 Rust 协调器逻辑。

#### 3.3.2 分片粒度与有效上限计算
新增环境变量配置（挂入 `config/provider.rs` 的 `PaddleRuntimeConfig`）：

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `RUST_API_PADDLE_CHUNK_PAGES` | `20` | 单片目标页数（1169 页约 59 片，较原 10 页减少 50% 请求次数与跨片边界截断） |
| `RUST_API_PADDLE_CHUNK_MAX_BYTES` | `52428800`（50 MiB） | 单片最大字节数（保守低于官方 100MB 限制并降低上传失败率） |
| `RUST_API_PADDLE_CHUNK_WORKERS` | `1`（首版），B5 压测后可升至 `2` | 单作业分片并发度（硬上限建议 `4`） |
| `RUST_API_PADDLE_GLOBAL_MAX_INFLIGHT` | `2` | 进程内/同账号全局共享并发限流信号量，防止多个作业各自开多路并发打满 AIStudio 队列 |
| `RUST_API_PADDLE_CHUNK_CACHE_TTL_DAYS` | `7` | 私有分片缓存 TTL（0 表示禁用过期清理） |
| `RUST_API_PADDLE_CHUNK_CACHE_MAX_BYTES` | `5368709120`（5 GiB） | 私有分片缓存总容量上限（LRU 回收） |

实际有效约束必须取交集（服从管理员自定义低上限）：
- `effective_chunk_pages = configured_chunk_pages.min(limits.paddle_max_pages_if_nonzero).min(u32::from(runtime.max_input_images).max(1))`
- `effective_chunk_max_bytes = configured_chunk_max_bytes.min(limits.paddle_max_bytes_if_nonzero)`
- `reserve_tail_bytes = if no_cache { 128 } else { 0 }`（为 `prepare_paddle_submit_path` 追加的惰性 PDF 尾注释预留空间，防止恰好卡在 50MiB 边界的切片加注释后超限）。

#### 3.3.3 单一协调器 + 事件驱动并发模型 & 全局单调进度
- 即使首版 `workers = 1`，代码结构直接按**单一协调器（Single Coordinator）**设计，为 B5 提升至 `workers = 2` 铺平道路：
  - 只有协调器独占 `&mut JobRuntimeState`，负责 DB 持久化、`logs/events.jsonl` 写入、全局进度更新与取消广播（`CancellationToken`）。
  - Worker 任务只做无状态网络 I/O（submit / poll / download JSONL / 下载分片图片资源 / 写入缓存临时目录），通过 `mpsc::Sender<ChunkEvent>` 上报事件：
    ```rust
    enum ChunkEvent {
        CacheHit { chunk_index: usize, page_count: u32 },
        Submitted { chunk_index: usize, task_id: String, trace_id: Option<String> },
        Progress { chunk_index: usize, extracted_pages: u32 },
        RetryScheduled { chunk_index: usize, scope: &'static str, attempt: usize, max_retries: usize, delay_secs: f64, reason: String },
        Completed { chunk_index: usize, page_count: u32, result_path: PathBuf, meta: Value },
        Failed { chunk_index: usize, error: anyhow::Error, fatal_stop_all: bool },
    }
    ```
  - **禁止默认投机重复提交（Hedging）**：不继承 Python `paddle_chunked.py` 的 15 秒延迟重复提交机制，避免按页计费/每日额度被双重扣费。
- **全局进度公式（根治 B-8）**：
  - 协调器维护每个分片的 `ChunkProgressState`（`Pending` / `Cached(n)` / `Active(extracted, total)` / `Completed(n)`）。
  - 全局已完成页数：
    $$P = P_{\text{cached}} + P_{\text{completed}} + \sum_{i \in \text{active}} \min(p_i, n_i)$$
  - 分母恒为实际选中总页数 $N$（如 `1169`）。重试某片时将其 `p_i` 归零但不影响已完成页；完成时从 `active` 移入 `completed`，杜绝重复计数或进度条归零跳变。
  - `stage_detail` 统一格式：`Paddle 分片解析中（第 18/59 片，已完成 340/1169 页）`；缓存命中恢复时追加提示：`已复用 780 页缓存结果，剩余 389 页待处理`。

---

### 3.4 重试分类修复与跨作业断点恢复缓存（I-D5，P0）

#### 3.4.1 修复 `paddle_retry.rs` 双重短路 Bug（根治 B-4）
调整 `should_retry_paddle_error` 的判定优先级——**先按结构化业务错误类别，再看 HTTP 状态码，最后回退文本启发式**：

| 优先级 | 错误类型 / 错误码 | 重试策略 | 对整本分片任务的影响 |
|---|---|---|---|
| 1 | `OcrErrorCategory::QuotaExceeded`（`12001`，含 HTTP 403） | **不重试** | `fatal_stop_all = true`：立即停止派发新分片，保留所有已完成分片缓存，给出清晰额度耗尽与可续跑提示 |
| 2 | `OcrErrorCategory::Unauthorized` / `PermissionDenied` / `InvalidRequest` / `TaskNotFound` / `InvalidProviderResponse` / `ResultUnpackFailed` | **不重试** | `fatal_stop_all = true`（除 413 触发降容/明确失败外） |
| 3 | `OcrErrorCategory::QueueFull`（涵盖 `code=10010` 含 HTTP 400 **以及**已由 `errors.rs:65-83` 映射为 `QueueFull` 的 HTTP `429`） | **有界退避重试**：若携带有效 `Retry-After` 头则在 `QueueFull` 分支内部直接遵守，否则采用指数退避+抖动（如 5s/10s/20s，最多重试 4–5 次） | 触发协调器临时降速（将并发收紧为 1 一段时间） |
| 4 | 未归入 `QueueFull` 的其他 HTTP `429`（兜底） | **有界退避重试**，遵守有效 `Retry-After` 头 | 同上，触发临时降速 |
| 5 | HTTP `413` | 若当前分片页数 > 1，可记录提示；原则上切片已 ≤50MiB，单页超限直接明确失败 | 不无限重试 |
| 6 | HTTP `5xx` / 网络连接超时 / 断连 / `RemoteReadTimeout` / `ServiceUnavailable` | **有界指数退避 + 随机抖动**（单步最多 3 次） | 仅重试当前失败步骤：已有 `task_id` 的轮询断线优先续轮询原任务；JSONL 下载失败优先重下原 `jsonUrl`，避免重复 submit 扣费 |
| 7 | `PollTimeout` | 不盲目重提（避免原任务已在服务端计费） | 终止并保留之前已完成分片缓存 |

同时修正 `paddle_retry.rs:116-124`：绝不在 `OcrErrorCategory::QueueFull` 之前用 `provider_message` 中的 `"400"` 误判为永久失败。

#### 3.4.2 私有内容寻址分片缓存与跨日断点恢复
`RetryStageKind::Ocr` 会创建新的 `job_id`（`stage_retry_request.rs:15-39`），且只有 `Render` 支持原地重试（`stage_retry.rs:189-210`）。因此仅保存在 `job_root/paddle_chunks` 无法支持次日/失败后重试恢复。

**目录布局（严守 `10-Rust 侧 Artifact Boundary.md` 四层边界）**：
```text
DATA_ROOT/
  cache/
    paddle_ocr_chunks/
      v1/
        <scope_hash>/                 # 访问边界隔离（桌面默认 "local"；多租户/鉴权场景按租户/用户隔离）
          <digest[0..2]>/
            <digest>/
              manifest.json           # 元信息：digest, page_count, state(ocr_ready|assets_ready), created_at, last_accessed_at, image_manifest
              result.json             # 单片原始 Paddle JSON（已验证页数，且不含 token / 不依赖签名 URL 持久化）
              assets/                 # 该片 Markdown 图片的本地持久化副本（按相对路径/哈希存储）
              complete                # 仅在 result.json + assets + manifest 全部原子落盘校验通过后最后写入
  jobs/
    <job_id>/
      ...既有 workspace...
      paddle_chunks/                  # 作业级私有运行记录（任务成功后清理 tmp/，保留轻量 plan/progress 供诊断）
        plan.json                     # 记录本作业的 pages_per_chunk、splitter_contract_version 与分片摘要列表
        attempts.json                 # 各片尝试记录与最近 task_id（不含敏感信息）
        progress.json                 # 最近完成的页数统计
        tmp/                          # 切片 PDF 临时目录（完成后立即清理）
```

**7 元缓存键定义**（与 Python `paddle_chunked.py:118-140` 语义对齐）：
```text
digest = SHA256(canonical_json({
  "schema_version": 1,
  "splitter_contract_version": 1,
  "scope": cache_scope,
  "chunk_pdf_sha256": chunk.pdf_sha256,
  "model": normalize_model_name(model),
  "base_url": normalized_base_url_with_path,
  "optional_payload": recursive_key_sorted(effective_optional_payload),
}))
```
- `scope` 必须来自可信的服务端身份边界（桌面端默认 `"local"`，多租户/鉴权服务按租户/用户隔离）；`base_url` 保留完整有效路径；`optional_payload` 为最终有效请求体。模型服务端大版本升级通过缓存 `schema_version` 或显式 `model_revision` 失效机制管理。绝不包含、写入或日志打印 API Token 明文；不混入 `job_id` 或分片序号以免破坏跨作业复用。

**跨作业定位 OCR 子作业与实际分片边界恢复**：
- `Book` / `Translate` 父任务在运行时会创建独立的 OCR 子作业 `{parent_job_id}-ocr` 并将 `ocr_job_id` 登记在父任务 `artifacts.ocr_job_id`（`translation_flow_child.rs:65, 84, 101, 116`）。因此从父任务发起普通 OCR 重试时，必须区分归属：
  1. 独立 `WorkflowKind::Ocr` 任务读取自身目录的 `paddle_chunks/plan.json`；
  2. `Book` / `Translate` 父任务通过 `source_job.artifacts.ocr_job_id` 定位原 OCR 子作业目录的 `paddle_chunks/plan.json`。
- `plan.json` 必须记录**最终实际切分区间**（包含超 50MiB 递归二分后的真实 `[start_page, end_page)` 边界）、源文件身份（`source_pdf_sha256`）、原始选页映射（`selected_pages`）、各片摘要与真实的 `splitter_contract_version`。
- 普通重试（未开启 `no_cache` / `force_full_reprocess`）复用旧计划时：
  - 校验源文件身份、选页映射与真实切片契约版本一致，直接复用合法的实际区间边界（避免默认值从 10 升至 20 导致进行中的大书缓存全部失配）；
  - 若当前管理员配置的页数或字节上限比旧计划更严格，仅对不符合新约束的区间重新切分；
  - **严禁**通过伪造写入旧 `splitter_contract_version` 数字来假装复用旧版切片算法。

**图片签名 URL 过期防护（可验证的 `ocr_ready` vs `assets_ready` 双阶段）**：
- Paddle JSONL 中的 `markdown.images` 可能是有时效的签名 URL。为确保进程在两阶段之间崩溃也能明确区分完整 OCR JSON 与半写入文件：
  1. **`ocr_ready` 阶段**：单片 OCR 通过严格等页校验后，先原子写入 `result.json`（临时文件 + `rename`），再**立即原子写入 `manifest.json`**（包含 `state: "ocr_ready"`、`result_sha256`、`page_count`、`schema_version`），形成独立可验证的完成证据；
  2. **`assets_ready` 阶段**：**无论正常缓存模式还是 `no_cache` 模式，单片完成后立即执行该片图片本地持久化**（URL 图片经有界并发下载、base64/data-URL 解码）至目标 `assets/` 目录；图片资产映射键统一使用 **`(local_page_index, raw_image_key)`**（防止同分片不同页的同名图片如 `imgs/0.png` 互相覆盖）；无图片分片直接进入 `assets_ready`。全部资产校验落盘后原子更新 `manifest.json`（补全 `image_manifest` 与各图 SHA-256、`state: "assets_ready"`），最后写入 `complete` 标记。
- **恢复与降级确定性语义**：
  - `complete` 存在且 `result.json`（匹配 `result_sha256` 与页数）及 `assets/` 全部通过校验 → 完整缓存命中，零远程请求；
  - `state == "ocr_ready"` 或 `assets/` 缺失/损坏（且原始图片 URL 已过期无法单独补下）→ **必须给出明确可观测结果**（保留已付费的 `result.json` 用于 `document.v1` 归一化与翻译主链不重扣 OCR 额度，同时将 Markdown 产物标记为 `markdown_assets_partial` 并写入结构化告警事件，**禁止**带着失效图片引用静默报告完整成功）；
  - `result.json` 缺失或摘要/页数校验失败 → 视为该片缓存损坏未命中，仅重算该单片。

**缓存与暂存统一路径矩阵（含 `no_cache` 闭环）**：

| 模式 | OCR 结果与图片暂存位置 | 图片获取时机 | 最终合并消费抽象 |
|---|---|---|---|
| 首次正常 / 普通重试（未命中） | `DATA_ROOT/cache/paddle_ocr_chunks/v1/<scope>/...` | **每片完成后立即** | 统一 `ChunkResultRef` |
| 缓存命中 | 已校验的私有缓存目录 | 无需重新获取 | 统一 `ChunkResultRef` |
| `ocr.no_cache=true` / `force_full_reprocess=true` | 当前作业私有临时目录 `jobs/<job_id>/paddle_chunks/tmp/results/`（不读不写共享缓存） | **每片完成后立即**（防首片 URL 等到末片结束才下而过期） | 统一 `ChunkResultRef` |

> 说明：仅「重试翻译」（`translation.bypass_cache=true`）与「原地重渲染」不进入 OCR 阶段；`stage_retry.rs:63-67` 的 `current_settings` 模式会强制彻底重跑 OCR，前端重试交互须明确区分「继续/重试 OCR（复用已完成分片）」与「使用当前设置彻底重跑（忽略缓存）」，避免用户误点导致前功尽弃。

**并发去重与清理治理**：
- **进程内生产者去重（In-flight Singleflight）**：对相同 `digest` 使用 `tokio::sync::Mutex` / `OnceCell` 映射，若两个并发作业同时请求同一分片，仅允许一个生产者发起远程 Paddle 请求，另一个等待结果共享，防止双倍扣费与缓存目录写冲突。
- **活跃租约保护（Active Lease）**：作业扫描并锁定计划中的 `digest` 集合，后台/启动期缓存 LRU + TTL 清理器跳过所有活跃租约与 `.tmp-*` 文件，避免边跑边删。

---

### 3.5 严格合并、确定性 ID 重映射、单次 Markdown 发布与内存治理（I-D6）

> **架构红线提示**：`backend/rust_api/scripts/check_architecture.py:109-118` 与 `check_architecture.py:687-688` 规定 `OCR_FLOW_ALLOWED_RAW_TOKEN_FILES` 仅允许 `src/job_runner/ocr_flow/paddle_markdown.rs` 引用 `"layoutParsingResults"`、`"prunedResult"`、`"block_label"`。因此所有分片等页校验、ID 重映射、流式合并与资产拼装逻辑均必须收口在 `paddle_markdown.rs`；新增的 `paddle_cache.rs` 校验缓存文件页数时亦通过 `paddle_markdown.rs` 导出的 helper 执行，绝不违反架构门禁。

1. **严格等页校验与独立总页数硬不变量（根治 B-3）**：
   - `validate_paddle_payload_page_count` 改为严格校验 `returned != expected_pages`（既拒绝少页，也拒绝多页），返回结构化 `PaddleProviderError::invalid_response`。
   - `merge_paddle_chunk_payloads` 必须接收由源文件独立提供的 **`effective_selected_page_count`** 与 **`planned_chunk_count`**（禁止如现状 `paddle_markdown.rs:48-54` 仅由已收到的输入分片自身累加，否则末片丢失时无法检出）。
   - 强制执行四条硬性不变量，并删除 `expected_total_pages.max(layout.len())` 掩盖逻辑：
     ```text
     received_chunk_count == planned_chunk_count  (且 planned_chunk_count > 0)
     first.start_page == 0
     last.end_page == effective_selected_page_count
     merged_layout_count == effective_selected_page_count
     ```
     同时相邻分片严格满足 `prev.end_page == next.start_page` 且每片 `chunk_pages.len() == (end_page - start_page)`。
2. **确定性全局 ID 重映射（根治 B-9）**：
   - 移除 `const PADDLE_BLOCK_ID_STRIDE_PER_PAGE: i64 = 1000` 固定偏移。
   - 按 `chunk_index` 升序遍历每个分片，维护两个独立单调计数器（`next_block_id = 1`、`next_group_id = 1`）与每片局部映射表：
     - `(chunk_index, orig_block_id) -> new_block_id`
     - `(chunk_index, orig_group_id) -> new_group_id`
   - 规则：
     - 同一分片内相同 `global_group_id` 必映射到同一 `new_group_id`（保留片内跨页分组关系）；
     - 不同分片之间永不碰撞（即便单页 >1000 块或原始 ID 极度稀疏）；
     - 保留 `null` 与负值哨兵（如 `-1`）语义不被错误重编号；对纯数字字符串按原类型保持或显式规范，避免静默丢弃。
   - **明确质量边界**：跨分片物理边界的 Paddle 原生跨页分组无法凭空恢复，交由既有 `document_schema` normalized continuation 机制处理接缝。
3. **解耦轮询与最终发布 + 有界流式合并（根治 B-7）**：
   - `run_paddle_poll_loop` 新增参数 `publish_mode: PaddlePublishMode`（`FinalSingleShot` vs `ChunkPrivateOnly`）。
   - 分片模式传 `ChunkPrivateOnly`：仅下载 JSONL、严格等页校验、落盘私有分片结果与图片资产，**绝不**写 `job_root/ocr/result.json` 与 `job_root/md/`。
   - 所有分片完成后，协调器仅持有分片 `ChunkResultRef` 清单（统一指向已验证缓存目录或 `no_cache` 作业私有暂存目录，不常驻 59 份大 `serde_json::Value`）：
     1. 按原始页码顺序逐片打开 `ChunkResultRef.result_path`；
     2. 逐片做页索引重排、`global_block_id/group_id` 重映射，并通过**流式 `BufWriter` + `serde_json` 写入器**增量写入临时合并文件 `ocr/result.json.tmp`（内存中同一时刻仅保留 1 个分片对象 + 轻量 `dataInfo.pages` 与 `_meta.chunks` 摘要），写完校验后原子 rename 为最终 `ocr/result.json`；
     3. 一次性将各片已持久化的本地 `assets/`（按 `(local_page_index, raw_image_key)` 映射到全局 `page-<global_page>`）硬链接/复制到 `job_root/md/images/page-<global_page>/...` 并生成单一最终 `job_root/md/full.md`。单片资产下载与单次上传路径的 Markdown 图片下载统一采用有界并发（默认并发 `4`、上限 `8`，复用单一 `reqwest::Client`，独立于 OCR 并发预算，含单图超时 30s、单图体积上限 50MiB、路径穿越与 SSRF 校验、取消即时停止）。

---

### 3.6 下游超长文档兼容性与阶段化超时预算（I-D7）

#### 3.6.1 4 位数页码与 Python / Reader 全链路核查结论
- **格式兼容性**：Python `block_reader.py:295`（`p{page_index + 1:03d}-b{order:04d}`）、`postprocess.py:344`、`page_translation.py:31`（`page-{page_idx + 1:03d}-deepseek.json`）的 `:03d` 是最小宽度格式，`page_index=999` 自然产出 `p1000-b0000` 与 `page-1000-deepseek.json`；**保持 `:03d` 不变**，避免破坏既有 ID 与缓存兼容性。
- **排序安全性**：生产主链路 `translation_loader.py:15-29`、`overlay_book.py:27-44`、`rpr_fit/renderer.py:670-733`、`db/documents.rs:1039-1102` 均按数值 `page_idx` 索引/排序；`devtools/inspect_translation_repair_candidates.py:49` 等个别开发脚本对文件名直接 `sorted()`，在 B4 中顺手改为按提取的整数页码排序（非 P0）。
- **Reader 窗口化**：前端 `PdfDocumentPane.tsx:386-397, 471` 已有窗口化渲染与 canvas 卸载；`reader_regions/artifacts.rs:32-73` 与 `reader_regions.rs:20-65` 目前全量构建所有页区域，首版保持响应契约不变，在 B5 中实测 1169 页响应体积与解析耗时，若超过阈值（如 >50MB 或解析 >2s）再追加可选 `?start_page=&end_page=` 增量参数。

#### 3.6.2 阶段化进程超时预算（`timeout_support.rs` & `execution.rs`）
现状问题：`timeout_support.rs:20-41` 将 `Book/Translate` 默认超时封顶在 `14_400s`（4h，1169 页均摊仅 12.3s/页），独立 `Render` 固定 `1800s`（1169 页仅 1.5s/页）；且 `execution.rs:85-99` 只读 `upload.page_count`，忽略了 `page_ranges` 实际页数及 artifact 派生任务页数。

改造方案：
1. **实际处理页数解析优先级**：
   `effective_selected_pages（含 source-pages.json / original_page_ranges）` → `artifact normalized/manifest 实际页数` → `upload.page_count`。
2. **分阶段默认超时计算**（鉴于 `execution.rs:95-115` 在每次启动 Python worker 时计算一次 deadline，且 `runtime.rs:10-18` 反序列化后默认 `1800` 与显式 `1800` 无法直接区分，本方案**延续现有 `timeout_support.rs:34` 的默认值识别契约**——仅对等于 `default_timeout_seconds() (1800)` 或命中旧版 UI 请求超时回退 `[60, 300]` 的配置执行按页扩展；其余显式超时原样保留，单次 LLM 请求 `translation.timeout_seconds` 独立隔离）：
   - **按实际 worker 阶段/命令类型判定**（绝不将所有 `WorkflowKind::Ocr` 混作纯 Normalize：`ocr_flow/mod.rs:115-120, 183-196` 中本地命令型 OCR 亦以 `WorkflowKind::Ocr` 执行外部 OCR 进程，须与 `NormalizeOcr` 区分）：
     - `NormalizeOcr` 子进程：`max(1800, (pages * 2).min(7200))`（30m ~ 2h，1169 页 ≈ 39m）
     - 本地命令型 OCR 子进程：沿用或按页适度扩展（不缩减）
     - `Book` / `Translate` 单 worker 组合流程（含 Book 内部连续执行的翻译 + 渲染，不假定 Render 自动获得额外新 deadline）：`max(1800, (pages * 45).min(86_400))`（30m ~ 24h，1169 页 ≈ 14.6h）
     - 独立 `Render` 子进程：`max(1800, (pages * 15).min(28_800))`（30m ~ 8h，1169 页 ≈ 4.9h）
3. **配套防卡死保护**：提高总超时上限的同时，依托 `stdout_parser` / `events.jsonl` 进展时间戳记录活跃度（若长时间无任何阶段/页码心跳输出，在日志与诊断中明确标示停滞状态；后续可按实测配置无进展看门狗，避免真死锁占满 24h 槽位）。

---

### 3.7 Capabilities 协议向后兼容与前端 UX（I-D8）

#### 3.7.1 `GET /api/v1/capabilities` 向后兼容扩展
**关键陷阱**：旧后端已经返回 `supports_auto_chunking: true`，因此不能让新前端仅凭 `supports_auto_chunking === true` 放行 >999 页（否则新前端连旧后端仍会 400），也不能把原 `max_pages`/`max_bytes` 改为 `0`（外部集成方仍需知道上游单次请求的物理限制）。

在 `backend/rust_api/src/services/capabilities.rs:190-199` 保留原有三字段语义，新增可选 `auto_chunking` 细化对象（由统一后端功能开关 `RUST_API_PADDLE_OVER_999_CHUNKING_ENABLED` 联动控制：B4 测试环境开启验收，B5 通过真机与 Docker 冒烟后生产默认置 `true`）：

```json
{
  "max_bytes": 104857600,
  "max_pages": 999,
  "supports_auto_chunking": true,
  "auto_chunking": {
    "version": 1,
    "local_upload_only": true,
    "official_endpoint_only": true,
    "workflows": ["book", "translate", "ocr"],
    "supports_page_ranges": true,
    "bypasses_max_bytes": true,
    "bypasses_max_pages": true,
    "chunk_pages": 20,
    "chunk_max_bytes": 52428800,
    "supports_resume": true
  }
}
```

**新旧客户端四象限兼容矩阵**：

| 前端版本 | 后端版本 | 行为 |
|---|---|---|
| 旧前端 | 新后端 | 继续读原 `max_pages=999` / `supports_auto_chunking=true`，不破坏任何契约 |
| 新前端 | 旧后端 | `auto_chunking` 缺失 → 不推断 `bypasses_max_pages`，继续保守提示 999 页上限 |
| 新前端 | 新后端 | 结合 `auto_chunking` + 当前 workflow / 是否官方端点 / 是否选页，精准放行本地自动分片 |
| 任意前端 | 能力接口不可达 | 仅执行全局上传限制，放行至服务端最终校验，不武断前端阻断 |

#### 3.7.2 前端 6 文件联动改造与 UX 提示
1. **分离「入库上传限制」与「OCR 引擎翻译限制」**：
   - `frontend/src/js/config/upload-constants.ts:3`：移除将 `FRONT_MAX_PAGE_COUNT = 999` 当作全局通用上传硬上限的用法（改为仅作老后端回退常量，不再拦截用户把 1169 页 PDF 先加入文献库，即便用户当前选的是 MinerU，也可先入库后再选 1–500 页翻译或切 Paddle）。
   - `frontend/src/js/api/capabilities.ts:13`：补充 `OcrAutoChunkingCapabilities` 类型定义。
   - `frontend/src/js/config/upload-limits.ts:6-20`：区分 `providerMaxPages`（单次上限）与 `effectiveMaxPages`（当前上下文是否自动分片豁免），新增 `chunkPages`、`bypassesMaxPages`、`pageLabel`（豁免时显示 `"超长文档自动分片"`）。
   - `frontend/src/js/features/upload/controller.ts:289-310, 354-355, 425-432`：统一上传前、上传后、提交前三处校验逻辑，仅在当前目标引擎与上下文不支持自动分片且超出实际待处理页数上限时拦截。
   - `frontend/src/pages/home/features/upload/use-ocr-upload-limits.ts:6-17`：纳入 `paddleApiUrl`（是否自定义端点）与 workflow 上下文。
   - `frontend/src/pages/home/features/library/detail/use-book-detail-translate.ts` + `BookTranslateLaunchForm`：修复二次裁剪（I-D9），并对超过单次上限（如 >999 页）或大型文档展示柔和的非阻断提示条。
2. **用户可理解的状态与恢复文案（严格以真实缓存状态为依据）**：
   - **发起前提示（整本 >999 页且支持分片）**：
     > 本文档共 1169 页，将自动按约 20 页/片分片识别（预计约 59 片）。整本翻译耗时较长并消耗对应页数的 OCR 与翻译额度；若仅需部分章节，可勾选「指定页码范围」。
   - **分片解析中**：
     > Paddle 分片解析中（第 18/59 片，已完成 340/1169 页）
   - **额度耗尽（`12001`）**：
     > 今日 PaddleOCR 额度已用尽。已保存 780/1169 页识别结果，额度恢复后点击「重试 OCR」可继续处理剩余分片。
   - **普通重试命中缓存**：
     > 已复用 780 页历史识别结果，正在继续处理剩余 389 页。

---

## 4. 分期实施路线图（Batch B0 → B5）

> **单一功能开关与发布闸门原则**：引入统一后端功能开关 `RUST_API_PADDLE_OVER_999_CHUNKING_ENABLED`，同时联动控制三处行为——① 创建校验是否豁免 `paddle_max_pages`、② runner 是否启用新版超长分片链路、③ `GET /api/v1/capabilities` 是否声明 `auto_chunking.bypasses_max_pages: true`。
> - B1–B3 默认关闭该开关（仅单元测试/集成测试显式开启）；
> - B4 在测试/预发环境开启，完成全链路 1169 页合成测试与新旧前后端协议验收；
> - B5 完成真实 Windows 桌面（嵌入式 Python 3.11）与 Linux Docker 冒烟、跨重启恢复、取消无残留及资源基准后，将开关默认值切换为 `true` 正式对外发布（并发默认 `workers` 是否从 `1` 升至 `2` 可独立拍板）。

| Batch | 主题 | 核心改动文件（规划） | 验收出口 |
|---|---|---|---|
| **B0** | **基线复现与测试夹具** | 新增 Rust/Python 失败复现单测与 1169 页轻量合成 PDF 生成器 | 可稳定复现：① 1169 页 400 拦截；② `max_pages=0` 全拒绝；③ BookDetail `501-1000` 二次裁剪崩溃；④ `400+10010` 重试短路；⑤ 多返回页与末片缺失合并漏洞 |
| **B1** | **共享页码解析、准入矩阵与二次裁剪根治** | `rust_api/src/models/page_selection.rs`（新）、`ocr_provider/paddle/client.rs`、`services/job_validation.rs`、`services/jobs/creation/{prepare,bundle}.rs`、`job_runner/translation_flow_child.rs`、`job_runner/ocr_flow/{page_subset,transport,paddle}.rs`、`frontend/.../use-book-detail-translate.ts` | 全部创建入口策略统一；`max_pages=0` 修复；BookDetail 前端止血 + 后端创建期越界 400 诊断（不静默扩大合法 MCP 双范围）；Paddle 远程 URL+`page_ranges` 明确拒绝；全局上传限制独立保留；统一功能开关落地且生产默认关闭 |
| **B2** | **PyMuPDF 批量切片、严格合并、单次 Markdown 发布与全局进度** | `scripts/services/ocr_provider/paddle_chunk_splitter.py`（新）、`scripts/entrypoints/run_split_paddle_chunks.py`（新）、`rust_api/src/worker_command/`、`rust_api/src/config/provider.rs`、`rust_api/src/job_runner/ocr_flow/{paddle,paddle_markdown,status}.rs` | 单次打开批量切片、单页超限明确失败、取消即停子进程；严格 `returned == expected_pages` 与 4 条独立总页数不变量；确定性双命名空间 ID 重映射；流式逐片合并 + 一次性 Markdown 发布（图片并发 4）；1169 页 mock OCR 端到端通过且进度单调递增 |
| **B3** | **跨作业内容寻址缓存、图片持久化、重试修复与额度保护** | `rust_api/src/job_runner/ocr_flow/paddle_cache.rs`（新）、`paddle_retry.rs`、`paddle.rs`、`services/jobs/facade/command/stage_retry_request.rs`、`db/retention.rs`（或专用缓存清理定时任务） | `400+10010` 与 `429 (QueueFull + Retry-After)` 退避重试、`12001` 立即止损；`artifacts.ocr_job_id` 定位原 OCR 子作业实际区间计划；可验证 `ocr_ready`/`assets_ready` + `(local_page_index, raw_image_key)` 防覆盖；`no_cache` 同步单片即下图片并走统一 `ChunkResultRef`；117 片第 80 片故障后新 job 普通重试仅跑剩余 38 片；并发去重与租约保护通过 |
| **B4** | **Capabilities 扩展、前端 UX、超时预算与下游兼容** | `rust_api/src/services/capabilities.rs`、`job_runner/process_runner/{timeout_support,execution}.rs`、`scripts/devtools/inspect_translation_repair_candidates.py`、`frontend/src/js/{api/capabilities,config/upload-limits,config/upload-constants,features/upload/controller}.ts`、`frontend/src/pages/home/features/{upload/use-ocr-upload-limits,library/detail/*}` | 测试环境开启统一开关验收：`auto_chunking` 契约与新旧前后端四象限兼容通过；按 worker 阶段精准分级的超时预算生效；1169 页合成 PDF 经 OCR→Normalize→Translate→Typst/rpr_fit→Reader 全链路通过；桌面端 `sync-frontend` 与 `verify-frontend-sync` 通过 |
| **B5** | **真机/Docker 验收、资源基准、生产开放与有界并发** | `rust_api/src/job_runner/ocr_flow/paddle.rs`（共享限流器与并发 2 验证）、开关默认值切换、基准脚本与验收记录 | 在真实 Windows 桌面端（嵌入式 Python 3.11 + 非 ASCII 路径）与 Linux Docker 验证切片、应用重启后缓存恢复、取消无残留及 1169 页内存/耗时基准（含 `reader-regions`）；通过后将统一开关默认置 `true` 正式开放生产能力，并按压测数据独立决定 `workers` 默认值是否升至 `2` |

---

## 5. 全量回归测试矩阵与架构交付门禁（I-D10）

### 5.1 准入与校验矩阵测试
- 页数边界：`998`、`999`、`1000`、`1169` 页；环境变量 `RUST_API_PADDLE_MAX_PAGES=0`、`8`、`999`；`RUST_API_UPLOAD_MAX_PAGES` 全局限制独立生效。
- 字节边界：恰好 `50MiB`、`50MiB + 1B`、`100MiB`、`100MiB + 1B`；`no_cache` 追加尾注释导致跨 50MiB 边界时自动二分。
- 入口全覆盖：`Book`、`Translate`、独立 `Ocr`；普通上传、spooled upload、bundle、文献库详情页、MCP `retainpdf_create_job` / `retainpdf_create_ocr_job`、`retry-stage`。
- 选页语法与语义：`1-500`、`501-1000`、`1000-1169`、`1-1050`、`1,3-5,4-7,1000-1169`（重叠去重）、空串、`all`、`0`、越界、逆序、非法字符；验证 BookDetail 不再发生二次裁剪、合法 MCP 双范围（OCR `501-1000` + 翻译子集 `10-19`）保持精准 10 页不扩大、越界双范围在创建期 400 拦截。
- 非分片回退与安全边界：自定义 `paddle_api_url`、`source_url`（含远程 URL+`page_ranges` 拒绝）、`official_cli`、服务端 `single_upload`；客户端伪造 `ocr.options.paddle_chunk_policy` 必须 400 拒绝。
- 修订旧测试断言：`job_validation.rs:728-747` 与 `paddle.rs:647-710` 中原“选页和 Ocr 禁用分片”的旧预期按新契约更新。

### 5.2 切片、合并与 Markdown 发布测试
- 1169 页按默认 20 页切为 59 片（末片 9 页）；单片超 50MiB 自动二分；单页超 50MiB 明确报错。
- 并发/乱序完成下页面顺序严格保序；缺片、末片缺失、末尾截断、空分片计划、重复片、少返回、多返回、损坏 JSON 必须失败（无静默错位）。
- 确定性 ID 重映射：单页 >1000 块、高度稀疏 ID、片内同 group 共享新 ID、跨片不同 group 零碰撞、`null`/`-1` 哨兵保留。
- 第 999/1000 页交界处正文、跨页续接、表格、图片与路径重写验证；同分片不同页存在同名图片（如均含 `imgs/0.png`）时 `(local_page_index, raw_image_key)` 无互相覆盖。
- 断言最终 `result.json` 与 `md/full.md` **各仅发布一次**，每张远程 Markdown 图片**仅成功下载一次**；测试取消切片子进程、取消提交、取消轮询、取消图片下载均能及时终止且无孤儿进程。

### 5.3 恢复、缓存与额度保护测试（固定 117 片 10 页夹具）

| 故障注入场景 | 预期结果 |
|---|---|
| 第 80 片返回 `12001`（QuotaExceeded） | 立即停止后续提交，前 79 片保持 `assets_ready` 可恢复 |
| Book 父任务发起普通 OCR 重试（新 `job_id`） | 通过 `artifacts.ocr_job_id` 定位原 OCR 子作业实际区间计划（含二分边界），前 79 片全部缓存命中零提交，仅提交第 80–117 片 |
| 进程在 `ocr_ready` 与 `assets_ready` 之间崩溃 | 通过 `manifest.json` 校验 `result_sha256` 识别完整 OCR JSON，不重复扣费；图片 URL 失效时标记 `markdown_assets_partial` 而非静默报告完整成功 |
| 第 21 片缓存 JSON 损坏 | 仅重算第 21 片，其余 116 片正常复用 |
| 更改模型（VL-1.6 → VL-1.8）或有效 `optional_payload` | 缓存键变化，不误命中旧缓存 |
| 原始远程图片 URL 失效但本地 `assets/` 完整 | 完整复用本地资产，不重调 OCR，不报图片下载失败 |
| `ocr.no_cache=true` 或 `force_full_reprocess=true` | 不读不写共享缓存，每片完成后立即暂存至作业私有目录，防末片结束时首片 URL 过期 |
| HTTP 400 + `code=10010` / HTTP 429（均入 `QueueFull`） | 在 `QueueFull` 分支统一处理 `Retry-After` 与有界退避重试并降速，不短路失败 |
| HTTP 400 普通参数错误 / HTTP 403 + `12001` | 不自动重试 |
| 已拿 `task_id` 轮询阶段短暂 502/断网 | 续轮询原 `task_id`，不重复 submit 扣费 |
| 两个相同作业同时启动 | Singleflight 生产者去重，仅 1 次远程 submit |
| 缓存过期清理与活动任务并发 | 活跃租约保护，绝不误删正在使用的分片缓存 |

### 5.4 1169 页下游全链路完整性测试
使用合成 1169 页 PDF，至少在以下关键边界页嵌入唯一可检索标记：
`1, 9, 10, 11, 20, 21, 99, 100, 101, 998, 999, 1000, 1001, 1050, 1168, 1169`

逐项验收：
- `document.v1.json` 总页数 `1169` 及 `source_page_index` 精确对应；
- `p999-b0000` 与 `p1000-b0000` 均正确生成与检索；
- `page-999-deepseek.json` 与 `page-1000-deepseek.json` 与 `translation-manifest.json` 按数值页码正确关联；
- Typst 与 `rpr_fit` 输出 PDF 页数为 1169，且带 `page_ranges=501-1000` 时双语对照 PDF 精确 500 页无二次裁剪；
- Reader `reader-regions`、搜索定位、跳转至 999/1000/1169 页及双栏同步滚动正常；
- 普通重试、仅 Render 重试的实际页数估算、阶段超时与进度显示准确。

### 5.5 架构与构建门禁命令（交付必跑）

**Rust（Windows 须在 PowerShell 或 VS Developer PowerShell 执行）**：
```powershell
python backend/rust_api/scripts/check_architecture.py
cargo build --manifest-path backend/rust_api/Cargo.toml
cargo test --manifest-path backend/rust_api/Cargo.toml
```

**Python**：
```powershell
python backend/scripts/devtools/check_pipeline_architecture.py
python backend/python-tests/run_python_tests.py
python backend/scripts/devtools/sync_python_requirements.py --repo-root . --check
```

**前端与桌面端**：
```powershell
npm --prefix frontend run typecheck
npm --prefix frontend run test
npm --prefix frontend run build
npm --prefix frontend run visual:check
npm --prefix desktop run sync-frontend
npm --prefix desktop run verify-frontend-sync
npm --prefix desktop test
```

**真实运行时验收**：
- Windows 10/11 x64 桌面打包环境（嵌入式 Python 3.11 + 非 ASCII 路径 + 应用重启后缓存恢复 + 取消无残留子进程）；
- Linux Docker 自建镜像环境（PyMuPDF 可用性 + 缓存目录权限与容量清理）。

---

## 6. 风险台账与非目标（Out of Scope）

| 风险 / 边界 | 应对与说明 |
|---|---|
| **跨分片物理边界的原生跨页结构损失** | 每 20 页切分会在分片接缝处阻断 Paddle 服务端原生 `restructurePages`/`mergeTables` 视野；由下游 `document_schema` normalized continuation 机制兜底，本方案不改模型本身 |
| **大书 `1169` 页峰值内存与 `reader-regions` 体积** | OCR 合并阶段通过流式写盘控制峰值；Python normalize/render 与 Reader API 先在 B5 做实测基准，仅在实测成为瓶颈时按数据引入分页/分批编译，首版不重构核心渲染排版质量算法 |
| **Paddle 远程 URL（`source_url`）不支持选页与分片** | 首版显式 400 拦截远程 URL + `page_ranges` 并引导用户上传本地文件，不做服务端代下载远程大文件再分片 |
| **不引入投机式重复提交（Hedging）** | 防止在按页计费或每日配额账号下造成不可控的双倍扣费 |
| **MinerU 单次 600 页上限** | 方案 I 聚焦 PaddleOCR 本地自动分片；MinerU 本身无本地自动分片设计，仅在本方案中受益于「指定页码范围按有效页数与实际子集大小校验」（例如 1169 页原书选 1–500 页可用 MinerU 正常提交） |
