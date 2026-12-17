> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/paddle_ocr_api/README.md`

# RetainPDF 上游借鉴、规则清洗审计与 PaddleOCR-VL-1.8 适配计划方案

> **文档性质**：只读深度审计与可执行实施计划（未修改仓库源码、未新建分支、未合并上游、未更改 `.git/config`）。  
> **审计日期**：2026-12-08  
> **目标仓库**：`Dongyurocket/retain-pdf`（`c:/Users/yusen/Downloads/retain-pdf`）

---

## 1. 基线快照与执行摘要

### 1.1 核验基线

| 维度 | 核验值 | 说明 / 来源 |
| --- | --- | --- |
| 本地 `main` (`HEAD`) | `b384968c2` | 基于 `v4.3.13`（2026-11-12）+ Unreleased（桌面端仅发 Windows、停止发布 Docker Hub 镜像） |
| 上游 `wxyhgk/retain-pdf@main` | `f358e6061` | 提交时间 `2026-12-03 09:24:12 +0800`（仅通过 `git -c http.sslBackend=openssl fetch` 拉取到 `FETCH_HEAD`） |
| 共同分叉基点 (`merge-base`) | `9bff7c96a` | `2026-08-24 00:37:01 +0800` |
| 提交差 (`HEAD...UPSTREAM`) | **领先 50 / 落后 4533** | `first-parent`: 1801 条；`no-merges`: 3589 条；`merges`: 854 条 |
| 上游 `devlog` 覆盖（10–12 月） | **809 条** | `2026-10.csv` (240) + `2026-11.csv` (559) + `2026-12.csv` (10)；`feat:301, fix:261, refactor:105, docs:57, perf:36, chore:33, test:16` |
| 本地 Python `services/` 规模 | **645 文件 / 72,187 行** | 含 `re.*` 调用 **421 处**（其中 `re.compile` **210 处**），集中于 `rendering/layout` (177) 与 `translation` (200) |
| PaddleOCR-VL-1.8 发布基线 | **PaddleOCR `v3.8.0`** | 发布时间 `2026-12-03T06:06:06Z`（`14:06 +0800`，早于上游推送约 4.7 小时之后），`arXiv:2612.04209` |

### 1.2 三大问题核心结论

1. **上游落后内容（不整体 merge，分批定向移植）**  
   上游已将 Rust 拆为 16+ crate、Python 拆为 9 个子包、SQLite 迁至 v48、前端重构为 monorepo 并引入多用户/中转计费（`retainpdf-relay`）与独立 Node 排版引擎（`rpr_fit`），**整体 merge 成本高且违背 Fork 定位**。但其中 **8 组 P0 级修复**（JSON 弯引号破坏、Paddle 元数据/表注误杀、OCR/LLM 错误码与快速失败、公式渲染防崩、OCR 几何修复、模型元话术拦截、长 PDF 渲染百倍提速、安全与取消竞态）耦合度低、收益极高，建议优先移植。
2. **规则、正则化与清洗逻辑（过度与不足并存，且发现多处“本地与上游共病”）**  
   - **过度清洗 / 误杀**：存在 **14 项**确认问题，其中最严重的是无条件破坏中文弯引号与全角冒号 `：`（`response_parsing.py`）、静默抹除 `\vec{}` 矢量箭头与 `\bf` 粗体、`\,`/`\;`/`\:` 被拆成 `\ ,`/`\ ;`/`\ :`、兜底简化剥离 `\sin`/`\exp`/`\hat`/`\mathbb`（以上多处**连上游最新 `f358e6061` 也尚未修复**），以及 `JOURNAL_RE` 的 `\bno\.?\b` 误命中英文 `"no"`、`formula_classifier.py` 将含 `max`/`aligned` 的纯公式判为文本公式。
   - **单文档过拟合补丁**：`C 0 0 H` / `COOH^*`、`ASMALL` / `ABIG`、`vertices|bump`、`\alpha, \beta` 等硬编码散落多处。
   - **规则不足 / 漏检**：**10 项**缺口，含 4 个官方 Paddle 标签未映射、含 URL/邮箱的未翻译整段逃过 `english_residue` 检查、`formula_protection.py` 仅守卫 8 个希腊字母（漏 `ρ/θ/λ/ω/σ/π/Δ/Ω`）、`reference_section.py` 漏认 Paddle `heading` 与中文「参考文献」、`_CJK_CHAR_RE` 缺少 CJK 扩展 B–I 区。
   - **重复与死代码**：多组正则跨文件粘贴；`paddle/body_repair.py`（502 行）的门控键 `enable_body_repair` 在生产代码无任何写入点，连同旧版遗留模块约 **2,400 行**可清理。
3. **PaddleOCR-VL-1.8 适配（需要有门控的轻量改造，切忌盲目硬切默认模型）**  
   - 核查官方仓库 `PaddleOCR/main` 的 `_api_client/models.py`（抓取于 2026-12-05），**AI Studio 异步 Jobs API (`paddleocr.aistudio-app.com/api/v2/ocr/jobs`) 的官方枚举目前仍仅列至 `PaddleOCR-VL-1.6`**；而 AI Studio 同步 `/layout-parsing` 文档（`Tmx6zw0xv`，2026-12-03 更新）与百度智能云 OCR（`aip.baidubce.com`，schema 不同）已上线 `PaddleOCR-VL-1.8`。上游 `f358e6061` 的 `ocr_providers.json` 也仍停留在 `PaddleOCR-VL-1.6`。
   - **高风险隐雷**：本仓库 `paddle_api.py` 与 `paddle_payload.rs` 重复硬编码了 `restructurePages: true` + `mergeTables: true` + `relevelTitles: true`。在 **VL-1.8** 上，≥2 页文档同时开启这三项会**自动触发新的 CPU 文档级后处理模型**（官方基准 `0.515 → 51.28 ms/页`，约 **100×** 耗时增长，且会合并跨页表格、衔接跨页段落），可能破坏 RetainPDF 的按页 `bbox` 叠加渲染。
   - 建议先将 `PaddleOCR-VL-1.8` 加入**可选模型与别名**，合并 Rust/Python `optionalPayload` 构造并按版本门控透传 `useLayoutDeform` / `layoutSplitFormula`，校准 `restructurePages` 与 `useSealRecognition`，补齐 4 个未映射标签及 `quad`/`warp_params` trace；**待实机探活确认异步端点稳定接受 `PaddleOCR-VL-1.8` 后，再切换默认模型**。

### 1.3 总体治理路线图

```mermaid
flowchart LR
    P0["Phase 0: 探活与基线冻结"] --> P1["Phase 1: P0 止血与高危规则修复"]
    P1 --> P2["Phase 2: PaddleOCR-VL-1.8 适配"]
    P1 --> P3["Phase 3: 上游质量与性能移植"]
    P2 --> P4["Phase 4: 规则去重、死代码清理与中大型评估"]
    P3 --> P4
```

### 1.4 本 Fork 不可破坏的既有资产与红线

在后续任何移植与改动中，必须明确保留以下本地独有资产（来源：`git log f358e6061..HEAD` 与 [CHANGELOG.md](file:///c:/Users/yusen/Downloads/retain-pdf/CHANGELOG.md)）：

- **发布边界红线**：桌面端仅构建与发布 Windows 10/11 x64（`35344140a`）；停止发布官方 Docker 镜像，仅保留本地构建脚本（`2d0426c1c`）；禁止开启隐式 electron-builder publish（`b384968c2`）。
- **彻底重跑双缓存绕过**（`1c454b79a`，v4.3.13）：强制重跑同时清除翻译单元缓存与领域上下文，并为 Paddle 远程 URL 下载后生成唯一上传副本。
- **自定义 OpenAI 兼容接口免余额校验**（`f45194ed0`，v4.3.12）：仅 `api.deepseek.com` 执行余额探测，第三方网关直接放行。
- **进程超时与单次请求超时解耦**（`7e322b89a`，v4.3.11）：默认单次请求 120s 不再杀掉整段 Python worker（回退 1800s 进程墙）。
- **桌面端动态三端口 + `runtime-ports.json` + 真实 bind 探测**（v4.3.7–v4.3.9）：规避 Windows HNS 端口保留块。
- **目录点线 leader 清理与航空航天力学双语术语库**（`750c604bb`、`8a104b291`，v4.3.6）。
- **轻量 stdio MCP 桥接**（`f91d189c5`，v4.3.5）：`mcp/` 直连本地 Rust API，支持 `api_base = "auto"`。

---

## 2. 专题一：上游落后内容审计与定向移植方案

### 2.1 上游 854 条合并提交分布与结构差异

| 分类 | 合并数 | 上游主要演进 | 与本地 `main` 兼容性 |
| --- | ---: | --- | --- |
| Translation & Agents | 219 | `translation-classic` 拆包、`translation-agent`（通读/按节/审校）、`table-agent`、`toc-agent` | Classic 修复易移植；Agent 体系耦合度高 |
| Ask / AI / Reader | 136 | ACP 桥、`ask-agent`、`pi-agent`、OpenCode 一键代装、OpenUI、主/副对话、记忆库 | 独立庞大生态，与本地无关 |
| Rust API / Jobs / DB | 135 | 9 领域 crate 拆包、223→134 接口登记表、删 58 旧路由、DB 迁至 v48、错误码目录、幂等与安全加固 | 错误码/安全/状态修复可定点移植；拆包不搬 |
| OCR & Providers | 94 | `GLM-OCR`、Paddle 分片上传与 `official_cli`、错误码映射、选页子 PDF 确定性、扫描公式编号 | 错误码、分片、确定性高价值 |
| Normalize & Schema | 68 | `pdf_geometry` / `estimated_lines` 拆分、1% 越界夹回、公式编号挂接、目录/符号表拆条、`U+FFFD` 恢复 | 高度同源，极易移植 |
| Rendering & Cleanup | 61 | `rpr_fit` JS 排版引擎、`reader-layout` HTML 页、PyMuPDF 提速、标题/图注字号、链接迁移、目录原位替换 | Typst 共用预处理与性能修复极易移植 |
| Frontend / Web UI | 46 | `@retainpdf/ui` 原语库、契约生成 API 客户端、编辑部 2.5D 动效、阅读器层优化 | 目录结构不同，仅借鉴思路 |
| Infra / CI / Repo / Docs | 32 | Monorepo 重组、按需字体/Typst npmmirror、Mac 公证、Linux standalone Python | 多数不适用 Windows-only Fork |
| Desktop / Windows | 10 | Windows 进程存活判定、Python bundle 校验与瘦身、UTF-8 控制台修复 | 精准适用 |
| Other | 53 | 杂项同步与小修 | 按需忽略 |

> **说明**：`git diff --stat 9bff7c96a..f358e6061` 显示 13,643 个文件变更，主要源于上游目录重组（`backend/scripts` → `backend/pipeline` + `backend/translation*`、`frontend` → `frontend/web` + `packages/*`、`backend/rust_api` → `backend/packages/retainpdf-*`），并非 4533 项独立功能。

### 2.2 先排除：本 Fork 已具备或已移植的内容

| 能力主题 | 本地已有提交 | 对应上游提交 / 分支 | 结论 |
| --- | --- | --- | --- |
| 上游重试韧性、402 快速失败（部分）、续接排除图注、复核降级 | `5ef990b29` | `571dff65a`、`12ec3c5f2` 等 | **已有基础**；但需补齐上游 11 月新增的 401/403/402 运行期凭据熔断与业务码分类 |
| 阅读器 `PdfPageSlot` 窗口虚拟化释显存 | `8f68a9f55` | 阅读器性能系列 | **已有**；可额外借鉴 `757a5cdea` 的 `textLayer` 独立懒挂载 |
| 桌面端退出杀进程树 `killProcessTreeSync` 与信号关机 | `12fb4a9ed` | `00565c131`、`e65a61d4` | **已有**；可补上游 `4b53ac299` 的 Windows `OpenProcess` 精确存活判定 |
| 提交/重试即链 `active_job_id`、未翻译块警告 | `55e66d27b` | `46dc054c7` 等 | **已有**；但需补 `46dc054c7`“未翻译计数排除公式块” |
| 图书馆分页/刷新、OCR 失败清理防阻塞删除 | `7ab0d77ea`、`5e9557214` | PR #91 等 | **已有**；注意避免覆盖本地删除保护 |
| 断点恢复后进度卡跟随新任务 | `7e322b89a` | `fix/component-bugs-batch2` | **已有** |
| 目录点线 leader 页码残留重叠修复 | `750c604bb`、`8a104b291` | `8cb12d476`（路线不同） | **已有**（本地走内容流同行连续移除 + TOC 框扩展）；若移植上游原位替换需显式兼容 |
| 术语表 CSV 导出 UTF-8 BOM | `f91d189c5` | `8334579e` | **已有**；可补防公式注入与 TSV/XLSX 导入 |
| 自定义模型配置与免 DeepSeek 余额校验 | `866a2c9cb`、`f45194ed0` | 上游仍按域名探测 | **保留本地实现** |
| stdio MCP 桥接 | `f91d189c5` | `82629c90f`（Rust CLI 2 工具版） | **保留本地实现**（本地 Python 桥功能更全且适配动态端口） |

### 2.3 P0：强烈建议立即定向移植（高收益 / 低耦合 / 真实缺陷修复）

| 编号 | 移植项 | 上游参考 SHA | 解决的问题与收益 | 涉及本地路径 | 耦合/风险 |
| --- | --- | --- | --- | --- | --- |
| **U-P0-1** | JSON 弯引号/全角冒号安全解析 | `e3bf7d8ea` | 先尝试严格 `json.loads`，失败再做宽松替换，彻底解决中文译文含 `“”` / `：` 被改坏导致 JSON 解析失败或冒号变半角 | [response_parsing.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/llm/shared/response_parsing.py) | 极低 |
| **U-P0-2** | Paddle `relations.py` 元数据与标注三修 | `2c90e5fa5`<br>`06982c2c3`<br>`3482c328` | ① `copyright`/`funded by`/`open access` 等段中线索限 `≤40` 词、段首限 `≤80` 词（上游实测修复 189 词方法段误跳过）；② `Keywords:` 与致谢/作者贡献/利益声明小标题正常翻译；③ `resolve_figure_title` 区分表题/图题；④ `resolve_vision_footnote` 改为前缀→前锚点→整词 `\btables?\b`，消除 `stable`/`suitable` 误伤 | [relations.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/provider_adapters/paddle/relations.py) | 极低 |
| **U-P0-3** | OCR 与 LLM 错误码细化 + 双键信封 + 运行期熔断 | `22e346374`<br>`b8dde2a16`<br>`c489d4d8e`<br>`f30b64126`<br>`4e6a190f0`<br>`a819d8b8c`<br>`90504be4c`<br>`c46af5400` | ① Python `paddle_api.py` 同时识别 `code/msg/traceId` 与 `errorCode/errorMsg/logId`（修 HTTP 200 漏判）；② Paddle `12001`（HTTP 403）归为 `upstream_quota_exhausted` 而非鉴权失败；③ Paddle 提交遇 `10010`/429/HTTP 500 退避重交；④ 新增 `ocr_file_rejected` / `ocr_provider_failed` / `out_of_memory` / `path_too_long` / TLS 细分码；⑤ 翻译 401/403/402/模型不可用/地区不支持立即凭据级熔断并支持 `failed_stage=translation` 从翻译续跑不重跑 OCR；⑥ 零产出任务带出最高频上游报错而非「未识别根因」 | [paddle_api.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/ocr_provider/paddle_api.py)、[errors.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/ocr_provider/paddle/errors.rs)、`translation/llm/`、失败分类器 | 低–中 |
| **U-P0-4** | 公式源文修补与 Typst 防崩组合 | `09e65f148`<br>`557a063a1`<br>`06469d290`<br>`2b0b58760` | ① 不再删 `\begin{array}...\end{array}`；② 补齐不成对 `\left`/`\right` 与句末截断 `$`；③ `\textcircled`/`\circled` 转为 Unicode 圈字 `①–⑳` 避免 `mitex` 整本编译失败；④ `\\` 换行符环境不压单斜杠（参考上游 `source_repair.py`）；⑤ `F_1_*` 同底数双下标补空底数 `separate_double_scripts`；⑥ 转义 `[@foo]` 防 `cmarker` 误当 Typst 引用 | [latex_normalizer.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/fallback/latex_normalizer.py)、[inline_math.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/core/inline_math.py)、Typst 输出层 | 低 |
| **U-P0-5** | 表/图/代码标题不丢弃 + 译文底色不擦小图标 + 未译计数修正 | `e0abb498f`<br>`dff80b679`<br>`50eaef746`<br>`46dc054c7` | 配合 U-P0-2 区分出 `table_caption` 后，确保翻译与渲染预热/擦原文不漏掉 `table_caption`/`image_caption`/`code_caption`；译文底色限定在原 OCR 框内防擦除 Crossmark 等小图标；未翻译块警告排除公式块 | `translation/`、`rendering/`、`rust_api/` | 低 |
| **U-P0-6** | OCR 归一化几何与 `U+FFFD` 替换字符恢复 | `50052df0`<br>`7d0e0a2fb`<br>`74dc2139`<br>`5b88a3a4e`<br>`e97fab3e1`<br>`11948aebd` | ① MinerU 保留原生 `provider_layout` 行不再被压成 1 行；② Paddle 刚好两行不再被估成 1 行；③ 超出页边 `≤1%` 的块安全夹回页内防校验失败；④ OCR 输出 `U+FFFD` 用原 PDF 文字层恢复，并同步更新 `content.text` / `line_texts` / `segments`；⑤ 文字层无对应符号时不把删除 `U+FFFD` 当恢复成功 | [content_extract.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/provider_adapters/paddle/content_extract.py)、[paddle_normalize.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/ocr_provider/paddle_normalize.py)、`document_schema/` | 低–中 |
| **U-P0-7** | 模型自问自答 / 元话术泄露拦截 | `cf72687f`<br>`fe438baa8` | 移植上游 `self_correction.py`（检测 `Wait—` / `等等，` / 复述要求 / 谈提示词角色 / 中英夹杂自我纠错等），解决推理型/轻量模型把思考过程写进译文且逃过 `english_residue` 的问题 | `backend/scripts/services/translation/llm/validation/` | 极低 |
| **U-P0-8** | 长 PDF 渲染提速 + 超大书分片编译 | `fc615b72a`<br>`2b0b58760` | PyMuPDF 页面分析先查不带 `xrefs` 的图片框、首行缩进读文字层跳过图片解码（上游 481 页扫描书：**50.6s → 0.3s**、**78.2s → 1.7s**）；≥2000 页自动按 1024 页分片编译 Typst 再用 `pikepdf` 合并 | `backend/scripts/services/rendering/` | 低 |
| **U-P0-9** | 安全边界、取消竞态与持久化止血 | `ccbe29df`<br>`376b6609`<br>`9b537dd2`<br>`5baf06b58`<br>`d33b04d0`<br>`afa7f8175`<br>`4b53ac299`<br>`5b96b7ea6`<br>`72223cea2` | ① `ocr.options.command` / `raw_provider` 锁定为服务端独占，防请求覆盖执行任意命令；② MinerU zip 拒绝对路径/`..`、`resolve_data_path` 展开符号链接边界检查；③ 父任务取消后阻止 OCR 子任务发起付费调用；④ 原地重跑保留 `<名>.previous.pdf`，失败/取消自动回指；⑤ `pipeline_events.jsonl` 启动截断半行 + 对账逐任务错误隔离；⑥ Windows `OpenProcess` 精确检查 worker 存活；⑦ 续跑不把已译与未译块混编为同一接续组 | `backend/rust_api/src/`、`backend/scripts/` | 中 |

### 2.4 P1：中期建议按需移植（中收益 / 中等耦合）

| 编号 | 移植项 | 上游参考 SHA | 价值说明 | 优先级建议 |
| --- | --- | --- | --- | --- |
| **U-P1-1** | 论文符号表（Nomenclature）原位替换 | `a9d52beb6` | 按文字层拆 `symbol_entry`，保护符号/单位/公式，仅擦除说明并原基线写中文；**高度契合航空航天与流体力学论文** | 强烈推荐 |
| **U-P1-2** | 跨栏/跨页续接三项增强 | `1615ef7fc`、`5b88a3a4e`、`7631bcc14`、`907e2fcca` | 跨页头尾只在正文块算（页首是图注不再打断）；双栏交错按栏内顺序；夹独立公式 `$$...$$` 照常接续；整段翻后按正文比例切回且不切开公式 | 推荐 |
| **U-P1-3** | 行间公式编号归一化挂接（3 来源） | `d743ad23d` | `formula_number` 几何配对 → LaTeX `\tag` → PDF 文字层同行扫描，宁缺毋滥，不依赖额外模型 | 推荐 |
| **U-P1-4** | 标题字号按原文只缩不放 + 扫描件默认墨迹缩进 | `ef27669ac`、`70c4ebe44` | 避免短中文标题在宽框里被异常放大；扫描件自动按灰度墨迹估算首行缩进（`RETAIN_RENDER_PIXMAP_INDENT=0` 可关） | 推荐 |
| **U-P1-5** | 原文 PDF 链接迁移到译文 | `5b88a3a4e`、`71d04cd76` | 将 DOI/交叉引用/目录跳转框迁到译文文字（浮点对比缓存，10 页 321 链接 2.06s） | 推荐 |
| **U-P1-6** | 中文排版规范化 `cjk_text.py` | `f9139914e` | 引用词+编号、数字+单位改不可断空格，统一括号/引号/省略号、去掉上标前后多余空格 | 推荐 |
| **U-P1-7** | Paddle 大文件分片上传 + 选页子 PDF 确定性 | `4d9e93579`、`a97053bce` | 突破 AI Studio 本地上传 50MB / 长书限制；`tobytes(no_new_id=True)` 确保选页重试不重复付费 | 视长书频次 |
| **U-P1-8** | 术语表导入增强与上限 `200 → 1000` | `4ecbcde70`、`bbbe3cc58`、`8334579e` | 支持 TSV/XLSX、GB18030/UTF-16 解码、防 CSV 公式注入、保留 `context` 避免 PUT 清空、分隔符打分修正 | 推荐 |
| **U-P1-9** | 体验与运维细节包 | `5bfe7313e`、`c73c63028`、`1064ed4a6`、`dbe444e15`、`eb0ffd31`、`30039e03`、`757a5cdea`、`183303d46`、`e217c8fc0` | OCR 期并发域预热 + 90% 后 1s 轮询；429/503 `upstream_wait` 进度提示；`Idempotency-Key` + `derived_job_active`；共享缓存 TTL 与中间产物清理；Rust `Regex` 静态化；阅读器 `textLayer` 懒挂载；浏览器打双语 MD zip；OpenAI 探测自动回退 `max_completion_tokens` | 按需分批 |
| **U-P1-10** | 目录页按文字层拆条目与原位替换 | `4e7603d10`、`95ff297d1`、`8cb12d476`、`24c084475` | 保留原书章号、点线与页码，仅按字擦除标题并原基线写入中文（需与本地 `750c604bb` 共存并设回退） | 视目录需求 |

### 2.5 P2：需独立可行性评估（高耦合 / 架构级）

- **`rpr_fit` JS 排版引擎**（含 `rpr-table` 表格重排、`reader-layout` HTML 译文页、思源宋体 W300 细体）：需引入独立 Node/Electron 运行时与 `retain-pdf-rendering` 引擎包，体量与维护面翻倍；建议先用 5–10 篇代表性论文对比本地 Typst vs 上游 `rpr_fit` 效果再决策。
- **`translation-agent` / `table-agent` / `toc-agent`**：多轮 Agent 翻译在人文社科与复杂表格上质量显著提升，但 Token 成本约 **2×–3×**；若主要用于理工科论文，可仅借鉴 `table.v1` 表格结构模型与按段校验思想，不急于引入整套编辑部 UI。
- **`GLM-OCR` + OCR/翻译流式并行**（`2e1f8adf8`、`61a4909a2`）：若用户有智谱 Key 或需缓解 Paddle 高峰排队，可作为轻量 remote provider 独立接入。
- **扫描件公式编号 `rapidocr` 截图小模型**（`1153407f0`）：增加约 **350 MB** 依赖体积，仅在大量纯扫描件且缺公式编号时以可选 extra 引入。
- **字体/Typst 按需下载**（`e17f4f7a6`）：依赖外部 npmmirror 包发布链路，对个人 Windows 安装包属可选项。

### 2.6 明确不建议合并（Drop）

- **16+ Rust crate / Python 9 包拆分、删 58 条旧路由、DB v31–v48 重写**：纯规模治理重构，对单人维护 Fork 收益远低于合并冲突成本。
- **多用户账号隔离（`1289d9bb5`）与按页计费中转服务 `retainpdf-relay`（`c7bfeb66c`）**：非个人桌面/自部署场景。
- **下载默认加 `RetainPDF` 水印（`caa9b732b`）**：降低个人学术阅读与归档体验。
- **macOS 签名公证 / Linux `python-build-standalone` 打包 / Docker Hub 发布流水线**：直接违背 Fork 既定边界红线。
- **`ask-agent` / `pi-agent` / OpenCode 一键代装 / OpenUI / ACP 控制树**：代码体量巨大、外部 CLI 依赖复杂，与既有 `mcp/` + 外部 Agent 工作流重叠。

---

## 3. 专题二：规则、正则化与清洗逻辑深度审计

### 3.1 全仓量化基线与本地 vs 上游 18 模块对比

本地 `backend/scripts/services/` 共 **645 文件 / 72,187 行 / 421 处 `re.*`（210 `re.compile`）**，主要分布：
- `rendering/layout`：97 文件 / 10,783 行 / **177 `re.*`**（占 42.0%）
- `translation/core`：37 文件 / 4,761 行 / **82 `re.*`**（占 19.5%）
- `translation/services`：66 文件 / 7,046 行 / **60 `re.*`**（占 14.3%）
- `translation/llm`：81 文件 / 11,862 行 / **58 `re.*`**（占 13.8%）
- `rendering/output` + `document_schema` + `ocr_provider` + `source_cleanup` 等：其余 **44 `re.*`**（占 10.4%）

| 核心规则文件（本地 basename） | 本地行数 | 上游行数 | 差异 (`+ / -`) | 上游演进状态 |
| --- | ---: | ---: | --- | --- |
| `latex_normalizer.py` → `retainpdf_math/normalize.py` | 270 | 270 | `+2 / -2` | 仅修 `\begin{array}`，**其余高危 bug 双方共病** |
| `inline_math.py` | 314 | 291 | `+59 / -82` | 抽出 `retainpdf_math.render_prep` / `source_repair`、补上标识别 |
| `png_renderer.py` | 249 | 260 | `+22 / -11` | 小幅渲染兜底调整 |
| `line_structure.py` | 325 | 325 | `+7 / -7` | 几乎未改 |
| `typst/repair.py` | 243 | 248 | `+22 / -17` | 轻微调整 |
| `text_rules.py` | 240 | 240 | `+1 / -1` | **几乎未改，共病仍在** |
| `reference_section.py` | 111 | 110 | `+4 / -5` | **几乎未改，共病仍在** |
| `soft_hints.py` | 194 | 194 | `+5 / -5` | **几乎未改，共病仍在** |
| `legacy_policy_checks.py` | 91 | 59 | `+2 / -34` | 删除 `should_force_translate_mixed_literal_item` |
| `formula_protection.py` | 604 | 293 | `+31 / -342` | 拆分 token 保护工具函数，核心正则 **仍基本一致** |
| `garbled_reconstruction.py` | 460 | 559 | `+156 / -57` | 迁入 `translation-classic` |
| `english_residue.py` | 326 | 346 | `+44 / -24` | 局部放宽/补充 |
| `quality.py` | 399 | 598 | `+222 / -23` | 接入 `self_correction` 等新检查 |
| `continuation/rules.py` | 399 | 413 | `+19 / -5` | 续接边界小修 |
| `paddle/relations.py` | 158 | 192 | `+56 / -22` | 已修元数据词数上限、表题/图注、Keywords；`_body_flow_start_order` 仍共病 |
| `paddle/body_repair.py` | 502 | 502 | `+0 / -0` | **双方均为 0 写入点死代码** |
| `paddle/content_extract.py` | 229 | 70 | `+64 / -223` | 估行与行内公式拆分抽到 `document_schema/estimated_lines.py` |
| `document_schema/toc.py` | 140 | 140 | `+0 / -0` | 上游另建 `toc_pages.py` (1371 行) |

### 3.2 流水线清洗冲突与重复示意图

```mermaid
flowchart TD
    A["OCR 原始 JSON"] --> B["paddle/block_labels.py (漏 4 标签)"]
    B --> C["paddle/relations.py (无长度限制误杀 + stable误伤)"]
    C --> D["policy / text_rules / reference_section / soft_hints (3份重复正则 + no误命中)"]
    D --> E["formula_protection.py (价格$误判 + 仅8希腊字母)"]
    E --> F["LLM 翻译 -> response_parsing.py (无条件替换中文引号与：)"]
    F --> G["validation: english_residue.py (含URL整段跳过检查)"]
    G --> H["inline_math.py (\\b破坏 + \\left\\{变{ + \\text劈碎\\frac)"]
    H --> I["latex_normalizer.py (删\\vec/\\bf/array + 拆\\;\\, + 双写清理)"]
    I --> J["source_cleanup/formula_classifier.py (max/aligned误判文本公式)"]
```

### 3.3 A 类：过度清洗 / 误杀 / 破坏性重写（14 项）

| ID | 位置 | 现状规则 / 代码 | 实际破坏 / 误杀样例 | 上游状态 | 建议修复 |
| --- | --- | --- | --- | --- | --- |
| **R-O1** | [response_parsing.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/llm/shared/response_parsing.py#L7-L19) (`L42, L124`) | `json.loads` 前无条件执行 `str.maketrans`，将 `“”‘’` 转 `"`、`：` 转 `:` | 合法 JSON `{"translated_text":"称为“倾转旋翼”：见图1"}` 变为非法 JSON，且即使无引号也静默将中文 `：` 损坏为 `:` | 已修 (`e3bf7d8ea`) | 先做严格 `json.loads`；仅失败时在**JSON 字符串值外部**做宽松引号/冒号修复，绝不改动译文正文 `：` |
| **R-O2** | [latex_normalizer.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/fallback/latex_normalizer.py#L69) | `re.sub(r"\\vec\s*\{\s*([A-Za-z])\s*\}", r"\1", expr)` | `\vec{v}` → `v`、`\vec{F}` → `F`，**静默抹除矢量符号**；且与 `L198` (`\Vec`→`\vec`) 自相矛盾 | **未修（共病）** | 删除该条规则，`mitex`/MathJax 均原生支持 `\vec{v}` |
| **R-O3** | [latex_normalizer.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/fallback/latex_normalizer.py#L70-L86) (`L218`) | 剥离 `\bf` / `\pmb` / `\rm` / `\it` / `\sf` / `\tt` | 丢失粗体矢量/矩阵语义（`\bf{A}` → `A`、`\pmb{\omega}` → `{\omega}`） | **未修（共病）** | 改写为现代命令（`{\bf x}` → `\mathbf{x}`、`{\rm x}` → `\mathrm{x}`、`{\it x}` → `\mathit{x}`），仅在最终编译失败兜底时降级 |
| **R-O4** | [latex_normalizer.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/fallback/latex_normalizer.py#L230) | `re.sub(r"\s*([=+*/<>:,;])\s*", r" \1 ", expr)` | 破坏 LaTeX 间距命令：`a\,b` → `a\ , b`、`a\;b` → `a\ ; b`、`a\:b` → `a\ : b`；拆断 `:=`、`<=`、`>=` | **未修（共病）** | 使用负向后行断言 `(?<!\\)` 跳过转义标点，且保护双字符运算符 `:=`, `<=`, `>=`, `!=`, `<>` |
| **R-O5** | [latex_normalizer.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/fallback/latex_normalizer.py#L67) (`L229`) | `re.sub(r"(?<=\d)\s+(?=\d)", "", expr)` 执行**两次** | 合并矩阵/数组/坐标中相邻数字（`1 0 0` → `100`） | **未修（共病）** | 移除全局数字空格合并；仅限小数点两侧 `(?<=\d)\s*\.\s*(?=\d)` |
| **R-O6** | [latex_normalizer.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/fallback/latex_normalizer.py#L190-L191) | 删除 `\begin{array}{...}` 与 `\end{array}` | 留裸 `&` 与 `\\`，矩阵/行列式渲染崩成源码 | 已修 (`09e65f148`) | 直接删除这两行 |
| **R-O7** | [latex_normalizer.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/fallback/latex_normalizer.py#L248-L270) | `aggressively_simplify_formula_for_latex_math` 仅保留 17 个 `STRUCTURAL_LATEX_COMMANDS`，剥离其余所有单参 `\cmd{x}` | `\sin{x}`→`x`、`\exp{x}`→`x`、`\hat{x}`→`x`、`\bar{x}`→`x`、`\dot{x}`→`x`、`\mathbb{R}`→`R`、`formula_cost.py` 也受影响 | **未修（共病）** | 改为**白名单式剥离**（只剥离确认不被渲染器支持的样式宏），严禁黑名单式剥离未知数学函数/修饰符 |
| **R-O8** | [latex_normalizer.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/fallback/latex_normalizer.py#L31-L32) (`L170-L179`) | 删除公式末尾 `,.;:`；`_compact_letter_hyphen_runs` 将 `x - y` 压成 `x-y` | 丢失句末标点；代数减法被压成连字符且 `L231` 不还原纯字母减法 | **未修（共病）** | 仅限特定场景移除尾标点或移至公式外；缩窄连字符压缩仅作用于已知文本/化学键上下文 |
| **R-O9** | [inline_math.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/core/inline_math.py#L275) | `re.sub(r"\\{2,}(?=[A-Za-z])", r"\\", expr)` | `\begin{cases} a \\b \end{cases}` 变为 `\b`，`mitex` 报 `unknown command: \b` | 已修 (`source_repair.py`) | 移植上游两道约束：含 `begin/substack/atop/matrix/cases/array` 时跳过 + 仅匹配 `[A-Za-z]{2,}` |
| **R-O10** | [inline_math.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/core/inline_math.py#L253-L254) (`L283-L287`) | `\left\{` → `{`（裸分组花括号）；无条件删 `\left`/`\right`；连续调用两次 | 集合括号 `\{x\}` 消失或花括号失衡；高分式括号无法自适应缩放 | 部分调整 | `\{`/`\}` 保持转义；仅在不成对时补 `\right.`/`\left.`，不再无条件剥离；删重复调用 |
| **R-O11** | [inline_math.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/core/inline_math.py#L112-L144) (`L200-L218`) | `_scan_latex_text_blocks` 不追踪外层 `{}` 深度；`TEXT_HEAVY_INLINE_MATH_MIN_TEXT_BLOCKS = 2` 未生效 | `\frac{\text{lift force}}{\text{drag force}}` 被劈碎成 `$\frac{$ lift force $}{$ drag force $}$` | **未修（共病）** | 仅在**顶层花括号深度 `outer_depth == 0`** 时切分 `\text{...}`，并启用 `MIN_TEXT_BLOCKS` 门控 |
| **R-O12** | [relations.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/provider_adapters/paddle/relations.py#L9-L14) (`L66-L71, L94-L97, L107-L133`) | ① 元数据正则无长度限制；② `Keywords:` 与致谢/贡献/利益声明跳过；③ `"table" in lowered` 子串匹配；④ `_body_flow_start_order` 不 `break` 持续覆盖 `front_matter_end_order` | ① 正文提 `copyright`/`funded by`/`open access` 整段不译；② 同页中英混杂；③ `stable`/`suitable` 图注变表注；④ 页内出现第二个 `doc_title`/`abstract` 时前序正文全被判 metadata | ①②③ 已修；**④ 未修** | 移植 ①②③；修复 ④：仅在页首连续前置区（遇到首个长正文/普通节标题即停止）判定 `front_matter_end_order` |
| **R-O13** | [text_rules.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/core/text_rules.py#L40-L44) (`L153-L225`)、[legacy_policy_checks.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/services/policy/payload_rules/legacy_policy_checks.py#L17)、[soft_hints.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/services/policy/soft_hints.py#L124-L142) | ① `JOURNAL_RE` 含 `\bno\.?\b`；② `year and page_range and comma>=1`；③ `CODE_OPERATOR_CHARS` 含 `,;:()/`；④ `REFERENCE_ENTRY_RE` 匹配 `^[A-Z][^,]{0,40},\s+[A-Z]`；⑤ `_looks_like_command_line` 接受任意全小写词开头 | ① `"In 2023, no change..."` 命中参考文献；② `"In 2024, 10-20 m/s..."` 命中参考文献；③ 含括号参数与逗号的工程正文命中代码字面量（`L199` 未查 `prose_cues`）；④ `"However, Mach..."` 命中参考条目；⑤ `"where x = 5"` 命中命令行 | **未修（共病）** | ① `\bno\.?\b` 改为 `\bno\.\s*\d`；② 提高参考文献打分阈值且限制在参考区/短条目；③ `CODE_OPERATOR_CHARS` 剥离普通标点 `,;:` 且 `L199` 增加 `not prose_cues`；④ 收紧作者首字母缩写模式；⑤ 命令头增加常见 CLI 特征/排除英文停用词 |
| **R-O14** | [formula_classifier.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/source_cleanup/planning/formula_classifier.py#L12-L49) | 剥离 `\cmd` 后仅用 `[A-Za-z]{3,}` 判定 `textual_formula` | `C_{max} = F_{tip}/q_{inf}`、`\begin{aligned}` 均被判为 `textual_formula`（`protects_source=False`） | **未修（共病）** | 先剔除 `\begin{env}`/`\end{env}` 与常见数学函数/下标词（`max/min/inf/sup/exp/log/sin/cos/det/lim`），要求至少 2–3 个连续英文自然词才算 `textual_formula` |

### 3.4 B 类：单文档过拟合补丁（4 项）

| ID | 位置 | 硬编码内容 | 风险与处理建议 |
| --- | --- | --- | --- |
| **R-H1** | [latex_normalizer.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/fallback/latex_normalizer.py#L55) (`L68, L196, L240`) | `C 0 0 H`→`COOH`、`~\mathrm{eV}.?`→`\mathrm{eV}`（还误删句点）、`COOH^*`、`\langlen` | 明显针对单篇电催化论文的补丁；剥离出通用归一化主链，移入独立可开关的 `ocr_formula_patches` 表并修正 `eV` 吞句点 |
| **R-H2** | [garbled_reconstruction.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/services/postprocess/garbled_reconstruction.py#L31-L34) (`L82-L86, L97-L100`) | 硬编码 `"ASMALL"` / `"ABIG"`；`GARBLED_GREEK_RE` 只查 `\alpha`；`legacy_style_count >= 2` 判乱码；`LEADING_GLUE_RE` 匹配 `\b[A-Z][A-Z][a-z]{3,}\b` | 含 2 个 `\bf` 的正常矩阵公式触发额外 LLM 重建；`VTail`/`KMeans`/`PValue`/`TTest`/`XPlane` 误判粘连。改用通用重复/乱码熵与 U+FFFD 特征，删除字面词补丁 |
| **R-H3** | [formula_protection.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/core/payload/formula_protection.py#L69-L81) | `GREEK_COMMA_PAIR_RE` 仅特判 `\alpha, \beta` | 泛化为常见希腊字母列举对，或交给统一公式边界器 |
| **R-H4** | [legacy_policy_checks.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/services/policy/payload_rules/legacy_policy_checks.py#L12-L15) | `_PROSE_CUE_RE` 含 `vertices?|order|bump|governed` | 统一复用 `text_rules.PROSE_CUE_RE` 通用功能词集合 |

### 3.5 C 类：规则不足 / 漏检 / 盲区（10 项）

| ID | 位置 | 缺口描述 | 影响 | 建议修复 |
| --- | --- | --- | --- | --- |
| **R-G1** | [block_labels.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/provider_adapters/paddle/block_labels.py#L4-L45) | 漏映射 4 个官方 `PP-DocLayoutV3/V4` 标签：`inline_formula`、`reference`、`seal`、`vertical_text` | 真实任务已出现 `inline_formula`，全部落入 `unknown` | 见专题三第 4.3.4 节映射表（逐一显式落位且保留 `raw_label`） |
| **R-G2** | [relations.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/provider_adapters/paddle/relations.py#L79-L85) | `resolve_figure_title` 忽略 `text` 与 `previous_anchor` | 所有表题被标为 `figure_caption`，翻译风格提示词错用图注 | 移植上游前缀识别（`Table`/`表 N`）+ 前后邻接锚点判断 |
| **R-G3** | [english_residue.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/llm/validation/english_residue.py#L52-L53) | 整段只要含 `@` / `http://` / `https://` 即返回 `False` | 含一个 GitHub 链接或邮箱的**整段未译英文**直接绕过残留检测 | 先将 URL 与邮箱 token 剥离/替换为占位符，再对剩余正文判定 `looks_like_english_prose` |
| **R-G4** | [formula_protection.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/core/payload/formula_protection.py#L24) (`L55, L154`) | ① `INLINE_MATH_RE` 未排除 `\$` 且误匹配价格（`$10 and $20`）；② `L154` 仅查 8 个小写希腊字母；③ `LATEX_FORMULA_RE` 贪婪回溯风险 | 价格被包成公式；流体/物理高频符号 `ρ/θ/λ/ω/σ/π/δ/ε/τ/ψ/Δ/Σ/Ω` 漏保护；长段含 `_` 时性能与误匹配风险 | 参考上游 `33d5ed1d9` 区分价格与公式（`$1/r^2$` 保留为公式）；`L154` 改用完整希腊字符范围 `[\u0370-\u03ff∂∇∑∏∫√∞±×÷≤≥≠≈]`；限制 `LATEX_FORMULA_RE` 连续普通英文词数 |
| **R-G5** | [reference_section.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/services/policy/reference_section.py#L9-L16) (`L41, L83`) | 仅认 `sub_type == "title"`（漏 Paddle `heading`）；`re.sub(r"[^a-z ]+", " ", ...)` 清空中文 | Paddle 文档参考文献截断点失效；中文论文「参考文献 / 引用文献」无法识别 | 同时匹配 `sub_type in {"title", "heading"}`；保留 CJK 字符并扩展中文标题集 |
| **R-G6** | [inline_math.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/core/inline_math.py#L91) (`L293-L298`) | 行内公式漏处理 `\textcircled`；`is_display=True` 仍返回单 `$`；`prev_char != "\\"` 遇 `\\$` 失灵 | `\textcircled{1}` 致整本 Typst 编译崩溃；行内 `$$...$$` 降级 | 统一调用圈字替换；按 `is_display` 保留 `$$...$$`；统计连续反斜杠奇偶性判断转义 |
| **R-G7** | [latex_normalizer.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/fallback/latex_normalizer.py#L117) | `_find_balanced_group` 遇未闭合 `{` 抛未捕获 `ValueError` | 单块 OCR 脏公式可导致渲染异常 | 捕获 `ValueError` 原样透出该宏并记诊断计数 |
| **R-G8** | `translation/llm/validation/` | 缺少模型自我纠错/元话术检测与异常外文脚本检测 | 推理模型漏出 `Wait—`/`注意：按要求…` 或俄/韩/假名幻觉 | 移植上游 `self_correction.py` + `foreign_script` 检查 |
| **R-G9** | `rendering/layout/` & `document_schema/` | 缺少中文不可断空格/标点规范与 `U+FFFD` 替换字符 PDF 文字层恢复 | 图 1 / 10 m/s 行末断开；扫描/字体错码留 `U+FFFD` | 移植上游 `cjk_text.py` 与文字层恢复（含 `11948aebd` 修正） |
| **R-G10** | [legacy_policy_checks.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/services/policy/payload_rules/legacy_policy_checks.py#L9) | `_CJK_CHAR_RE` 仅含 `U+3400..4DBF` 与 `U+4E00..9FFF` | 漏计 CJK 扩展 B–I 区（`U+20000..323AF`）生僻字，与 **VL-1.8 生僻字识别升级**不匹配 | 扩展至 `U+20000-\U000323AF` 及兼容区，并抽为共享常量 |

### 3.6 D 类：重复定义、性能浪费与死代码（6 项）

1. **跨文件复制正则（Single Source of Truth 缺失）**  
   - `YEAR_RE / DOI_RE / JOURNAL_RE / PAGE_RANGE_RE / REF_INDEX_RE / AUTHOR_START_RE`（6 条）在 `text_rules.py` 与 `reference_section.py` 逐字重复。
   - `FLAG_TOKEN_RE / FILE_TOKEN_RE / NUMBER_TOKEN_RE / COMMAND_HEAD_RE / ARG_TOKEN_RE`（5 条）在 `text_rules.py` 与 `soft_hints.py` 逐字重复。
   - `_PROSE_CUE_RE` / `_EN_WORD_RE` 在 `text_rules.py`、`legacy_policy_checks.py`、`relations.py`、`text_features.py` 多处分叉。
   - `^®` / `\langlen` / `\mathscr` / `\circled` 在 `latex_normalizer.py` 与 `inline_math.py` 双写（且 `inline_math.py:293` 在 `L282` 把 `\otimes` 转 `⊗` 之后又新生成 `\otimes`）。
2. **热路径未预编译正则**：`latex_normalizer.py` 59 次 `re.*` 中 56 次未模块级预编译（含 `L78-79`、`L253` 函数内 `re.compile`）；Rust 侧 `paddle_markdown.rs` / `markdown.rs` 每次调用 `Regex::new`（参考上游 `30039e03` 改 `OnceLock`/`LazyLock`）。
3. **函数/分支重复**：[english_residue.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/llm/validation/english_residue.py#L82-L106) `_has_long_english_residue_span` 与 `_long_english_residue_spans` 逻辑完全重复；[reference_section.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/translation/services/policy/reference_section.py#L51) 为不可达死分支；[inline_math.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/layout/inline_content/core/inline_math.py#L22) `TEXT_HEAVY_INLINE_MATH_MIN_TEXT_BLOCKS` 未使用。
4. **确认生产死代码（约 ~2,400 行）**：
   - [body_repair.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/provider_adapters/paddle/body_repair.py)（**502 行**）：仅由 [page_reader.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/provider_adapters/paddle/page_reader.py#L14-L16) 检查 `pruned.model_settings.enable_body_repair` 触发，经全仓检索生产代码无任何写入点（仅单测注入）。
   - `formula_classifier.py:first_formula_cleanup_class`：0 外部调用。
   - 上游在 `1b21420fd` / `bd57a5341` / `c47ac1218` / `f24b3a9bd` 已核实删除的遗留代码（先在本仓逐一确认引用为 0 后删除）：`translation/workflow/legacy/`、`rendering/legacy/`、`rendering/layout/typography_memory/`、`translation/llm/decision_hints.py`、`mineru/{mineru_pipeline,normalize_pipeline,document_v1,ocr_pipeline,mineru_job}.py` 等。

### 3.7 长期规则治理架构建议

借鉴上游 `retainpdf_math/source_repair.py` 的设计哲学，把清洗规则严格分为**三层**，禁止混写：
1. **OCR 源文定点修补层**（恢复被 OCR 损毁的原意，如 `\\mu`→`\mu`、双下标补空底数、`U+FFFD` 文字层恢复）——**保真度只增不减**。
2. **渲染器兼容重写层**（仅处理当前 `mitex`/Typst 明确不支持的命令，如 `\textcircled`→圈字），用数据表登记并在版本升级时复验，**仅在编译失败兜底时启用降级剥离**。
3. **翻译策略与校验守卫层**（单一事实源模块 `text_rules.py` 导出所有共享正则；在 `architecture_checks` 中新增门禁：禁止新增未带真实回归用例编号与反例（防误杀）测试的单文档硬编码补丁）。

---

## 4. 专题三：PaddleOCR-VL-1.8 适配评估与修改方案

### 4.1 PaddleOCR-VL 版本演进与官方核心变化

来源：PaddleOCR `v3.8.0` Release（`2026-12-03`）、[PaddleOCR-VL-1.8 官方指南](https://github.com/PaddlePaddle/PaddleOCR/blob/v3.8.0/docs/version3.x/algorithm/PaddleOCR-VL/PaddleOCR-VL-1.8.md)、[AI Studio VL-1.8 API 文档](https://ai.baidu.com/ai-doc/AISTUDIO/Tmx6zw0xv)、`arXiv:2612.04209`。

| 维度 | PaddleOCR-VL-1.5 | PaddleOCR-VL-1.6（本仓当前默认） | PaddleOCR-VL-1.8（2026-12-03） |
| --- | --- | --- | --- |
| `pipeline_version` | `v1.5` | `v1.6` | `v1.8`（PaddleOCR 3.8.0 默认） |
| 版面分析模型 | `PP-DocLayoutV3` | `PP-DocLayoutV3` | **`PP-DocLayoutV4`**（RT-DETR + HGNetV2，单页版面耗时 **-52%**） |
| 识别模型 | `PaddleOCR-VL-1.5-0.9B` | `PaddleOCR-VL-1.6-0.9B` | `PaddleOCR-VL-1.8-0.9B`（**同网络结构**，重训权重） |
| 版面标签体系 | 25 类 | 25 类 | **沿用相同 25 类与 ID** |
| 几何输出 | 多边形/异形框 | 多边形/异形框 | **直接回归四边形 4 角点**（`quad` / `block_polygon_points`）+ 整页形变 `warp_params` |
| 阅读顺序 | 单关系预测 | 单关系预测 | **D²RO 双关系**（局部接续 + 全局先后） |
| 新增推理参数 | — | — | `useLayoutDeform`（及 4 个阈值）、`layoutSplitFormula` |
| 多页后处理 `restructure_pages` | 基础规则 | 基础规则（`0.515 ms/页`） | **CPU 文档级后处理模型**（`51.28 ms/页`，MPDocBench `82.23 → 87.80`） |
| 基准精度 (OmniDocBench v1.6) | 94.5 (v1.5) | 96.33 | **97.44**（表格 TEDS `+1.80`、阅读顺序编辑距离 `0.127 → 0.113`） |
| 基准精度 (Real5 / Wild) | — | 93.19 / 84.83 | **94.67 / 91.18**（倾斜 `+2.12`、弯曲 `+2.10`、Wild 顺序 `0.1345 → 0.0635`） |
| 长尾与多语种 | — | 古籍/生僻字增强 | 生僻字 **`47.92% → 98.91%`**；原生支持 **8 种少数民族文字**（CMLOCRBench `0.868`） |
| 吞吐（单卡 A100） | — | — | **4.34 pages/s**（vLLM 0.19.0） |

### 4.2 三条官方 API 通路与本仓支持现状

| 官方通路 | URL 与鉴权 | VL-1.8 上线状态（2026-12-08 核验） | 返回 Schema | 本仓现状 |
| --- | --- | --- | --- | --- |
| **1. AI Studio 异步 Jobs API** | `POST https://paddleocr.aistudio-app.com/api/v2/ocr/jobs`<br>`Authorization: bearer <token>` | ⚠️ **待实机探活**：官方 `PaddleOCR/main` `_api_client/models.py`（12-05）枚举仍仅到 `PaddleOCR-VL-1.6` | JSONL → `result.layoutParsingResults[].prunedResult.parsing_res_list` | **唯一已实现路径**（Rust `client.rs` 与 Python `paddle_api.py` 均硬编码拼接 `/api/v2/ocr/jobs`） |
| **2. AI Studio 同步 / 自托管 PaddleX Serving** | `POST https://<id>.aistudio-app.com/layout-parsing` 或 `http://host:8080/layout-parsing`<br>`Authorization: token <token>` | ✅ **已上线**（`Tmx6zw0xv`，2026-12-03 更新；含全部 VL-1.8 新参数） | JSON → `result.layoutParsingResults[].prunedResult.parsing_res_list`（同核心结构！） | **不支持**（`paddle_api_url` 若填 `/layout-parsing` 会被错拼成 `/layout-parsing/api/v2/ocr/jobs`） |
| **3. 百度智能云 OCR 异步接口** | `POST aip.baidubce.com/rest/2.0/brain/online/v2/paddle-vl-parser/task`<br>`access_token` | ✅ **已上线**（2026-12-02/03 更新） | **完全不同**：`pages[].layouts[].position [x,y,w,h]`、`tables[]`、`images[]` | **不支持**（如需接入须建独立 provider/adapter，勿混入 AI Studio 驱动） |

### 4.3 必须与建议的 6 项适配改造

#### 4.3.1 模型注册与单一配置源（先可选，后切默认）

当前 `PaddleOCR-VL-1.6` 散落在 **4 处源码定义**（另有单测与文档）：
- [ocr_providers.json](file:///c:/Users/yusen/Downloads/retain-pdf/backend/config/ocr_providers.json#L43-L84)（且文件内部 `providers.paddle.options.paddle_model` 与顶层 `paddle` 重复写了两遍！）
- [ocr_provider_config.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/foundation/shared/ocr_provider_config.py#L11) (`PADDLE_DEFAULT_MODEL_FALLBACK`)
- [provider_config.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/ocr_provider/provider_config.rs#L11) (`PADDLE_DEFAULT_MODEL_FALLBACK`)
- [providers.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/providers.ts#L7-L54)（前端下拉写死 3 项：`1.6` / `1.5` / `PP-StructureV3`）

**改造方案**：
- 新增规范名 `PaddleOCR-VL-1.8` 及别名 `paddleocr-vl-1.8`、`paddle-ocr-vl-1.8`。
- **Phase 2a（探活前）**：默认模型保持 `PaddleOCR-VL-1.6` 不变，前端下拉新增 `{ value: "PaddleOCR-VL-1.8", label: "PaddleOCR-VL-1.8（新版）" }`，允许用户即时切换与测试。
- **Phase 2b（探活通过后）**：再将 `default` 与 `paddleocr-vl` 别名切至 `PaddleOCR-VL-1.8`；参考上游 `eae86da00` 让 Rust 编译期嵌入 `ocr_providers.json`、前端优先读 `/providers/ocr` 减少多处手抄漂移。

#### 4.3.2 ⚠️ 关键风险：`restructurePages` / `mergeTables` / `relevelTitles` 策略校准

本地 [paddle_api.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/ocr_provider/paddle_api.py#L150-L180) 与 [paddle_payload.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/job_runner/ocr_flow/paddle_payload.rs#L51-L81) **各自重复硬编码**了相同 `optionalPayload`，其中：
```json
"mergeTables": true,
"relevelTitles": true,
"restructurePages": true,
"useSealRecognition": true,
"promptLabel": "ocr"
```
**在 VL-1.8 下的影响**：
- 当页数 ≥2 且 `restructurePages=true`、`mergeTables=true`、`relevelTitles=true` 同时满足时，VL-1.8 会触发 **CPU 文档级后处理模型**：
  1. 后处理延迟从 `0.515 ms/页` 升至 `51.28 ms/页`（~100×）；离线自托管缺少 `PADDLEX_DOC_POSTPROCESS_MODELS` 还会触发下载或回退。
  2. 后处理会合并跨页表格、重写标题级别、衔接跨页段落；**对 RetainPDF 的逐页 `bbox` 叠加翻译而言，若服务端把下一页表体合并进上一页 `block_content` 或删除/清空续表块，会直接引发跨页叠字或漏擦原文**。
- `useSealRecognition: true`：印章默认不翻译且当前映射为 `unknown`，开启识别白白消耗 VLM 算力与延迟（官方默认 `false`）。
- `promptLabel: "ocr"`：官方明确说明仅在 `useLayoutDetection=false` 时生效，属冗余字段。
- `returnMarkdownImages`：默认 `true`；核查阅读器与 MD 导出是否需要，纯叠加翻译/无图需求时可考虑关闭以减小 JSONL 体积。

**改造方案**：
- 抽出一份共享 JSON/模板供 Rust 与 Python 同步生成 `optionalPayload`，消除双写漂移。
- 实机对比 VL-1.8 `restructurePages: false` vs `true` 对 `parsing_res_list` 跨页表格/段落 `block_bbox` 与 `block_content` 的实际改动；若确认破坏逐页映射，则**在叠加渲染主链路默认设为 `restructurePages: false`（至少 `mergeTables: false`）**，保留显式配置覆盖。
- 将 `useSealRecognition` 默认改为 `false`，移除冗余 `promptLabel: "ocr"`。

#### 4.3.3 按版本门控透传 PP-DocLayoutV4 新参数

| 新参数 | 默认值 | 作用与 RetainPDF 适配要点 | 门控策略 |
| --- | --- | --- | --- |
| `useLayoutDeform` | `false` | 使用 `PP-DocLayoutV4` 输出的 `warp_params` 在识别前**矫正送入 VLM 的裁图**（非整页 `useDocUnwarping`）；Real5 倾斜 `+2.12`、弯曲 `+2.10` | **仅 `model` 含 `1.8` 时发送**（防 1.5/1.6 报 400）；需实机验证 `block_bbox` 仍保持原 PDF 坐标系；先作为扫描/倾斜文档可选开关 |
| `layoutDeformConfThresh` / `MinRoll` / `MinShear` / `MinKeystone` | `0.9` / `2.0°` / `2.0°` / `2.0°` | 仅在置信度与形变角达标时触发完整矫正，对干净电子版 PDF 基本零干预 | 仅在用户显式覆盖时传出 |
| `layoutSplitFormula` | 未设（关） | 将行距清晰的多行 `display_formula` 拆成单行再识别（仅 `PP-DocLayoutV4` 有效） | **先默认不传**，实机测试多行公式拆分对 `formula_number` 配对与 Typst 叠加的影响后再定 |
| `layoutShapeMode` | `"auto"` | 官方注明 V4 原生输出四边形，`quad` 零额外转换开销 | 保持 `"auto"`，adapter 兼容 `quad` 与 `polygon_points` |

#### 4.3.4 补齐 4 个未映射 `block_label` 与 V4 几何 trace

1. **[block_labels.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/provider_adapters/paddle/block_labels.py#L4-L45) 补齐映射（同时保留 `source.raw_type`）**：

| 原始 `block_label` | 建议 `type` | 建议 `sub_type` | 建议 `tags` | 默认 `policy.translate` | 理由 |
| --- | --- | --- | --- | :---: | --- |
| `inline_formula` | `formula` | `inline_formula` | `["formula", "inline_formula"]` | `false` | 真实任务已出现；避免当 `unknown` 丢失保护，底本清理时保护原公式 |
| `reference` | `text` | `reference_section` | `["reference_zone", "skip_translation"]` | `false` | 参考文献区域/标题容器，与 `reference_content` 保持一致不翻译 |
| `seal` | `image` | `seal` | `["image", "seal", "skip_translation"]` | `false` | 印章保留原图叠加，不擦除、不翻译 |
| `vertical_text` | `text` | `vertical_text` | `["vertical_text", "skip_translation"]` | `false`（可配置） | VL-1.8 增强竖排古籍与传统蒙古文；当前 Typst 叠加框默认横排，盲目覆盖会破坏版面，先保守跳过并打标签提示 |

2. **[page_trace.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/provider_adapters/paddle/page_trace.py#L6-L80) 与 [trace.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/provider_adapters/paddle/trace.py#L56-L64) 几何兼容**：
   - `raw_polygon` / `layout_det_polygon` 依次读取 `block_polygon_points` → `polygon_points` → `quad`（4 点列表）。
   - `build_page_trace` 透传保存 `layout_det_res.warp_params`（`[roll, conf, shear, kx, ky]`），便于后续诊断倾斜页或决定是否提示开启 `useLayoutDeform`。
   - `build_layout_box_lookup` / `attach_layout_trace` 增加**容差匹配（如 `abs <= 1.0px` 或最高 IoU ≥ 0.98）**兜底，避免 V4 四边形外接框浮点取整后精确 tuple 匹配失败（`layout_det_matched=False`）。
3. **阅读顺序核验**：V4 引入 `D²RO` 显著降低多栏乱序，[block_reader.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/provider_adapters/paddle/block_reader.py#L288-L289) 当前直接使用 `parsing_res_list` 索引作为 `reading_order`（与官方“列表顺序即阅读顺序”一致），额外核查 `block_order` 非空且乱序时记录诊断警告。

#### 4.3.5 可选扩展：支持同步 `/layout-parsing`（自托管 / AI Studio 专属 VL-1.8 端点）

若用户需要**在异步 `/api/v2/ocr/jobs` 上线 VL-1.8 之前**抢先使用，或自托管 `paddlex --serve --pipeline PaddleOCR-VL-1.8` / Docker HPS：
- **方案 A（推荐，轻量）**：当 `paddle_api_url` 路径以 `/layout-parsing` 结尾时，自动切换为同步协议：`POST <url>` + `Authorization: token <token>` + JSON `{ file: base64, fileType: 0, ...optionalPayload }`，直接复用同一套 `layoutParsingResults` 归一化链路；**注意同步接口 HTTP 429 语义为「当日页数额度用完（不可重试）」**，与异步接口 `429=12002 限流（可重试）` 不同！
- **方案 B（零改后端，立即可用）**：借助现有 `local` (`local_command`) OCR provider，提供一段示例 wrapper 脚本调用 `paddleocr doc_parser --pipeline_version v1.8 --use_layout_deform True` 并输出 `layoutParsingResults` JSON。

#### 4.3.6 生僻字与少数民族文字字体边界

- `backend/fonts/` 当前仅内置 `SourceHanSerifSC-Regular.otf`（24.5 MB）与 `SourceHanSerifSC-Bold.otf`（25.5 MB），总计 ~50 MB。
- 8 种少数民族文字在 RetainPDF 中主要作为**待译源语言**（译文为简体中文），**不建议**将 100 MB+ 民文/CJK 扩展字体打入 Windows 安装包导致体积膨胀。
- 仅做两处轻量适配：① `_CJK_CHAR_RE` 扩展涵盖 CJK Ext B–I（`U+20000..323AF`）；② 文档与渲染诊断中注明：保留原文/未译出的生僻字或少数民族文字依赖系统回退字体。

### 4.4 Phase 0 实机探活检查清单（切默认模型前必过）

使用 1 份 2–4 页测试 PDF（含跨页表格、倾斜扫描页、多行行间公式）向 `paddleocr.aistudio-app.com/api/v2/ocr/jobs` 发起最小探活请求：
1. `model="PaddleOCR-VL-1.8"` 是否返回 `code=0` 及有效 `jobId`（若报模型不存在/参数错，则维持默认 `1.6` 仅保留可选或走 `/layout-parsing`）。
2. `optionalPayload` 带 `useLayoutDeform: true` 是否被接受；`prunedResult.layout_det_res` 是否返回 `warp_params` / `quad`。
3. 对比 `useLayoutDeform: false` vs `true` 的 `block_bbox` 坐标，确认叠加框仍对齐原 PDF（无整页旋转/透视偏移）。
4. 对比 `restructurePages: false` vs `true`（`mergeTables: true, relevelTitles: true`）在跨页表格上的 `parsing_res_list` 块数、页归属与耗时。
5. 对比 `layoutSplitFormula: true` vs 未设时多行 `display_formula` 的拆块效果与 `formula_number` 邻接关系。

---

## 5. 分阶段实施路线图、验收与风险控制

### 5.1 实施分期总览

| 阶段 | 目标与包含条目 | 预估改动规模 | 依赖 | 回滚方式 |
| --- | --- | --- | --- | --- |
| **Phase 0**<br>探活与基线冻结 | ① 跑通本地 Python / Frontend / Rust / Desktop 现有测试基线；② 执行 4.4 节 VL-1.8 实机探活（需用户授权使用真 Token）；③ 准备 3–5 份代表性回归样本（双栏论文、扫描倾斜件、含跨页表、目录页、含 `copyright`/URL 正文） | 0 源码改动 | 无 | — |
| **Phase 1**<br>P0 止血与高危规则修复 | U-P0-1 (`response_parsing.py`)、U-P0-2 (`paddle/relations.py` + `_body_flow_start_order`)、U-P0-3 (双键信封 + `12001` 额度 + LLM 401/403/402 熔断 + 零产出归因)、U-P0-4 (`latex_normalizer.py` & `inline_math.py` 全部 A/C 类高危 bug)、U-P0-5 (表题不丢 + 底色框 + 未译计数)、R-G3 (`english_residue.py` URL 漏检)、R-G5 (`reference_section.py`)、R-O13 (`text_rules.py` 误杀)、R-O14 (`formula_classifier.py`)、U-P0-9 (安全边界/取消竞态/持久化) | ~18–25 文件（拆为 3 个小 PR：解析/规则、公式/渲染、Rust/错误码与安全） | Phase 0 | 按小 PR 独立 `git revert` |
| **Phase 2**<br>PaddleOCR-VL-1.8 适配 | 4.3.1 配置/UI 新增可选 `PaddleOCR-VL-1.8`、4.3.2 统一 Rust/Python `optionalPayload` 并校准 `restructurePages` 与 `useSealRecognition`、4.3.3 按版本门控透传 `useLayoutDeform`/`layoutSplitFormula`、4.3.4 补齐 4 个 `block_label` + `quad`/`warp_params` trace + 容差匹配、（可选）4.3.5 `/layout-parsing` 同步端点、4.3.6 `_CJK_CHAR_RE` 扩展 | ~10–14 文件（含 `frontend/dist` 重建） | Phase 0 探活结论 | 配置项默认 `1.6` + 环境变量覆盖即时回退 |
| **Phase 3**<br>上游质量与性能移植 | U-P0-6 (MinerU 原生行/Paddle 两行/1% 越界夹回/`U+FFFD` 恢复)、U-P0-7 (`self_correction.py` + `foreign_script`)、U-P0-8 (PyMuPDF 百倍提速 + 2000 页分片编译)、U-P1-2 (续接增强)、U-P1-3 (公式编号 3 来源)、U-P1-4 (标题原文字号/扫描缩进)、U-P1-5 (链接迁移)、U-P1-6 (`cjk_text.py`)、U-P1-1 (符号表原位替换) | ~20–30 文件（按子系统拆 3–4 个独立 PR） | Phase 1 | 逐 PR 回滚；新增强特性配环境变量开关 |
| **Phase 4**<br>规则收敛与可选扩展 | D 类重复正则收口至 `text_rules.py`、删除确认死代码（`body_repair.py` 等约 2,400 行）、新增单文档补丁门禁；按需实施 U-P1-7 (Paddle 分片上传)、U-P1-8 (术语表 1000 条 + XLSX)、U-P1-9 (体验运维包)；独立 PoC 评估 `rpr_fit` / `translation-agent` / `GLM-OCR` | 视选中项而定 | Phase 1–3 | 死代码清理单独提交，一键回滚 |

### 5.2 各子系统验证命令（Windows PowerShell）

> ⚠️ `cargo test` 必须在 PowerShell / VS Developer PowerShell 中运行，禁止使用 Git Bash（避免 GNU `link.exe` 冲突）。

- **Python 流水线与架构门禁**：
  ```powershell
  python backend/scripts/devtools/check_pipeline_architecture.py
  python backend/scripts/devtools/check_stage_specs_contract.py
  python backend/python-tests/run_python_tests.py
  ```
- **Rust API**：
  ```powershell
  Push-Location backend/rust_api; cargo test; Pop-Location
  ```
- **生产前端（改样式类名或 `providers.ts` 后必须重新 build）**：
  ```powershell
  Push-Location frontend; npm run typecheck; npm test; npm run build; Pop-Location
  ```
- **桌面端主进程**：
  ```powershell
  Push-Location desktop; npm test; Pop-Location
  ```
- **新增专项回归测试要求**：每修复 1 条 A/B/C 类规则，必须成对提供**正例（应触发/应修复）**与**反例（不应误杀）**单测（例如：`\vec{v}` 保留、`a\,b` 保留、`\begin{cases} a\\b \end{cases}` 不变 `\b`、`\frac{\text{lift force}}{\text{drag force}}` 不劈碎、`{"translated_text":"“倾转”：见图"}` 完整保留、`stable` 图注不归表注、189 词含 `copyright` 正文正常翻译、含 `https://` 未译英文段被拦截、`C_{max}` 保持 `math_formula`、4 个新 `block_label` 正确落位）。

### 5.3 主要风险与缓解措施

| 风险 | 概率 | 影响 | 缓解措施 |
| --- | :---: | :---: | --- |
| AI Studio 异步接口暂未上线 `PaddleOCR-VL-1.8` | 中–高 | 直接切默认会导致全量 Paddle 任务 400 | 默认暂留 `1.6`，仅增可选下拉项；实机探活通过后再切默认 |
| VL-1.8 `restructurePages=true` 改变跨页表格/段落块归属 | 中 | 跨页叠加错位或尾表漏擦，且后处理慢 ~100× | 探活期用真实跨页表样本比对 `true/false`；必要时主链路关闭 `mergeTables`/`restructurePages` |
| 收紧 `latex_normalizer.py` / `text_rules.py` 导致既有黄金夹具快照变化 | 高 | 部分依赖旧误杀行为的单测变红 | 逐条核对旧快照：确属旧 bug 产物则更新快照并在 commit 注明前/后对比 |
| 移植 `paddle/relations.py` 表题区分后旧渲染路径漏认 `table_caption` | 中 | 表题不被翻译或底本未擦除 | **U-P0-2 必须与 U-P0-5 同批交付**，补端到端 `table_caption` 回归测试 |
| 目录原位替换（U-P1-10）与本地 `750c604bb` 冲突 | 中 | 目录页码重复或被误擦 | 保留本地 `stream_engine` 修复作为 `reflow` 回退路径；原位替换先以可选 `toc_mode` 灰度 |
| 上游目录结构差异导致机械照搬 import 报错 | 低 | Python import / 架构门禁失败 | 全部移植按本仓 `services.*` 与 `backend/rust_api/src/` 路径重写，并跑两项架构检查 |

---

## 6. 待确认的 5 项决策

在开始写代码前，请确认以下选项：

1. **执行起点**：是否按 **Phase 1 → Phase 2 → Phase 3 → Phase 4** 顺序分批实施，还是优先把 **Phase 2（PaddleOCR-VL-1.8 可选接入 + 4 标签补齐）** 与 Phase 1 合并先发一版？
2. **VL-1.8 实机探活**：是否允许使用本机/您提供的 AI Studio Token 对 `paddleocr.aistudio-app.com/api/v2/ocr/jobs` 发起 1 次最小 PDF 探活（核验 `PaddleOCR-VL-1.8`、`useLayoutDeform`、`restructurePages`）？
3. **同步 `/layout-parsing` 端点**：您是否使用 AI Studio 专属同步端点或自托管 PaddleX/vLLM 服务？若仅用公共异步接口，可暂缓 4.3.5 节改造以保持最小改动面。
4. **P1 重点取舍**：在 P1 清单中，**论文符号表原位替换（U-P1-1）**、**Paddle 大文件分片上传（U-P1-7）**、**目录页原位替换（U-P1-10）** 哪些纳入本期，哪些延后？
5. **方案文档落盘位置**：当前文档保存在 Antigravity 对话产物目录（仓库保持干净）。是否需要同步一份到仓库 `doc/` 目录下纳入版本控制？


---

## 7. 已确认执行决策与 Phase 0 基线记录（2026-12-08）

### 7.1 已确认决策
1. **推进顺序**：严格按 **Phase 1 → Phase 2 → Phase 3 → Phase 4 → P2（Phase 5）** 串行分批推进，每批独立验收通过后再开下一批。
2. **VL-1.8 探活与同步端点**：暂不发起真 Token 实机探活、暂缓同步 `/layout-parsing` 端点；Phase 2 先执行 **Phase 2a**（默认保留 `PaddleOCR-VL-1.6`，新增 `PaddleOCR-VL-1.8` 可选模型与门控参数）。
3. **纳入范围**：
   - Phase 1（P0 止血与高危规则修复）全量；
   - Phase 2a（VL-1.8 轻量适配）全量；
   - Phase 3 & Phase 4：**全部 P1 项（U-P1-1 ~ U-P1-10）** + D 类规则收敛与死代码清理；
   - P2 架构级扩展（Phase 5，逐项独立设计与分批验收）：`rpr_fit` JS 排版引擎、`translation-agent` / `table-agent` / `toc-agent`、扫描件公式编号 `rapidocr` 截图小模型（`1153407f0`）、字体/Typst 按需下载（`e17f4f7a6`）。（`GLM-OCR` 不纳入本期。）
4. **Git 与文档纪律**：基于 `main`（`b384968c2`）在本地分支 `feat/upstream-audit-vl18-plan` 上推进，每批验收通过后本地 `git commit`，**严禁自行 `git push`**；方案文档同步归档于本路径 `doc/plans/2026-12-08-retain-pdf-audit-and-vl18-plan.md`。

### 7.2 Phase 0 只读测试基线（`b384968c2`）
- **Python 架构/契约门禁**：`check_pipeline_architecture.py` exit 0；`check_stage_specs_contract.py` exit 0。
- **Python 单测**（`run_python_tests.py`）：`1082 passed, 19 failed, 1 skipped`（40.37s；既有失败含 Windows 缺 `signal.SIGALRM`、`test_local_command_ocr_driver.py` ×5、`test_provider_pipeline_entry.py` ×3、本地环境默认值与旧快照差异）。
- **Rust API**（`cargo test`）：`320 passed, 5 failed`（1.93s；4 项受 `python3` Windows Store 别名影响，1 项 `ai_proxy_returns_bad_gateway_when_upstream_is_down` 受本机 `HTTP_PROXY` 返回 400）。
- **Desktop**（`npm test`）：`27 passed, 0 failed`（74ms）。
- **Frontend**：缺少 `frontend/node_modules`（待涉及前端验收时按 `package-lock.json` 执行 `npm ci`）。
