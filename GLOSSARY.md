> Status: Canonical | Scope: RetainPDF 跨层统一领域词汇表（纯概念定义，零实现细节） | Code Truth: `backend/rust_api/src/models/`

# RetainPDF 领域词汇表

本文件定义 RetainPDF 在 Rust API、Python 流水线、前端 SPA、桌面端与 MCP 之间共享的核心领域概念，消除同物异名与跨层歧义。本文只定义概念本身，不包含接口字段细节或实现方案。

## 任务与图书馆实体

**Job（任务）**：
一次具体的异步处理执行记录（如整书翻译、OCR-only 或阶段重试），拥有独立状态机、事件流与产物目录。
_Avoid_: Task（在泛指后端任务时）、Process

**Document（文档）**：
图书馆中归属某一源 PDF 的长期持久化实体，可关联零个或多个翻译 Job、收藏摘录与合集。
_Avoid_: File、Record

**Source-only Document（仅源文件文档）**：
已导入图书馆但尚未执行翻译 Job 的 Document，仍支持阅读原 PDF 与创建服务端收藏。
_Avoid_: Unprocessed Book

**Book（书籍视图）**：
面向书架与阅读器展示的 Document/Job 投影视图，聚合封面、缩略图、最新译文与可用操作。
_Avoid_: Card Item

## 状态、阶段与事件通道

**`stage`（后端执行阶段）**：
后端流水线内部当前所处的物理执行阶段标识，用于服务端编排与排障记录。
_Avoid_: Display Status

**`display_stage`（前端主展示阶段）**：
经 Rust 侧规范化后的稳定前端主状态枚举，是客户端渲染进度条与阶段文案的唯一主判断依据。
_Avoid_: Raw Stage、Message Regex

**`substage`（子阶段）**：
隶属于当前 `display_stage` 之下的细粒度进度标识，用于展示阶段内细分动作。
_Avoid_: Sub-status

**`lane`（事件通道）**：
任务事件流的轨道分类：`main` 表示决定任务主进度的主线事件，`background` 表示预热、缓存或预处理等辅助事件。
_Avoid_: Event Type、Log Level

## 流水线与中间表示

**Stage Spec（阶段规格）**：
Rust API 写出并交由 Python Worker 消费的只读阶段输入契约文件（涵盖 `provider.stage.v1`、`normalize.stage.v1`、`translate.stage.v1`、`render.stage.v1`、`book.stage.v1`）。
_Avoid_: CLI Flags、Worker Config

**Normalized Document（`document.v1`）**：
经 OCR Provider 适配器归一化后的跨引擎统一版面中间表示，是翻译与渲染主链唯一合法的 OCR 输入。
_Avoid_: Layout JSON、OCR Output

**`policy.translate`（块级翻译策略）**：
`document.v1` 中由归一化层判定的块级翻译准入布尔契约，是下游翻译链决定某版面块是否进入翻译的唯一权威入口，取代基于原始块类型或标签的反推。
_Avoid_: Block Type Heuristic、Translatable Flag

**Translation Manifest（翻译清单）**：
翻译阶段产出的正式索引契约，声明各页译文产物及其元数据，是渲染阶段消费译文的唯一合法入口（取代直接扫描散落页文件）。
_Avoid_: Page JSON Scan、Translation Output Dir

**Provider Raw Artifact（Provider 原始产物）**：
外部 OCR 服务（如 PaddleOCR、MinerU）返回的未经归一化文件，仅限适配器层、排错与回溯消费。
_Avoid_: Normalized Output

**Artifact 四层边界**：
从上游到客户端的四级产物隔离层次：Provider Raw → Normalized → Published Artifact → Download API，各层禁止跨级读取下层私有结构。
_Avoid_: Output Files

**`fast-queue` / `slow-queue`（快慢翻译队列）**：
翻译阶段按耗时特征划分的并发调度轨道：`fast-queue` 承载常规合批与短单条批次并支持内部空闲窃取以维持吞吐；`slow-queue` 隔离长耗时批次以防阻塞主进度。
_Avoid_: Priority Queue、Retry Queue

## 源清理与排版渲染

**`source/cleanup`（页内遮盖与红线清理）**：
基于页面对象的原文遮盖、背景填充与视觉清理阶段，用于不适合精确内容流删字的页面或兜底覆盖。
_Avoid_: Physical Strip

**`source_cleanup`（内容流物理删字）**：
在叠加译文前直接改写可编辑 PDF 内容流以物理移除正文文本操作符的预处理阶段，同时保护公式区域不被删除。
_Avoid_: Visual Cover、Redaction

**Render Engine（排版引擎）**：
将译文排版为叠加层 PDF 的底层引擎选择，当前支持 `typst`（默认）与 `rpr_fit`（需能力探针就绪）。
_Avoid_: Render Mode

**Render Mode（渲染模式）**：
控制源页面与译文叠加合成路径的策略选择（`auto`、`overlay`、`typst`、`typst_visual`、`dual`）。
_Avoid_: Render Engine

## 重试、能力与词表

**Rerun（彻底重跑）**：
基于原始上传文件新建独立 Job，绕过 OCR 与翻译单元缓存重新执行全链路，保留旧 Job 产物作为历史。
_Avoid_: Retry、Re-render

**Retry Stage（阶段重试 / 原地重渲染）**：
从指定阶段恢复或带参数覆写重跑；渲染阶段原地重渲染复用原 Job 与已有译文，只替换渲染产物。
_Avoid_: Rerun

**Capabilities（运行能力探针）**：
服务端按当前环境实时返回的只读环境声明，汇总引擎与识别扩展可用性（如 `rpr_fit`、`scan_ocr`）、脱敏凭证就绪状态与 Provider 生效限额，不触发下载、安装或泄露密钥。
_Avoid_: Runtime Assets、Health Check

**Runtime Assets（运行资产）**：
流水线运行所需的外部可验证离线依赖，分为核心资产（字体与 Typst 二进制）与按需安装的可选资产（`rpr_fit` 精准排版引擎、`scan_ocr` 扫描件公式编号识别），其就绪状态可只读查询，仅在显式授权策略下下载补齐。
_Avoid_: Capabilities、Bundled Resource

**`credential_ref`（凭证引用）**：
跨控制面、持久化记录与 Stage Spec 传递的白名单凭证间接标识符，用于在运行边界按受控环境解析真实密钥，使数据库与阶段文件不落盘明文密钥并拒绝桌面密文误传。
_Avoid_: API Key、Plaintext Token、Encrypted Ciphertext

**Glossary（领域词汇表 vs 翻译术语表）**：
在仓库治理语境下指根目录 `GLOSSARY.md`（软件架构与跨层统一概念）；在产品功能语境下指翻译术语表（用户自定义或 `resources/glossaries/` 内置的英汉固定译法与保留词，接口路径 `/api/v1/glossaries`）。
_Avoid_: 在不加限定时混称两者为“词表”
