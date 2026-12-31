> Status: Archived (Implemented — PQ-1 PaperQuay v0.14.3 已推送发版；RetainPDF Lite B0–B6 全栈实施并通过本地交叉验证) | Canonical: `doc/README.md`

# RetainPDF 全栈审阅与优化实施方案

> **执行与验收摘要（2027-01-01）**：
> - **`PQ-1`（PaperQuay `v0.14.3`）已交付并触发 Release**：在 `C:\dev\PaperQuay` 完成 `RetainPDF Lite` 自动发现/拉起、5 项独立修复（含桌面重译 `TRANSLATION_CONFLICT`、正文流超时、原子 PDF 头校验、取消竞态与阶段动作绑定）及 3 处文档/MCP schema 同步；`lint`、`build`（7 套 `tsconfig` + `vite build`）、`version:check`、`mcp:bundle`、`mcp-doctor --ci`（10/10）、`release:preflight` 与 RetainPDF/附件测试（**132/132**）全绿；已提交 `71d0b0a` 推送 `origin/main` 并打标签 **`v0.14.3`** 触发 GitHub Actions 发布。
> - **RetainPDF 双轨保护与 `RetainPDF Lite` 全栈落地（`B0–B6`）**：已建 `legacy/v5.2-full` 分支冻结 `v5.2.0`（`85a1dd0ef`）；5 路并行实施完成 Rust API（`cargo test` **502/502**、`check_architecture.py` 通过）、Python/渲染流水线（**337 passed**、`table-agent` **30/30**、`toc-agent` **63/63**、`translation-agent` **151/151**、`rendering-engine` **2/2**、`check_pipeline_architecture.py` 与 `sync_python_requirements.py --check` 通过）、MCP 与 Skills（Python **21/21**、Node **9/9**、42/42 对齐、`server.cjs` 171.1 KB、3 套 Lite Skills `install_skills.py --verify` 通过）、Frontend（`typecheck`、`build`、**892/892** 通过）、Desktop/Docker/双轨 Release（**50/50**、`verify-frontend-sync` `APP_VERSION=1.0.0` 通过、`check_docs_health.py` 通过）。
> - **待后续说明**：Frontend 视觉基线（`frontend/tests/visual/baseline/`）保留了 Classic 的部分旧截图，按需在有头/无头 Chromium 环境下刷新 Lite 视觉快照；Linux Docker 镜像与 Windows 实机安装包升级在 CI/发布机进一步实跑验证。

**实施归档 · 2026-12-29（2027-01-01 完成 PQ-1 & RetainPDF Lite B0–B6 实施） · 基线 RetainPDF v5.2.0 → lite-v1.0.0 / PaperQuay v0.14.3**

建议把新迭代的产品边界收回到 **PDF 导入、OCR、翻译、排版、质量检查、重试和交付**，将长期文献管理、跨文献检索、摘录整理和研究问答交给 PaperQuay。为保护已在使用内置知识库与问答的老用户，**已确定采用「同仓双轨 + 独立身份发行（`RetainPDF Lite`）」方案**：带知识库与问答的旧版 **`RetainPDF`（Classic `v5.2.x`）** 继续保留为仓库 `Latest`，老用户应用内检查更新**绝不会**被推送到精简版；纯翻译新版以独立应用身份（`RetainPDF Lite`、`appId: com.wxyhgk.retainpdf.lite`、独立 `userData`、独立安装包 `RetainPDF-Lite-Windows-*-Setup.exe`、`lite-v*` 标签与 `make_latest: "false"`）同仓发布，用户须主动下载专有安装包，且与老版支持同机并存、零数据覆盖。

**在此双轨隔离前提下，原“原地拆除旧库”的迁移与停写风险大幅下降，但精简版代码内部仍须干净解耦文档/作业/文件所有权。** 现版正常上传会建立 `document`，正常建单关联它，成功完成后还会维护活动译本和全文索引；旧的“删除文档”操作会连带清理作业与文件，直接粗暴删表或删 `*-agent` 子包仍会破坏普通翻译链路。**PaperQuay 10 条桌面 HTTP 协议的必改项仍为 0**；为让 PaperQuay 免配置自动发现/拉起独立安装的 `RetainPDF Lite`，并顺带收口 §3.3 的 5 项独立修复（含桌面重译 `TRANSLATION_CONFLICT`），计划在 PaperQuay 侧安排一次配套小版本迭代（计划 `v0.14.3`，待指令后实施并发布 Release）。外部 Agent 的回挂示例也需在 RetainPDF Skill 中补齐预览与语言契约。[上传写入](../../backend/rust_api/src/services/jobs/creation/upload.rs#L102) · [完成时回填](../../backend/rust_api/src/job_runner/lifecycle.rs#L138) · [现有删除链](../../backend/rust_api/src/services/library/documents.rs#L138) · [现有联动指引](../../skills/retainpdf-translate/references/integrations.md#L23)

### 建议先排入的工作

| 顺序 | 用户会看到的变化 | 列入首批的原因 |
| --- | --- | --- |
| 1 | 选页导出的左右 PDF 能逐页对上，公式的矩阵行和占位符可完整往返 | 合成文件和短文本已经复现静默错页、改写公式。仅检查“PDF 能打开”会放行错误成果 |
| 2 | 大书按允许的块大小送入 Paddle。MCP 批量翻译只选中指定目录中的文件 | 11 页书在实际 Rust 传输边界以 11 页整份到达。Node 端的递归模式会把相邻目录的 PDF 一起选中 |
| 3 | 任务的取消、恢复、分页与下载结果可信，单次“停用术语表”保住选页 | 这些控制流直接影响处理范围、是否再次付出计算成本，以及是否能拿回前一版译文 |
| 4 | 关闭馆藏问答仍可翻译、重渲染、挂回 PaperQuay。历史资料可以核对和导出 | 先冻结两端的调用契约，再迁出用户手工内容，可以把产品精简和数据处置分开实施 |
| 5 | Linux 能从干净源码构建，Windows 安装升级能验证真实交付 | Linux builder 少了两份编译期资源。桌面源码测试不能代替安装包升级验证 |

**快速定位**　[知识库退役与数据导出](#retirement) · [PaperQuay 契约和必改条件](#paperquay) · [流水线与成品正确性](#core) · [UI、Agent 与 Skills](#ux-agent) · [正则规则](#rules) · [平台交付](#delivery) · [分批排期和作者决策](#rollout) · [本次验证](#verification)

## 1. 基线、功能与依赖

| 对象 | 固定版本及使用方法 |
| --- | --- |
| RetainPDF | Windows 本地 `Downloads/retain-pdf`，`main`，精确标签 `v5.2.0`，提交 `85a1dd0ef3866590328e277318ddf771467f855d`。从生产入口追到数据写入、消费者和测试。`frontend/studio.html` 是独立入口，正式首页、详情和阅读器取 `frontend/` 的生产构建 |
| PaperQuay | `C:\dev\PaperQuay`，已由初稿基线 `fd723c58f0eab21a28fd5148b9eb7c73c490beb6`（`0.13.2`）/ `ef9b66fd0aa1e6ab9dcab2fb9b1ebd5f3bfc21fa`（`0.13.3`）推进至 `0586a51b589c7f9fbf4d09b26c3d70d6b2ed19d2`（`v0.14.2`）。本轮已重新核查 `v0.13.4–v0.14.2` 在 `electron/`、`src/`、`bin/`、`skills/`、`docs/`、`tests/` 的增量变更：新增译版默认语言 `zh-CN`、替换继承与 `(language, variant)` 唯一性检查；桌面回写接入 `expectedUpdatedAt` 乐观锁与附件可用性缓存失效；阅读器后台刷新保护 RetainPDF 译版阅读态不被切回原文；外部接口扩至 105 工具 MCP + 统一 `pq` CLI + 可选自主并行写（ADR-0006 修订）+ `PAPERQUAY_MCP_PROFILE=full|core`。RetainPDF 侧 10 条桌面 HTTP 契约与 IPC 均无变化，桌面翻译集成必改项仍为 0 |
| 调研分工 | 12 个审阅专题，最多 6 个子代理同时工作。覆盖 PaperQuay 直接消费者、Rust API、知识库拆除、OCR、翻译、渲染、正则、首页与设置、阅读器、MCP/Skills、平台交付、PaperQuay 历史数据接收。主审负责交叉核对、合成样本、跨仓联调与回归 |
| 证据口径 | “实测”给出本次输入与观察结果。“源码”表示已定位实现与消费者，故障频率仍需测量。“验收目标”和人日是实施建议。生产服务、实际模型账单、安装版升级和用户旧库规模均未测量 |

| 正常入口 | 当前职责与数据边界 | 本轮优化去向 |
| --- | --- | --- |
| 浏览器 / Electron 上传 | 正式上传以 PDF 为入口，扫描件和图片型 PDF 适用。返回 `upload_id`，相同内容可关联同一文档。现有 `source_url` 是远程来源，独立图片、EPUB、任意网页导入需单独设计 | 独立桌面保留选页、语言、术语和作业历史。删除“仅加入馆藏”的新建入口后，旧的 source-only 文档仍能取回或复译 |
| Rust 完整 API / 简版 API | 前者负责作业、阶段、诊断和下载，后者接受简化 multipart 提交。SQLite 存状态，磁盘存 job 目录及发布产物。持久化、作业生命周期与文件所有权是拆除知识库的交界面 | 维持现有外部 HTTP。任务执行与文档索引用独立的成功条件，身份、调度及文件发布由作业层负责 |
| OCR → 翻译 → 渲染 | MinerU、Paddle、配置的 Local OCR 经适配器进入 `ocr/normalized/document.v1.json`。Rust 生成阶段 spec，Python 编排翻译与渲染。`policy.translate` 管新文档的翻译资格。旧数据缺字段时有兼容推断，算法块另受保护。渲染使用译文清单和源 PDF | 延续 `document.v1`、`translation-manifest.json`、页/块 ID、坐标、资源索引及可重放的阶段输入。提供商原始 JSON 只在适配、排错和追溯处消费 |
| 翻译 Agent / 排版引擎 | `translation-agent`、`table-agent`、`toc-agent` 参与翻译策略、表格修复和目录复用。Typst 与 `rpr_fit` 生产译版。根据选页、模式、字体或运行资产情况走既有分派和回退 | 保留引擎选择、术语、翻译缓存/记忆、诊断、单块重放和阶段重试。把“翻译质量检查”与“对文献提问”在设置和说明中分别命名 |
| 预览 / 产物 / Agent 交付 | 默认 reader 使用 react-pdf。首页软打开、独立阅读链接和 legacy 入口共存。外部 Agent 通过 Python 或桌面 Node MCP 使用作业。PaperQuay 桌面端直接使用 HTTP | 保留原译对照、选页映射、Markdown、区域、下载和回退。长期研究笔记与问答归 PaperQuay，历史数据迁出见第 2 节 |

可定位各交界面的正式入口。[前端构建](../../frontend/scripts/build-js-bundle.mjs#L55) · [工作流请求](../../frontend/src/js/features/workflow/payload.ts#L105) · [阶段契约](../../backend/rust_api/STAGE_EXECUTION_CONTRACT.md) · [归一化](../../backend/scripts/services/document_schema/normalize_pipeline.py#L96) · [旧块策略](../../backend/scripts/services/translation/core/ocr/json_extractor.py#L569) · [产物四层边界](../../backend/rust_api/BOUNDARIES.md)

**历史方案复核。** v5.1 已把扫描页修补接入实际清理路径。当前主线还包含快队列工作量分配和原地重渲染时的上一版 PDF 备份。v5.2 已交付两种 MCP 实现、桌面打包入口和四项技能。当前待解决的是选页配对、尾部断点、同代版面恢复、批量文件选择及工具行为一致性。旧计划里的历史通过数、预计节省的 Token 或实验目录体积不作本次测量。[12 月 21 日归档](./2026-12-21-comprehensive-audit-and-optimization-plan.md) · [12 月 22 日 MCP 方案](./2026-12-22-mcp-and-skills-full-access-plan.md) · [v5.2 交付记录](../../CHANGELOG.md#L11)

<a id="retirement"></a>

## 2. 双轨独立发行与内置知识库/问答退出方案

### 2.0 同仓双轨与独立身份发行策略（已确认，零误伤老用户）

为不影响已在使用内置知识库与问答功能的 `v5.2.x` 老用户，精简版不原地覆盖老版本，而是作为**独立发行版本 `RetainPDF Lite`** 在同一仓库并行提供，强制满足“不强制更新、不可从老版直接更新过来、必须专门下载安装包、明确标注新旧两版并提供老版下载”四项要求：

1. **更新通道物理隔离（无需改动老版代码）**：
   - 现版 `v5.2.0` 的检查更新逻辑仅轮询 GitHub `/releases/latest`（且无静默自动下载安装）。[更新检查](../../frontend/src/js/features/app-update/github-release.ts#L3)
   - 老版含知识库/问答轨道（`v5.2.x`，冻结于 `legacy/v5.2-full` 分支）永久保持为仓库的 **`Latest`（`make_latest: true`）**，老用户在应用内检查更新永远只看到 `v5.2.x`，**绝不会**被推送到精简版。
   - 纯翻译独立版采用独立标签前缀（`lite-v*`，如 `lite-v1.0.0`），在 [发布工作流](../../.github/workflows/release-desktop.yml#L204) 的 `softprops/action-gh-release@v2` 中对 `lite-v*` 固定设置 `make_latest: "false"`（仍为正式 Release，非 Pre-release）。
   - `RetainPDF Lite` 自身的 [github-release.ts](../../frontend/src/js/features/app-update/github-release.ts#L3) 改为查询 `/releases` 并只匹配 `lite-v*` 前缀——两条轨道互不串台。
2. **Windows 安装身份与数据目录完全隔离（支持双版同机共存）**：

| 标识项 | 老版 Classic（含知识库与问答） | 新版 Lite（纯翻译独立版） |
| --- | --- | --- |
| 显示名称 / 窗口标题 | `RetainPDF`（文档标注 Classic `v5.2.x`） | `RetainPDF Lite` |
| `desktop/package.json` `build.appId` | `com.wxyhgk.retainpdf` | `com.wxyhgk.retainpdf.lite` |
| `desktop/package.json` `name` / Electron `userData` | `retain-pdf-desktop`（`%APPDATA%\retain-pdf-desktop`） | `retain-pdf-lite-desktop`（`%APPDATA%\retain-pdf-lite-desktop`） |
| Windows 安装包文件名 | `RetainPDF-Windows-5.2.0-Setup.exe` | `RetainPDF-Lite-Windows-${version}-Setup.exe` |
| 便携包文件名（如提供） | `RetainPDF-Windows-5.2.0.exe` | `RetainPDF-Lite-Windows-${version}.exe` |
| 程序目录 / 卸载项 / SQLite 与旧资料 | 原封不动，零触碰 | 完全独立目录与开始菜单入口 |

3. **四处明确标注与双版本安装包并列展示**：
   - **README 顶部双版本选择表**：首屏并排展示 `RetainPDF Lite（纯翻译精简版｜持续更新）` 与 `RetainPDF Classic v5.2.0（完整版：含内置知识库与 AI 问答｜维护版）`，说明适用场景、数据隔离与双版直达下载链接。
   - **`lite-v*` 每次 Release 标题与正文**：标题明确标注 `RetainPDF Lite vX.Y.Z（纯翻译精简版｜不含知识库与 AI 问答）`，正文顶部固定提示框声明本版不覆盖老版 `RetainPDF v5.2.0` 并附老版 `RetainPDF-Windows-5.2.0-Setup.exe` 直达下载链接。
   - **老版 `v5.2.0` Release 正文顶栏**：补充 2 行非强制提示，告知可安心继续使用含知识库/问答的 `v5.2.0`，如需纯翻译精简版可另行下载独立安装的 `RetainPDF Lite`。
   - **应用内视觉区分**：`RetainPDF Lite` 窗口标题、关于页和设置页统一展示 `RetainPDF Lite`，便于双版并存时一眼区分。
4. **对原数据退库范围的简化**：由于 `RetainPDF Lite` 使用全新的独立 `userData` 目录、绝不触碰老版 `%APPDATA%\retain-pdf-desktop`，**不再需要冒原地破坏旧库的风险**；§2.3 的清点与导出包定位为面向老版 `v5.2.x` 用户按需迁入 PaperQuay 的独立可选工具，不再阻塞 `RetainPDF Lite` 首发。

### 2.1 哪些可以退出，哪些需要新的归属

目前的跨文档检索底座是 SQLite 的 `blocks_fts`（FTS5 trigram）。问答服务调用全文搜索、文档列表、读取块和收藏搜索等工具。消息、引用及工具调用轨迹回写 Rust。主页问答、现代 reader 的问答及其本地 Markdown 检索回退、旧 reader 聊天属于三个要分别验证的入口。关闭旧 `reader/ai/chat` 仍会留下现代问答。未找到需要迁移到 PaperQuay 的独立向量库或知识图谱存储。[表与索引](../../backend/rust_api/src/db/schema.rs#L63) · [问答工具](../../backend/ai_service/retainpdf_ai/tools.py#L95) · [阅读器请求及回退](../../frontend/src/pages/reader/components/react-pdf/assistant/use-reader-ask-runtime.ts#L721)

| 对象 | 建议的最终归属 | 切换时必须处理 |
| --- | --- | --- |
| 首页 AI 问答、阅读器提问与生成、搜索书库、合集和研究收藏 | 新业务由 PaperQuay 承接。RetainPDF 首页聚焦上传与任务，阅读器聚焦校对与导出 | 同时关闭首页、现代及旧阅读器的写入口、快捷操作、会话自动恢复和本地生成回退。移除四个首页页签后将旧返回状态映射到任务历史，保留旧引用的定位入口 |
| `POST /api/v1/ai/ask`、`/ai/conversations…`、旧 `/jobs/{id}/reader/ai/chat`、`/search`、`/collections…`、`/favorites…` 及相关图片资产 | 写接口退役。作者资料和附件在兼容期可只读访问或导出 | 给已发布的调用者明确的能力状态和机器可读退役原因。旧问答不再触发模型费用。会话阅读和归档最后退出。可重建的全文索引可以先停写。[Rust 路由](../../backend/rust_api/src/app/router.rs#L116) |
| `uploads`、`documents` 的内容身份、`jobs` 到上传/文档的关系、`active_job_id`、源 PDF | 保留作业及源文件的最小目录，负责去重、定位和复译。馆藏分类、标签、书架投影可从源目录剥离 | 先把源文件取回与复译迁到独立服务，再处理面向馆藏的写操作。`/documents/{id}/source.pdf`、`/documents/{id}/translate` 和既有 MCP `document_id` 调用继续委托原任务服务。早期保留 `documents` 表代价最低。[文档身份与关联](../../backend/rust_api/src/db/documents.rs#L177) · [文档复译](../../backend/rust_api/src/services/library/translate.rs) |
| `blocks_fts`、`collections`、`collection_documents`、`document_tags`、人工整理字段 | FTS 属于可重建索引。合集成员、层级、标签、题录和阅读状态属于用户资料 | 拆开 `update_document_after_job` 的作业关联、活动译本选择和 FTS 重建。先用测试证明 FTS 关闭时仍可上传、去重、复译、恢复、下载。旧文档删除处理会枚举作业并移除文件，不能用作产品退役或批量迁移命令 |
| `favorites`、`assets`、`ai_conversations`、`ai_messages` 和客户端存储 | 原样归档。选择性迁入 PaperQuay。收藏的截图是实际文件，会话可能有多个分支 | 保存截图字节、框坐标、引文、侧别、页、`block_id`、字符范围、会话 `head_id`、消息 `parent_id/seq`、引用与轨迹。浏览器各 origin 与 Electron profile 的本地记录要从相应客户端导出。[图片保存位置](../../backend/rust_api/src/services/library/assets.rs#L31) · [消息树迁移](../../backend/rust_api/src/db/schema.rs#L104) |
| 译品预览、页/块区域、下载、单文档 Markdown、质检记录、术语表、重渲染 | RetainPDF 作业及交付能力 | 保留 `reader/regions`、所需 `reader/metadata`、作业 Markdown/图片/预览和 PDF。复用其数据支持错译、漏块、公式排版核对。术语库、翻译记忆与表格/目录 Agent 继续消费当前翻译配置 |
| `backend/ai_service`、桌面与容器的问答子进程及模型设置 | 最后退出问答专用进程和依赖。翻译 LLM 客户端与失败诊断另行管理 | 先分离 `RETAIN_AI_*`、共享翻译模型回退及外部 MCP 配置的实际消费者。翻译密钥引用、`supports_desktop_credential_ref`、渲染能力和完整 API 健康语义继续工作。`maybe_attach_ai_failure_diagnosis` 仅在特定失败路径调用独立脚本，可单独配置。[失败诊断](../../backend/rust_api/src/job_runner/process_runner/failure_ai_diagnosis.rs#L46) · [能力汇总](../../backend/rust_api/src/services/capabilities.rs#L91) |

### 2.2 三个会造成数据遗漏的交界面

- **仅入库的原文依赖馆藏记录获得保留。** 过期上传若没有 job 引用，也没有同内容的 document，就会进入孤儿清理。启动时还会反向清理无上传、无收藏的文档。先建立源文件的持有关系或归档凭据，再切换清理条件。用已过期的 source-only 上传跑一轮清扫并重启两次，要求原文仍可读取，真正的临时孤儿仍可回收。[上传保留条件](../../backend/rust_api/src/db/retention.rs#L90) · [启动清理](../../backend/rust_api/src/db/documents.rs#L569)
- **会话详情一次最多返回 2,000 条。** 隔离库注入 2,001 条含分支消息，把末条设为 head，真实 HTTP 返回 2,000 条且没有 head 对应消息。现有 job ZIP 也只打包作业产物。完整迁移需要专用分页导出或一致性快照，覆盖 2,001 条消息、末条为当前 head、同 parent 下有兄弟分支的会话，同时读取各客户端的本地历史。验收以消息 ID 集合、顺序、分支头、引用及截图文件逐项回读为准。[会话读取上限](../../backend/rust_api/src/services/library/conversations.rs#L48) · [作业打包](../../backend/rust_api/src/services/artifacts/bundle.rs#L17)
- **索引与展示有多个入口。** `Db::init` 的启动回填、提交与重试时的活动记录、终态建索引、删除后的活动任务调和须一并梳理。普通任务详情还复用 `book_projection::build_artifacts_display`，先让作业产物层拥有它，再删除书架投影。让两个 job 对应同一文档，删掉后一笔时，兼容期的引用应能打开仍存在的块。[库初始化](../../backend/rust_api/src/db.rs#L220) · [任务详情投影](../../backend/rust_api/src/services/jobs/presentation/detail_projection.rs#L107)

### 2.3 旧数据迁移、可重复执行与回退

1. **先给旧版生成清点清单。** 记录文档数、仅原文数、上传数、作业数、可读取的源/译/对照文件、收藏与截图、每个合集的成员数、会话和消息树。本地数据包括 `retainpdf.reader.notes.v1:job:…`、`…:doc:…`、旧 `retainpdf.reader.favorites.<jobId>`、本地会话和分支。只在升级时针对用户选定的数据根和应用自身存储执行。固定基线上的 `PRAGMA user_version` 迁移阶梯含 v1–v4，v4 还建了幂等与派生关系表，不能整体倒退到较小版本。[现代笔记键](../../frontend/src/pages/reader/annotations/types.ts#L20) · [旧摘录键](../../frontend/src/js/reader/favorites-storage.ts#L1) · [迁移阶梯](../../backend/rust_api/src/db/schema.rs#L113)
2. **导出可独立阅读、可校验的包。** 建议包含版本与来源清单、JSONL 全保真记录、供人阅读的 Markdown、PDF/截图等二进制文件。清单保存相对路径、内容摘要、大小、源文档/作业 ID、原译页映射及下标约定。原文、标准译版和双栏译版分别标记。FTS 可从正文重建。用户笔记、分支消息和截图要逐项核对。使用 SQLite 一致性备份或停写快照，连同文件及客户端导出核验。导出遇缺件时列明缺件，允许续导。保留原数据至核对完成。
3. **按 PaperQuay 已有入口选择性导入。** 源 PDF 可用 `import_pdfs(copy)`，用返回的 `paperId/existingPaperId` 建立对应关系；注意 `import_pdfs` 仅入库不自动解析/建索，迁入后可按需经 PaperQuay `v0.14.0+` 新增的无头 `index_papers`（`indexMode="auto"` 或零费用 `"lexical"`）/ `pq index run` 补齐索引。相同 DOI 或同标题但内容不同的条目进冲突清单（可用 `find_duplicate_papers` 复核），不能自动当成同一版本。译版按第 3 节的预览协议附加，所得标准及双栏附件各有 ID。摘录与标注方面，除 `create_note`（`pageKind=excerpt`）外，PaperQuay `v0.14.0` 已开放经 `noteStore` 的 `manage_annotations`（`highlight`/`area`，支持 `pdfLocation` 页码/bbox/摘录）与 `manage_pdf_bookmarks`（页签），有可验证的页、坐标与引文时可分别写入标注、锚点或书签；页码或坐标不确定时保留原始框与引文供人工定位，且 RetainPDF 收藏的截图二进制文件不经 `manage_annotations` 入库，须继续保留在导出包中。标签经 `batch_update_papers` 只增补，嵌套合集经 `manage_category` + `set_paper_categories` 映射到明确选定的目标分类。以上能力均可通过 MCP 或 `pq` CLI（`--input-json @file --json --allow-parallel`）调用。依据是 PaperQuay 的 `electron/mcp/domains/papersWrite.cjs:155,347`、`notes.cjs:307`、`noteAnchors.cjs:89`、`papersBatchWrite.cjs:113,240`、`annotationsAndQaWrite.cjs:222` 和 `pdfBookmarks.cjs:139`。
4. **对话完整归档，按需导入可表达部分。** PaperQuay 除桌面 IPC `qa_sessions_import_batch`（支持多会话批量导入与 `skip-existing`/`keep-newer`）外，`v0.14.0` 还提供 MCP/CLI 工具 `manage_qa_sessions`（`annotationsAndQaWrite.cjs:543` / `pq qa manage`，单会话 `create`/`upsert` 接受 `messages[]` 与 `pruneRemovedMessages`，覆盖写必校验 `expectedUpdatedAt`）。但底层结构限制未变：`qa_messages` 仅接受 `user`/`assistant` 角色且为线性 `seq`（无分支树），无 RetainPDF 工具轨迹 schema，且会剥离内联截图/附件字节。RetainPDF 的分支头、工具轨迹、引用快照和其他角色仍应在原始 JSONL 保真。不要把这些资料自动拼成一条看似完整的线性聊天。PaperQuay 的实现见 `electron/backend/qaSessionStore.cjs:267`、`:1654` 与 `electron/mcp/domains/annotationsAndQaWrite.cjs:543`。跨程序导入应走 PaperQuay 自己的写入入口。
5. **按记录确认和回滚。** 清单维护源 ID/内容摘要 → 目标 ID、动作、新建或复用、旧值、失败原因。为附件提交保留同一 `requestId`，笔记创建前查迁移清单。用源页 0、同题异版、两次同一上传、多 job 同文档、嵌套合集、分支消息、截图缺件和仅客户端摘录组成夹具。连续导入两次，新建实体数第二次为零。导出前后核对文件摘要、消息顺序和每类对象数。中止后从清单续跑。撤销只处理本批新建实体或经核对可恢复的字段，原有 PaperQuay 附件独立保留。

**发布时间。** 第一版可直接将新问答与馆藏入口下架，保留历史只读查看和导出，并增量公布 `capabilities` 状态。下一发布窗口用真实的升级副本校验导出和回退。通过后移除问答子进程、FTS 构建、过期工具和客户端依赖。最后才决定是否压缩旧库或清理历史文件，应提供占用预览、备份和显式操作。已发布 HTTP 路由可在过渡期发弃用说明，旧接口的成功响应不能伪造“空结果”。弃用标记与实际停止服务的时间是两个独立事件。[IETF 的 HTTP Deprecation 约定](https://www.rfc-editor.org/rfc/rfc9745.html)

<a id="paperquay"></a>

## 3. PaperQuay 兼容契约与同步修改清单

### 3.1 桌面端实际调用的 10 个 HTTP 组合

在 PaperQuay `electron/backend/retainPdfIntegration.cjs` 中，详情面板、文库菜单和阅读器汇入同一套主进程集成，向 renderer 暴露 7 个 `retainpdf_*` IPC 命令。本表是当前客户端的消费范围，RetainPDF 对其他客户端还提供更多路由。当前 PaperQuay 通过完整 API 查作业详情轮询。`v0.14.0–v0.14.2` 在 PaperQuay 侧加固了回写与阅读态（`persistTranslationWithFence:1408` 改用 `expectedUpdatedAt` 乐观锁并在落库后调用 `invalidateAttachmentAvailability()`，`useReaderDocument.ts:2005-2126` 与 `Reader.tsx` 的 `newestPaperSnapshot` 防止后台缓存刷新把 RetainPDF 译版阅读态强切回原文），但未改动与 RetainPDF 的 HTTP 协议。它的研究问答、检索、会话、向量或文库服务有自己的实现。未在此次核查的直接调用链发现 RetainPDF 的 `/search`、`/favorites`、`/ai/ask`、`/library/books` 或任务事件订阅。PaperQuay 端见 `src/services/retainPdf.ts:96`、`electron/backend/aiCommands.cjs:1925`、`qaAgenticLoop.cjs:355`、`electron/mcp/domains/rag.cjs:66`。[服务端路由注册](../../backend/rust_api/src/app/router.rs#L24)

| 方法与路径 | PaperQuay 消费的内容 | 兼容验收 |
| --- | --- | --- |
| `GET /health` | `status=up/degraded`。可带 `db/queue_depth/running_jobs`。`probeRetainPdf:438` | 删除问答后完整 API 仍通过探测。能力慢响应与服务停止可分别识别 |
| `GET /api/v1/capabilities` | 判断完整 API。读取桌面凭据引用开关及 `desktop_credentials`、`defaults`、渲染引擎与版本。`:475` | 旧客户端能识别完整服务。缺可选键仍能降级，显式 `false` 不被改成真。`404/405` 保持简单服务分类 |
| `POST /api/v1/uploads` | multipart `file`，有文件名及 `application/pdf`，另送 `developer_mode=false`。读 `upload_id`。`:1083` | 新任务和重复上传均得到可建单的 ID。源文档和知识库解绑后仍可使用上传结果 |
| `POST /api/v1/jobs` | `workflow:"book"`、`source.upload_id`、`ocr/translation/render/runtime`，带 `Idempotency-Key`。读取 `job_id`。`:936,1107` | 同键同载荷返回同一逻辑作业。保住现行蛇形字段、缺省值和显式 `false/0`。重启后可核对结果 |
| `GET /api/v1/jobs/{id}` | 单项 JSON，消耗状态、`stage_snapshot` 或顶层阶段、进度及结构化失败。`:960,1119,1556` | 排队、运行、成功、失败、取消均终止或继续正确。保留 `failure_code/failed_stage/retryable/suggestion` 及旧别名兼容 |
| `POST /api/v1/jobs/{id}/cancel` | 无请求体。取消与提交并发时，在拿到新 ID 后可补发。`:1124,1839` | 取消后不会再次挂回迟到的译版。已完成与已取消能明确区分 |
| `GET /api/v1/jobs/{id}/stage-actions` | 读取 `stages` 等数组、阶段名及 `can_retry`。兼容可选 `create_new_job/mode`。`:1131,1897` | 禁用、无动作、接口缺失分别处理。切到新任务后不采用上次的结果 |
| `POST /api/v1/jobs/{id}/retry-stage` | `stage/mode/create_new_job/force_full_reprocess/bypass_cache/overrides`。接管 `409 derived_job_active` 指定的活动 ID。旧版不支持模式时退回 `from_stage`。`:1162,1929,2028,2056` | 原地渲染留在原 ID，重译跟随返回的新 ID，保住部分导出覆盖及显式 `bypass_cache:false`。仅对已识别的不支持模式 400 走回退 |
| `GET /api/v1/jobs/{id}/pdf` | 流式 PDF 字节，下载后附加 `variant:"standard"` 的本地译版。`:1184,1497` | 内容可解析、文件完整、失败保留已有文件，重复交付与原文版本变更分别处理 |
| `GET /api/v1/jobs/{id}/pdf/side-by-side` | 用户主动下载，保存独立 `variant:"sbs"` 和附件 ID。`:1189,1510` | 左右源页对应，重新导出替换正确变体，标准译版仍可打开 |

**发现和鉴权也属于接口。** 客户端按显式 `RETAINPDF_API_BASE`、`runtime-ports.json` 的 `api_base/api_port`、回环默认 `41000` 探测完整 API。简单服务的默认 `42000` 不是桌面工作流的替代入口。保留发现文件、`app_version`、`mcp_compatible`、`X-API-Key`、成功的 `code/data` 信封、非成功的 HTTP 状态和机器错误码。OCR 和翻译的 `credential_ref`、`has_*` 及本地配置回填分别解析。保留 `workers:0` 自动值、`runtime.timeout_seconds` 与 `translation.timeout_seconds` 的不同作用。可选 `ai_service` 应准确表示问答已禁用或退役，不能牵连完整服务、翻译凭据或 MCP 的可用性。PaperQuay 端见 `retainPdfIntegration.cjs:147,247,393,625,681,846`。[RetainPDF 能力构造](../../backend/rust_api/src/services/capabilities.rs#L91) · [运行端口写出](../../desktop/src/main/runtime-ports.js)

**事件与流式问答使用不同传输。** 作业 `GET /api/v1/jobs/{id}/events` 供其他客户端按 offset/limit 读取 JSON 页，PaperQuay 当前定时读取详情。`POST /api/v1/ai/ask` 的 `stream:true` 才涉及问答 SSE。退役后者时应继续验收事件分页、直接轮询及上游 LLM 的流式翻译。[作业事件](../../backend/rust_api/src/services/jobs/presentation/listing.rs#L47) · [问答代理](../../backend/rust_api/src/routes/ai_proxy.rs#L32)

### 3.2 外部 Agent 的双 MCP 工作流

1. 在 PaperQuay 获取目标 `paperId` 和可访问的源 PDF 本地路径，确认文献及原件版本。RetainPDF 侧读取能力和术语配置，提交翻译，保留 `job_id`。按段等待，到超时后继续查询同一作业。
2. 作业失败时取诊断和阶段动作，取得用户需要的标准或双栏成品。单块 replay 用于排查。要交付新 PDF，必须等待实际翻译重试或重渲染完成，再下载新产物。下载结果应是两个客户端都能访问的本地文件。
3. 在 PaperQuay 调 `preview_attachment_change(action="attach-translation", …)`（不传 `previewVersion` 必返 `PREVIEW_REQUIRED`）。提交时携带同一 `paperId/sourcePath/variant` 等选项、`previewVersion`、`expectedUpdatedAt` 及 `requestId`，再调用 `attach_translated_pdf`。预览 10 分钟过期（`PREVIEW_EXPIRED`），原文更新或并发修改（含 `v0.14.2` 起 RAG 成员切换推进 `updatedAt`）触发 `PAPER_CONFLICT`/`PREVIEW_CONFLICT` 时重取预览；多原文 `ambiguous` 文献需先经 `set_primary_pdf` 核定主原文。回读文献核对附件 ID、语言和变体。**`v0.13.4–v0.14.2` 新增三条必知规则**：① 新建译版省略 `language` 默认记为 `zh-CN`（不再为 `und`），替换单个已有译版省略时继承原语言，传显式 `null` 清空为“语言待确认”（空串 `""` 判为非法 BCP 47），同文献重复 `(language, variant)` 抛 `TRANSLATION_CONFLICT`——附加非中文译版务必显式传有效 BCP 47 `language`；预览响应现返回 `affectedAttachments[].beforeTranslation/afterTranslation` 及单重复项 `duplicateAttachmentId`。② `PAPERQUAY_MCP_PROFILE=core`（21 工具）不含附件预览/回挂工具，外部 Agent 应先查 `paperquay://server/capabilities`（或 `pq capabilities --json`），按需切回 `profile=full`（105 工具）或直接调用 `pq attachment preview --json` + `pq attachment attach-translated --json`。③ 开启 `PAPERQUAY_MCP_ALLOW_PARALLEL=1` / `mcpAllowParallelWrite` / `pq --allow-parallel`（ADR-0006 修订）时，Class A 的 `attach_translated_pdf` 跳过 `APP_RUNNING_WRITE_BLOCKED`，但仍严格执行 `preview_attachment_change` 确认流。此协议针对外部 MCP/`pq` CLI 写入，桌面主进程自动回写沿用自身的附件提交路径。证据在 PaperQuay `electron/mcp/domains/translatedPdfs.cjs:9`、`pdfAttachments.cjs:145`、`electron/backend/originalPdfAttachments.cjs:51`、`translatedPdfAttachments.cjs:218,241,411`、`tests/mcpAttachmentLifecycle.test.ts:69,242`，RetainPDF 的示例应补齐预览、语言与 Profile/CLI 步骤。[当前 Skill 示例](../../skills/retainpdf-translate/references/integrations.md#L23)

### 3.3 哪些情况下要更新 PaperQuay

| 情形 | 是否需要改 PaperQuay | 文件、变更和回归 |
| --- | --- | --- |
| 依本方案以独立身份发布 `RetainPDF Lite`（移除馆藏/问答/侧车，保留 10 条 HTTP 协议） | **HTTP 协议 0 项必改；自动发现需 PaperQuay 追加候选路径（计划纳入 `v0.14.3`）** | 若用户先手动启动 `RetainPDF Lite`（默认 `41000`），现有 PaperQuay `v0.14.2` 可经 `127.0.0.1:41000` 兜底连上；要实现免配置动态端口发现与自动拉起，需在 PaperQuay `electron/backend/retainPdfIntegration.cjs:180-235`（`retainPdfUserDataDirs` 与 `findRetainPdfExecutable`）追加 `retain-pdf-lite-desktop` / `RetainPDF Lite` 候选（约 5 行，向下完全兼容老版 `RetainPDF`，优先连运行中实例）。已复核 PaperQuay `v0.14.2` 的 `skills/paperquay-library-manage/SKILL.md:27`、`docs/MCP_AGENT_INTEGRATION.md:328` 与 `docs/USER_MANUAL.zh-CN.md:158`，三处均不含任何待退役 RetainPDF 馆藏/问答工具引导 |
| 只修正 RetainPDF 的双栏页配对、公式、分块、渲染回退、批量匹配或附件示例 | **0 项协议修改** | 保留 PDF 字节响应、`standard/sbs` 语义和本地路径。用既有 PQ 客户端做回归即可 |
| 决定在 PQ 暴露 RetainPDF 的 `local` OCR | **可选的现存兼容修复** | `electron/backend/retainPdfIntegration.cjs:625,681` 现仅按 Paddle/MinerU 归一。显式选择 `local` 时先给出限制，或完整实现本地提供商分支和测试。`tests/retainPdfIntegration.test.mjs`、`…IntegrationFlow.test.mjs` 覆盖桌面配置和能力回退 |
| 改发现位置、鉴权、凭据能力键、成功/错误信封、阶段枚举、`job_id` 或重试协议 | **必须配套更新**。本方案优先保留原名并增量发布 | `electron/backend/retainPdfIntegration.cjs` 的 discover/probe、payload、poll、cancel/retry。若语义穿过 IPC，再改 `electron/ipcCommandManifest.cjs`、`src/services/retainPdf.ts`、`RetainPdfTranslationPanel.tsx` 和 `retainPdfUiState.ts`。用退回 400、接管 409、旧版缺键和显式假值测旧新两组 |
| 将下载改成仅返回远程 URI，变更附件变体、输出语言或原译页配对契约 | **必须更新** | `electron/backend/retainPdfIntegration.cjs:1184,1497`、`translatedPdfAttachments.cjs:195,218,241` 和 `src/features/reader/TranslatedPdfPane.tsx`。桌面回写现传显式 `language:'zh-CN'`，`v0.13.4–v0.13.5` 起译版省略语言默认 `zh-CN`、单目标替换继承且强制 `(language, variant)` 唯一性，阅读器改用 `pdfOptionValue` 区分多版本译版。要保留旧版，服务端优先继续提供原 PDF 下载 |
| 希望一键迁入历史对话、摘录和馆藏 | **不属于桌面翻译的必要改动** | 通用归档可独立完成。若要一键迁入，可复用 PaperQuay `v0.14.0+` 已开放的 MCP/`pq` CLI 写入入口（`import_pdfs`、`manage_annotations`、`manage_pdf_bookmarks`、`manage_category`、`set_paper_categories`、`batch_update_papers`、`manage_qa_sessions`、`index_papers`）及桌面 `qa_sessions_import_batch` 与受控附件预览，记录版本映射以及冲突 |

**PaperQuay 自身的独立修复清单（对照 `v0.14.2` 复核，共 5 项）。** 这五项可单独立项，均无需改 RetainPDF 协议。① `fetchWithTimeout:284` 仍在响应头到达后清计时器，应让截止时间覆盖 JSON/PDF 正文和 `.part` 清理。② `downloadRetainPdfEndpoint:1259` 应在替换旧目标前验证新 PDF，只有此次临时文件归失败处理，保住上一版本。③ `executeJob:1659`、`resumeRecord:1694`、`cancelTranslation:1839` 仍需为提交结果未知、下载途中取消和服务关闭时续挂保留可靠状态（注：`v0.14.2` 已在 `persistTranslationWithFence:1408` 补齐 `expectedUpdatedAt` 乐观锁与 `invalidateAttachmentAvailability`，`useReaderDocument.ts:2005` 已护住译版阅读态，但前述三处核心控制流缺口未变）。④ `src/features/literature/components/RetainPdfTranslationPanel.tsx:256,308` 仍需以 `paperId/jobId` 绑定阶段动作，对显式空数组、请求失败、迟到响应分别处理；`retainPdfIntegration.cjs:410,475` 对完整能力响应核验 JSON 形状。⑤ **（`v0.13.4–v0.14.2` 新增回归点）** `startTranslation:1792` 每次发起新任务会清空 `record.attachmentId`/`sideBySideAttachmentId`，`attachDownloadedPdf:1449` 与 `downloadSideBySideForRecord:1519` 仅在命中旧记录 ID 时传 `replaceAttachmentId` 且不传 `replaceExisting`；叠加 `translatedPdfAttachments.cjs:411` 的 `assertTranslationCombinations` 唯一性检查后，若文献已有手工/MCP 附加或上一轮生成的 `zh-CN/standard`（或 `sbs`）译版，桌面端重新生成会抛 `TRANSLATION_CONFLICT`，建议按同语言/同变体匹配替换或提供冲突确认。以可控 HTTP 正文、重复请求、既有译版冲突和乱序响应验收，不需要真实提供商。

**PaperQuay 配套小版本迭代与发版计划（`v0.14.2` → 计划 `v0.14.3`，待指令启动，当前未改动任何 PaperQuay 文件）。** 作者已确认由本方案统筹 PaperQuay 配套改造与 Release 迭代，按 `C:\dev\PaperQuay\docs\RELEASE.md` 执行：
1. **代码改动范围**：
   - **Lite 独立版自动发现与拉起**：在 `electron/backend/retainPdfIntegration.cjs:180-235`（`retainPdfUserDataDirs`、`findRetainPdfExecutable`）追加 `retain-pdf-lite-desktop` 与 `RetainPDF Lite` 候选，保持对老版 `RetainPDF` / `retain-pdf-desktop` 的 100% 向下兼容，并优先连接当前正在运行的实例；补充 `tests/retainPdfIntegration.test.mjs` / `tests/retainPdfIntegrationFlow.test.mjs` 用例覆盖 Lite/Classic 双装与单装场景。
   - **收口上述 5 项独立修复**：重点解决 ⑤ 桌面重译既有 `zh-CN` 译版时的 `TRANSLATION_CONFLICT` 回归，并同步修复 ① 正文超时、② 下载原子校验、③ 提交/取消/续挂竞态、④ 阶段动作绑定与能力形状校验，配齐离线模拟测试。
   - **顺带同步文档细节**：在 `docs/USER_MANUAL.zh-CN.md:162` 补注 `preview_attachment_change`、`docs/MCP_AGENT_INTEGRATION.md:334` 补注 `RetainPDF Lite` / ADR-0006 并行写 / `pq attachment`，修正 `electron/mcp/mcpTools.cjs:1807` 过时的 `"Omit for und"` 描述。
2. **验证与发版门禁（遵循 `docs/RELEASE.md`）**：
   - 同步递增 `package.json` 与 `package-lock.json` 至 `0.14.3`；更新 `CHANGELOG.md`、`.github/release-notes.md` 与对应活文档。
   - 在 `C:\dev\PaperQuay` 运行 `npm run release:preflight`，并全量通过 RetainPDF/附件/状态同步专项测试（`tests/retainPdfIntegration*.test.mjs`、`retainPdfRecovery.test.mjs`、`retainPdfStageRetryFlow.test.mjs`、`retainPdfUi.test.ts`、`mcpAttachmentLifecycle.test.ts`、`translatedPdfMcp.test.ts`、`libraryTranslatedPdfAttachments.test.ts`、`backendStateSyncAudit.test.ts`）；若改动 `mcpTools.cjs` 则追加 `npm run mcp:bundle` 与 `node scripts/mcp-doctor.cjs --ci`。
   - 提交并推送 `main`，打标准 SemVer 标签 `v0.14.3` 并推送至 `origin`，由 `.github/workflows/release.yml` 自动完成构建、Windows 升级校验与 Release 发布。

<a id="core"></a>

## 4. 服务架构、OCR、翻译与渲染

~~~mermaid
flowchart LR
    D[PaperQuay 桌面] -->|HTTP| A[RetainPDF Rust API]
    U[RetainPDF 桌面或 Web] --> A
    E[外部 Agent] --> M[RetainPDF MCP]
    M --> A
    A --> J[作业、事件与源文件目录]
    J --> O[OCR 提供方与归一化]
    O --> T[翻译、术语与修复]
    T --> R[Typst 或 rpr_fit]
    R --> F[译版、双栏、Markdown 与预览]
    F -->|下载| D
    F --> U
    E --> P[PaperQuay MCP]
    P -->|预览并回挂本地文件| L[PaperQuay 文献与知识库]
    D --> L
~~~

建议保留 Rust `routes → facade/service → db`、Python `runtime/pipeline` 编排、归一化数据和发布产物分层。重构集中在**写入归属、阶段间的数据契约、发布的一致性、跨层测试**。已有的架构检查已能阻止若干反向依赖。各表的“优先”按受影响结果排列，下一节的批次依赖见第 8 节。

### 4.1 作业身份、状态与工件

| 优先 | 发现与影响 | 改动边界与通过条件 |
| --- | --- | --- |
| 高 | 普通建单接受 `runtime.job_id`，会先写 job 配置，持久化采用通用 UPSERT。相同业务 ID 的两次提交可能复用同目录并启动两次。现有幂等占位到存入响应之间还有进程退出窗口，`processing` 记录可留到 24 小时到期。[ID 解析](../../backend/rust_api/src/models/input/resolved.rs#L33) · [写入](../../backend/rust_api/src/db/job_writes.rs#L322) · [幂等状态](../../backend/rust_api/src/app/idempotency.rs#L221) | 区分首次创建、正常更新、明确授权的原地重渲染。先原子占用 ID，再写本轮配置，将幂等意图关联到 job。相同幂等键重放返回原响应。不同请求争用显式 ID 时给结构化冲突。普通重复提交只启动一轮，重启仍能找回原结果 |
| 高 | 取消端与 worker 结束端都能持久化快照，最后到达的写入可能覆盖较新终态。原地重渲染复用 ID。`resume-plan` 对可恢复的判断还依赖非空路径，和实际执行分支对运行状态、工件存在性的检查有出入。[取消](../../backend/rust_api/src/services/jobs/control.rs#L77) · [终态写入](../../backend/rust_api/src/job_runner/lifecycle.rs#L122) · [阶段计划](../../backend/rust_api/src/services/jobs/stage_plan.rs#L295) | 在作业内部引入执行轮次，条件更新状态、进度与终态。计划与 POST 共用可执行判断。让旧轮次回写、取消与完成交错、缺失 manifest、仍在运行的检查点分别可控。操作按钮、HTTP 返回、实际启动数要一致 |
| 高 | 组合事件先取父任务和 OCR 子任务各自最早 10,000 条 DB 事件，再拼文件事件、排序并重新编号。后续页取不到 DB 第 10,001 条。迟到的子事件可能改变此前的序号。列表每项也会读取历史。[组合器](../../backend/rust_api/src/services/jobs/live_stage/combined_events.rs#L18) · [展示查询](../../backend/rust_api/src/services/jobs/presentation/listing.rs#L47) | 按稳定事件身份追加，保留旧 `limit/offset`，游标可选增量提供。列表单读最新进度投影。造 10,001 条 DB 事件，两次翻页之间追加较早时间的子事件，核对终态可见、无重漏，同时测长历史下列表的读行数 |
| 高 | `ListJobsQuery` 接受 `q/job_ids/provider`。当前查询忽略前两者，`provider` 在数据库分页后才筛。MCP 的 `retainpdf_list_jobs` 确实会发送这些参数。实测请求一个不存在的 ID，隔离 Rust 服务仍返回 2 个条目。[Rust 查询](../../backend/rust_api/src/services/jobs/query.rs#L51) · [Python MCP](../../mcp/retainpdf_mcp/tools/jobs.py#L516) | 在分页前按请求字段筛选，给相同时间加稳定排序键。第一页原始记录均不匹配、第二页才有匹配时，结果仍在匹配集合第一页出现。按 ID 查询只返回指定项 |
| 中 | 简版端从当前 `Host` 生成任务链接，返回的 `self_url/events_url/cancel_url` 可能指向只接受简版提交的端口。双端对无凭据 `/health` 的行为也不同。[简版处理](../../backend/rust_api/src/routes/jobs/create.rs#L53) · [基址解析](../../backend/rust_api/src/routes/common.rs#L38) · [路由](../../backend/rust_api/src/app/router.rs#L316) | 生成客户端可访问的完整 API 基址，保留代理前缀/部署约定。分别从动态端口直连和反向代理提交，按返回链接实际取详情。更新两端探活文档。这是其他客户端的兼容事项 |
| 中 | Markdown ZIP 两种 `include_job_dir` 布局共用路径。成功终态可先被标为 bundle 就绪，生成时又跳过缺失输入。简版和独立 OCR 上传还会在校验前缓冲整份文件。[ZIP](../../backend/rust_api/src/services/artifacts/bundle.rs#L54) · [就绪判断](../../backend/rust_api/src/services/jobs/readiness.rs#L13) · [接收](../../backend/rust_api/src/routes/job_requests/multipart.rs#L44) | 按布局及当前产物版本发布独立结果，就绪由可读取成员决定。让三个入口复用有字节计数的临时文件接收。并行下载两种 ZIP 后解包核对。空包、断传、恰好到限及双大文件上传分别验收 |

### 4.2 OCR 与统一中间表示

- **Paddle 大书分块有真实入口断链。** 校验层按本地 `Book/Translate`、默认端点等条件豁免整件字节限制，父任务创建 OCR 子任务后 `workflow` 变为 `Ocr`，传输层再按 `Book/Translate` 判断分块。实测使用 PaperQuay 的请求适配器、真实 Rust 服务、11 页合成 PDF 和本地 OCR 接收端，记录到一次 11 页提交。建议在父任务明确记录传输策略，子任务执行同一决策。10 页、11 页、按字节切分、选页、定制端点、独立 OCR 与 official CLI 均测试。修复后普通 11 页样本应收到 10 页和 1 页。[上传校验](../../backend/rust_api/src/services/job_validation.rs#L370) · [子任务](../../backend/rust_api/src/job_runner/translation_flow_child.rs#L66) · [分块条件](../../backend/rust_api/src/job_runner/ocr_flow/paddle.rs#L92)
- **一起修复缺页与尺寸错位。** Rust 分块合并会用实际返回条数重写总页数。两套 Paddle JSONL 读取都可能只取首份 `dataInfo`。逐行返回不同尺寸时，后页丢失元数据。缺尺寸的前块与后块拼接又可能形成错位。分开处理“首行含全书”和“每行含本页”两种格式，按期望原页索引归并。10 页返回 9 页应以具体页段失败。空白页含零个块仍占一个页位。用横竖混排验证最终页框、bbox 和章节顺序。[Rust JSONL](../../backend/rust_api/src/ocr_provider/paddle/client.rs#L417) · [分块合并](../../backend/rust_api/src/job_runner/ocr_flow/paddle_markdown.rs#L74) · [Python 读取](../../backend/scripts/services/ocr_provider/paddle_api.py#L346)
- **重试复用要识别配置。** Python 分块缓存主要按 PDF 分块字节与页数复用。模型、端点和影响结果的选项也应进入缓存身份。Rust 路径完成后清理分块目录，末块失败的恢复成本要单独测。保留已验证的完整块，结果未完成时采用临时名称。同输入同配置命中，改模型/表格策略或显式 `no_cache` 时重新请求。[Python 分块](../../backend/scripts/services/ocr_provider/paddle_chunked.py#L207) · [Rust 分块](../../backend/rust_api/src/job_runner/ocr_flow/paddle.rs#L199)
- **适配器和测试数据。** 四种主要输入形状为 MinerU layout、MinerU content-list-v2、Paddle、generic flat。Local OCR 是可配置的命令驱动，离线辅助 `scan_ocr` 与整书 OCR 提供商应分别展示。对每种形状比对阅读顺序、选页原序号、图片/表格/图注关联和 `policy.translate`。回归注册表的两份 MinerU 样本指向特定本地 job 目录，应提炼可入库的最小合成夹具，在没有运行数据的干净 checkout 验收。[适配器](../../backend/scripts/services/document_schema/adapters.py) · [夹具登记](../../backend/scripts/devtools/tests/document_schema/fixtures/registry.py#L13)

### 4.3 翻译、长文恢复与可解释的质量指标

| 优先 | 发现 | 建议验收 |
| --- | --- | --- |
| 高 | 邻文参与持久缓存身份，但文内去重签名忽略邻文。相同原文和角色的块可能直接复制代表译文。让会改变输出的已解析语境也参与文内去重，排除带占位/续接的既有保护继续生效。[邻文](../../backend/scripts/services/translation/services/context/windows.py#L201) · [去重](../../backend/scripts/services/translation/workflow/batching/dedupe.py#L21) · [回填](../../backend/scripts/services/translation/services/results/applier.py#L43) | 用相同图注 “Load” 配机械载荷和电气负载两种上下文，假模型按邻文返回不同译文，逐页核对。再使上下文相同，仍可复用一次结果 |
| 高 | 主队列用全局完成数触发断点，尾重试把局部序号送入同一保存间隔。正常收尾会最终保存。中断可能损失近期页级断点。改用“上次保存以来已应用的批数”。[主队列](../../backend/scripts/services/translation/workflow/batch_runner.py#L341) · [尾部重试](../../backend/scripts/services/translation/workflow/scheduling/tail_retry.py#L91) · [断点](../../backend/scripts/services/translation/services/results/flush.py#L54) | 190 个主批加 30 个尾项，每 4 批保存，第 9 个尾项后中断。重开临时目录，前 8 项均有断点。分别验证单线程、多线程和提前处理尾项 |
| 中 | 术语采用报告全书查找目标词并以小写源词计数，另一页碰巧出现目标词也可能被算作采用。按适用词条和同一翻译单元核对，沿用真实匹配模式与上下文。[适用性](../../backend/scripts/services/translation/core/terms/glossary.py#L45) · [报告统计](../../backend/scripts/services/translation/services/terms/usage.py#L29) | 报告同时列适用单元数、目标词采用单元数、未采用样例和分母。用跨页巧合、同词异义和无命中三组输入验收 |
| 中 | 流式请求可能收到 usage 后以空正文结束，随后获准补偿。成功分支才记用量，会漏掉第一次已报告的 Token。按 HTTP 尝试一次记账，缺失 usage 单列。[空流处理](../../backend/scripts/services/translation/llm/providers/deepseek/client.py#L509) · [记账](../../backend/scripts/services/translation/llm/providers/deepseek/client.py#L687) | 离线 SSE 夹具先报告 11 个 token 且正文为空，再成功报告 17 个，总数应为 28、补偿 1 次。第一轮缺 usage 时已知总数为 17 |
| 中 | UI 和 PaperQuay 的 `workers=0` 由 Rust 解析，当前自动值为本地/私网或无可解析主机 4、官方 DeepSeek 64、其他公共端点 16。翻译批量默认 1，分类 12。维护文档仍有“1000”并发描述。[实际取值](../../backend/rust_api/src/models/input/resolved.rs#L55) · [旧说明](../../backend/scripts/services/translation/README.md#L394) | 将请求超时、整任务时限、配置 worker 数、连接池和实际同时在途量分栏。用记录请求的假端点对照显式覆盖、自动并发与断点。报告 p50/p95、缓存命中和每成功页请求数后再调默认值 |

### 4.4 排版质量与成品发布

| 优先 | 生产现象或风险 | 修复与验证 |
| --- | --- | --- |
| 高，实测 | 双栏生成按两份 PDF 的物理序号拼接。输入原文 `S1…S5`、节选译版 `T2,T5`，实得 `S1/T2`、`S2/T5` 和三页仅原文。该工具也在 HTTP 下载链上。[下载入口](../../backend/rust_api/src/services/jobs/downloads/side_by_side.rs#L15) · [生成器](../../backend/scripts/services/rendering/tools/side_by_side_pdf.py#L15) | 发布显式原页→译页映射，缓存标识包含映射和本次产物版本。双栏节选默认输出 `S2/T2`、`S5/T5`。整本、已抽取过的源文件、单页、同 ID 更换选页均需核对，避免重复映射。旧成果映射不确定时给明确提示 |
| 高，源码 | RPR 测出 `overflow_right_pt`，Python 报告用纵向 `overflow_pt` 决定是否溢出。长公式侵入右栏可能仍显示零溢出。[引擎测量](../../backend/rendering-engine/engine/src/retain/measured.js#L407) · [报告](../../backend/scripts/services/rendering/output/rpr_fit/report.py#L45) | 保留两方向数值，任一方向超阈值均标明块 ID 与方向。输入纵向 0、横向 2 pt，报告应含该项。检查 0.5 pt 边界、双向越界和成品墨迹位置 |
| 中，源码 | 从 RPR 改用或回退到 Typst 时，新 PDF 发布前会清除旧阅读版面。失败后恢复了旧 PDF，也可能缺旧字体、公式 SVG 和 manifest。[分派](../../backend/scripts/services/rendering/workflow/engine_dispatch.py#L84) · [资源清理](../../backend/scripts/services/rendering/output/rpr_fit/reader_layout.py#L675) · [PDF 恢复](../../backend/rust_api/src/services/jobs/facade/command/rerun.rs#L163) | PDF 和附带资源分代生成，全部就绪后切换引用。RPR 成功→Typst 失败→再次成功，分别验证旧件可打开、manifest 引用齐全、成功切换后可回收旧件 |
| 中，源码 | 扫描遮盖已使用墨迹修补。大幅面上两个相距很远的块会用联合外接框取样，缩放下限令 2400 px 目标在长边超过 2400 pt 时可能失守。[扫描修补](../../backend/scripts/services/rendering/source/background/scan_inpaint.py#L614) | 按相邻或重叠框分组、限制每组像素预算。用 3600 pt 工程图的远距小字与相交框记录最大采样尺寸、峰值内存、表线连续性。旋转页、偏移 CropBox 和混合矢量页同时抽查 |

画质基线使用合成双栏论文、带隐藏文本层的条带扫描、白底/黄纸/灰底表线、长公式与矩阵、旋转页、页码不同的节选六类。固定源 PDF、归一化结果、译文与字体，分别走 Typst、RPR 及强制回退。**错页、缺页、可见裸公式、关键符号丢失、保护线断裂、悬空资源引用均以零为目标。** 扫描质量先取未写字的底图作真值，在固定 DPI 下统计标注区残墨及补丁边缘色差，按底色分组发布。实测基线就绪后再确定百分比阈值。

<a id="ux-agent"></a>

## 5. UI 交互、阅读器与 Agent

### 5.1 从上传到拿到可用译版

| 场景 | 源码发现与改进 | 交互验收 |
| --- | --- | --- |
| 首次启动、设置、能力检测 | 保留浏览器和桌面首次配置、设置关闭还焦、八个现有设置面板的有效契约。`useCapabilities` 初值为空时 RPR 被当作不可用，应区分检测中、可用、不可用和探测失败。问答退出后移除独立问答模型项，翻译/Agent、渲染和运行设置各保留自己的凭据和说明。[设置壳](../../frontend/src/pages/home/features/settings/SettingsHubDialog.tsx#L109) · [能力判断](../../frontend/src/pages/home/features/settings/RenderOptionsPanel.tsx#L55) | 保存失败保留输入。保存成功但服务未连接，提示分别说明。对慢响应、超时、缺资产和已经安装分别检查。保留既有 tab/panel 属性、`forceMount + hidden`、原生复选框和键盘还焦 |
| 上传、换文件、单次选项 | “不使用”术语表按钮同时调用 `clearPageRanges`。A/B 文件切换时仅最终响应有选择版本检查，旧 A 的进度仍能把已就绪 B 改成上传中。[按钮](../../frontend/src/pages/home/features/upload/PageRangeDialog.tsx#L123) · [上传控制器](../../frontend/src/js/features/upload/controller.ts#L261) · [进度写入](../../frontend/src/pages/home/features/upload/upload-view-store.ts#L174) | 选第 3–5 页后停用术语表，实际发出的 `ocr.page_ranges` 仍为 `3-5`。A 开始→B 成功→A 迟到的进度和完成，B 的文件、范围、按钮及一次性设置均正确。对生产提交分支抓请求，避免只测 mock 的简化载荷 |
| 任务首页与详情 | 由上传和任务列表接替书架主导航，按进行中/失败/已完成查找，详情沿用诊断、阶段动作和产物。现有书架把批量状态同时放父子组件，切页签再回来可能隐藏底栏。计数和排序只覆盖当前页，初载错误区缺原地重试。[首页](../../frontend/src/pages/home/HomeApp.tsx#L54) · [书架状态](../../frontend/src/pages/home/features/library/page/RecentJobsLibrary.tsx#L91) · [任务详情](../../frontend/src/pages/detail/DetailApp.tsx#L201) | 第一页无匹配、第二页有失败任务时，能从“失败”找到并重试。空白、无匹配、加载失败分别有正确反馈。批量退出、Escape、Tab/方向键还焦。新 ID 重试后打开新任务，原地渲染留在当前任务 |
| 双栏预览与错误恢复 | 默认阅读器并发取两边 PDF，用 `Promise.all` 一次提交。任一已声明 URL 请求失败可封住整本及工具栏。每栏独立就绪/失败/重试。慢译文期间可先读原文。旧 `job_id/page_idx/block_id` 链接在现代 reader 主要定位页，复用旧引擎的块匹配和页级回退。[会话装载](../../frontend/src/pages/reader/hooks/use-reader-session.ts#L290) · [现代定位](../../frontend/src/pages/reader/hooks/use-url-anchor-jump.ts#L52) · [旧定位](../../frontend/src/js/reader/region-interactions.ts#L311) | 原文 200/译文 404、译文成功/原文超时、双侧失败再重试。相同页两块能区分，`page_idx=0` 和只有块 ID 的旧链接可到达。关软阅读层返回原任务位置 |
| 批注、摘录与离线 | 本地笔记解析失败会变空数组，挂载时可能回写。存储失败只记日志，剪贴板不可用也可能提示复制成功。先区分空、损坏与写入失败。兼容期提供本地草稿文件导出，浏览器关闭前保留失败反馈。阅读位置目前依赖会话内引用。[存储](../../frontend/src/pages/reader/annotations/storage.ts#L9) · [导出](../../frontend/src/pages/reader/hooks/use-reader-annotations.ts#L88) · [页锚](../../frontend/src/pages/reader/pdf/useReadingAnchor.ts#L49) | 损坏值重开后逐字节保留。存储配额不足或剪贴板拒绝时仍可取回文本。显式引用优先于上次页位。关闭重开、重渲染导致页数变短及服务停止后已挂回的 PaperQuay 附件均有独立用例 |
| 选区、链接与可访问性 | 跨页选区用共同祖先定位会失去页。摘录匹配可能在译文栏采用源页号。PDF 页禁用现成 annotation layer，目录链接如作为交付要求应专门验收。设置及筛选器补齐 `aria-expanded/selected`、键盘关闭和选中反馈。[选区](../../frontend/src/pages/reader/hooks/use-reader-text-selection.ts#L54) · [摘录](../../frontend/src/pages/reader/hooks/use-server-excerpt.ts#L23) · [页组件](../../frontend/src/pages/reader/pdf/PdfPageSlot.tsx#L113) | 双栏不同页号、同页相同引文、鼠标反选及键盘跨页选择。选区语义含侧别和锚点，不确定时保留引句。用窄屏、键盘及读屏分别验收。页签采用 W3C APG 所述的关联及焦点行为。[W3C 页签交互](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/) |

**控制精简的投入。** 首页 `@` 来源选择器当前把部分加载失败当作“无匹配”。若按建议退出新问答，在只读历史迁移期间提供错误与重试即可，把开发工时用于作业恢复和预览。保留源文档与下载能力的最终界面应在新 fixture 上重新评审。旧的问答和收藏截图作为退役版本依据保留。现有 27 个视觉状态是当前基线。

### 5.2 外部 MCP 和四项 Skills

Python `create_server` 与 Node `createServer` 是两套源码，随桌面分发的 `server.cjs` 由 Node 构建。50 是含显式 raw 开关的目录上限。现版 `readonly/standard/full/full+raw` 的工具数依次是 **34/47/49/50**。包含多种 `action` 的混合工具还需按调用动作判断权限。两项固定资源为 capabilities、glossaries，两个模板为 job summary、document overview。三个 Prompts 分别用于翻译、诊断修复、重渲染。应验证外部消费者看到的 `tools/list`、工具输入、资源、提示与运行结果。[Python 注册](../../mcp/retainpdf_mcp/server.py#L33) · [Node 注册](../../mcp/node/src/server.mjs#L28) · [资源](../../mcp/retainpdf_mcp/resources.py#L16) · [MCP 工具发现规范](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

| 当前工具域 | 工具数 | 目标行为 |
| --- | ---: | --- |
| system / jobs / translation_debug / ocr / artifacts / glossaries | 6 / 12 / 4 / 4 / 6 / 5 | 保留翻译、分段等待、状态及诊断、单块重放、原地重渲染、产物和术语全流程。把 `include_ai_probe` 的退役和翻译能力探测分开。保留页预览和区域用于质检 |
| library | 8 | `list_documents`、`get_document`、`translate_document`、`download_document_media` 保留兼容入口或映射到最小源文件目录。本行的工具名均省略 `retainpdf_` 前缀。`update_document/manage_collections` 的策展写入退役。`list_library_books` 过渡期投影到任务，`delete_document_or_books` 拆清用户操作对象再退役，禁止把“迁走馆藏”映射到“删除任务文件” |
| reader_and_ai | 4 | `retainpdf_reader_chat` 退役。`retainpdf_search`、`retainpdf_manage_favorites`、`retainpdf_manage_conversations` 在兼容期按声明保留读取/导出，停止对应写入和生成，最终移出目录。`documents/{document_id}/overview` 当前还会读收藏，退役后不能把能力缺失解释为收藏数为零 |
| raw | 1 | 显式开启且权限允许时才暴露。新旧目录和服务端路由同时生效，避免旧 Skill 误判服务仍提供已退役的能力 |

| 仓库 Skill | 评审决定与具体修改 |
| --- | --- |
| `retainpdf-translate` | 保留。改正第 3 节的回挂步骤：补齐 `preview_attachment_change`、显式 BCP 47 `language`（说明 PaperQuay `v0.13.5+` 省略默认 `zh-CN`、传 `null` 清空及 `TRANSLATION_CONFLICT` 规则）、`PAPERQUAY_MCP_ALLOW_PARALLEL=1` 与 `PREVIEW_REQUIRED` 的区分，以及 `PAPERQUAY_MCP_PROFILE=core` 下走 `pq attachment` 或切 `full`。按工具分别列参数和默认值。单篇和批量入口支持的扁平参数有差异，逐工具给出实际请求体示例。[参数说明](../../skills/retainpdf-translate/references/parameters.md) |
| `retainpdf-quality-and-rerender` | 保留。吸收按作业读 Markdown/区域的质检步骤。明确单块 replay 的诊断用途、需要重试的阶段、追踪哪个 ID、何时重新下载。同步 Python 与 Node 的修复 Prompt。只读档给出诊断和所需的后续权限。[质检 Skill](../../skills/retainpdf-quality-and-rerender/SKILL.md) |
| `retainpdf-ops-and-glossary` | 保留。区分独立 OCR 操作的 MCP 环境变量与桌面 `env:RETAIN_*` 引用，修订收藏冲突和删除说明。验证命名术语表及内联覆盖的合并顺序。[运维 Skill](../../skills/retainpdf-ops-and-glossary/SKILL.md) |
| `retainpdf-library-and-qa` | 完成历史导出后退役（PaperQuay `v0.14.0+` 已以 105 工具 MCP 与 `pq` CLI 完整承接检索、批注、书签、QA 与批量建索）。建立已发 RetainPDF 技能 ID 与摘要清单，CLI 和桌面安装器都要识别旧副本且严格限定在 RetainPDF 技能白名单内，避免影响 PaperQuay `v0.14.x` 的内置技能一键同步。仅对已知官方副本提供定向迁移，标出用户改写和符号链接。重复升级不产生第二份配置。`skills/retainpdf-library-and-qa/SKILL.md`（已退役移除） · [CLI 安装器](../../mcp/install_skills.py#L377) · [桌面安装器](../../desktop/src/main/mcp-integration.js#L292) |

**批量文件选择应先修。** Python 用相对目录的 `Path.glob`，Node 将带 `**` 的表达式简化为文件名后缀再从根目录遍历。对 `selected/one.pdf`、`selected/sub/two.pdf`、`neighbor/three.pdf` 的实测，Node 的 `selected/*.pdf` 返回空，`selected/**/*.pdf` 返回三份。统一相对路径语义、排序及大小写约定，用同一组期望断言两端 mock 上传收到的实际路径。额外检测空目录、同名文件和用户只选单层目录。[Node 匹配函数](../../mcp/node/src/helpers.mjs#L181) · [Python 批量工具](../../mcp/retainpdf_mcp/tools/jobs.py#L365)

**发布验收。** 建立人工评审过的工具目录基准，按各权限档记录工具/动作、类型、必填、默认值、可空性、资源模板、提示的可执行步骤和技能 ID。比较 Python 源码、Node 源码及最终安装包内 CJS 三个入口。已有 parity 测试比较名称和部分 schema。两端同步写错时仍可能同绿。配置面板中的“四套”文案、回退清单、安装、打包与视觉 fixture 一起更新。
### 5.3 翻译流水线内部的 Agent

| 执行者 | 在翻译链中的职责 | 退出知识问答后的验收 |
| --- | --- | --- |
| 翻译与审校 Agent | 可按页或章节组织输入，使用翻译、审校和改稿步骤，产出页块译文。现有 runner 有调用预算，协调器消费当前术语和上下文 | 用脚本化假模型测漏块补交、续接组、重排与缓存，分别设置审校开启/关闭。提问服务完全停用时，两种组织方式仍可交付相同的必需块 ID。[翻译引擎](../../backend/translation-agent/retainpdf_translation_agent_engine/agent_flow.py#L857) · [调用预算](../../backend/translation-agent/retainpdf_translation_agent/runner.py#L93) |
| 表格与目录 Agent | 表格从模型/HTML 单元格结构构造输入，包含 rowspan/colspan、图注/脚注及术语。目录可从文档上下文提取标题定译再写回正文。两者有独立运行模式和提示版本 | 含合并单元格、符号表、目录与同名正文标题的文档，应保留行列结构、公式和固定译名。关闭可选阶段后保留原始数据。已有 Fake 模型及本地测试可复用。[表格入口](../../backend/scripts/services/translation/services/agents/tables_stage.py#L209) · [目录入口](../../backend/scripts/services/translation/services/agents/toc_stage.py#L55) |
| 译文修复与失败诊断 | 修复按候选块验证结果再应用。未知作业失败的诊断走单独脚本与超时。保留模型失败后可读的原始失败类别、阶段和产物 | 对重复修复、无效返回、占位受保护与跳过规则分别断言。禁止仅凭 replay 调用成功宣告 PDF 修复完成。[修复结果校验](../../backend/scripts/services/translation/services/agents/repair_pipeline.py#L284) |

**Windows 实测有 5 个失败。** 表格 Agent 的 2 项、目录 Agent 的 3 项提示文件版本断言在本工作树失败。五份工作树文件均为 CRLF，逐文件将换行还原成 LF 后字节与该提交的 Git blob 一致，五份 blob 均匹配仓库已钉住的摘要。隔离副本使用这五份 Git 字节重跑，2/2 和 3/3 均通过。建议为这两组发布用提示文件在 `.gitattributes` 定向指定 `text eol=lf`（PaperQuay `v0.14.1` 已用相同方式锁定 `packaging/wrappers/pq` 的 LF 换行以根治 Windows CI 检出导致的校验失败），保留已有提示版本和摘要。再比较 Windows 安装包和 Linux 镜像中的实际资源。这是跨平台资源一致性问题，本轮未发现提示词内容发生更改。[当前 Git 属性](../../.gitattributes) · [表格提示契约](../../backend/table-agent/tests/test_package_boundary.py#L38) · [目录提示契约](../../backend/toc-agent/tests/test_package_boundary.py#L34)

<a id="rules"></a>

## 6. 正则与解析规则专项

本次对 **1,821 个文件**做可重复扫描，**264 个文件、1,213 行**命中定义或调用标记。逐文件、逐行索引在文末，可按文件名直接定位。翻译服务命中 258 行，Node 排版引擎 243 行，Python 渲染服务 234 行，前端 180 行。下表列出做过语义核对的九组规则。其余命中保留定位和所属模块，尚无逐条正确性的结论。

| 口径 | Python | Rust | JS | MJS | TS | TSX | Typst |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 扫描文件 | 799 | 318 | 85 | 19 | 461 | 138 | 1 |
| 命中文件 | 135 | 4 | 55 | 8 | 49 | 13 | 0 |
| 命中行 | 728 | 15 | 269 | 26 | 154 | 21 | 0 |

分母来自 `git ls-files` 中的 Python 生产 entrypoints/foundation/runtime/services、Rust src、问答服务和三个翻译类 Agent 子包、排版 engine、frontend/src、desktop 主进程及 MCP。排除独立测试、声明文件、生成目录及 vendor。同一行多个标记只计一行，Rust 内联测试或注释中的同形文本可能计入。匹配 Python `re.compile/match/fullmatch/search/findall/finditer/sub/subn/split`，Rust `Regex::new/RegexBuilder::new`，JS/TS 的 `RegExp`、字面量赋值及常见字符串匹配方法，Typst 的 `regex(`。变量间接调用、多行分布、动态拼接可能漏计。公式生产规则主要位于 Python 和 TS。`.typ` 源文件的命中量无法反映实际公式处理量。

| 优先 | 可验证的输入与现象 | 修改位置和验收结果 |
| --- | --- | --- |
| 高 · 矩阵 | `$$\begin{matrix}a&b\\c&d\end{matrix}$$` 经过 direct Typst 规整，第二行开头的 `\\c` 变为 `\c`。已直接调用生产函数复现 | 将矩阵、cases 等环境的行分隔保护放到共享规整函数。普通误写的双反斜杠命令仍能修复。生产者和渲染器共用矩阵原文与期望，二次规整字节一致。[公式规整](../../backend/scripts/services/pipeline_shared/direct_typst_math.py#L170) · [渲染端已有保护](../../backend/scripts/services/rendering/layout/inline_content/core/inline_math.py#L99) |
| 高 · 占位偏移 | 文本段 `see [1]and then` 后跟行内公式 `x_{12}`。补空格后仍用旧偏移，已测得公式映射 `original_text` 为 ` x_{12`，恢复时花括号落在公式定界符外 | 在最终字符串建立偏移，或随每次规范化更新映射。补空格 0/1/2 次及两个连续公式都要比对原文、长度、映射和恢复全文。此项影响 placeholder 模式。[保护与切片](../../backend/scripts/services/translation/core/payload/formula_protection.py#L452) |
| 高 · 金额与数学边界 | `$1 - x$` 被平衡检查判为不合法，渲染能提取完整公式。`$$x` 可通过平衡检查，渲染提不到完整块。`Cost $5` 换行后接 `Mass $x$` 还可能误吞正文换行 | 令平衡检查、规整和渲染消费同一套跨度约定。在明确的行内跨度内处理换行。金额、转义美元、残缺块、邻接行内式各有正反例。[金额与平衡](../../backend/scripts/services/pipeline_shared/direct_typst_math.py#L51) · [渲染 tokenizer](../../backend/scripts/services/rendering/layout/text_tokens.py#L110) |
| 高 · 术语重复键 | 前端按上下文保留两条 `cell`，Rust 按小写源串合并。隔离 HTTP 实测 `battery`、`biology` 两个上下文保存后只剩一条。`[A-Z]+` 与 `[a-z]+` 也可能在保存层合并 | 发布明确的重复键语义，考虑模式、原串、上下文，仅对忽略大小写模式折叠。前端预览、Rust 保存/覆盖数、Python 匹配共用夹具。回归旧词表、增量导入、导出和重开。[前端导入](../../frontend/src/js/features/glossaries/import.js#L63) · [服务端键](../../backend/rust_api/src/services/glossaries.rs#L1052) |
| 中 · 阅读器 Markdown | 行内代码包住的 `$x$` 仍可能被抽成公式槽。`$5 and $7` 误提一个公式，`$a$$b$` 在这条路径又可能漏掉两个相邻行内式 | 先分流行内代码和代码围栏，再处理正文定界符。保留 MathJax 和 OCR 常见内侧空格。比对槽顺序和最终 HTML，用于作业 Markdown 预览。[提取顺序](../../frontend/src/js/reader/markdown-math.ts#L41) |
| 中 · 图片说明 | OCR 将含方括号的 `Fig [A]` 转义成 Markdown 说明，下载端的匹配在转义的右括号处结束，无法重写图片地址 | 输入同一条含方括号的 HTML 图片，先走生产转换再走下载重写。输出应保持说明，最终指向可取回的资产。再测无括号的对照项。[生产者](../../backend/scripts/services/ocr_provider/paddle_markdown.py#L69) · [下载消费者](../../backend/rust_api/src/services/jobs/downloads/markdown.rs#L14) |
| 中 · 术语表达式错误 | regex 模式 `rate(` 可保存，运行时编译失败后以不匹配的模式继续，用户只看到术语长期无效 | 以实际执行端的 Python 方言验证。新导入报告行号与错误位置，旧记录保留内容并提示修订。合法 `rates?`、不合法 `rate(` 及 exact 模式同名文字分别验收。[运行匹配](../../backend/scripts/services/translation/core/terms/glossary.py#L154) |
| 中 · 中文宽度 | 23 pt 行宽、10 pt 字号的函数样本，四个“吉”估两行，四个“𠮷”估一行。扩展汉字进入 0.55 em 分支。成品效果与字体有关 | Python 与 JS 共用 Unicode Han 样本。保持原有标点和公式权重，记录估宽与实际版面两组结果。[Python 估宽](../../backend/scripts/services/rendering/layout/chinese_body_fit.py#L99) · [JS 断行](../../backend/rendering-engine/engine/src/text/linebreak.js#L271) |
| 低 · URL 设置 | 合法大写协议 `HTTPS://example.test/v1` 在前端恢复配置时可能被清空，后续载荷省略用户自定义地址 | 使用 URL 解析器规范化，再检查支持的协议。从设置读回到请求序列化验证大小写、空串、首尾空白和非法输入。[设置恢复](../../frontend/src/js/features/workflow/rules.ts#L37) · [构造载荷](../../frontend/src/js/features/workflow/payload.ts#L158) |

**实施次序。** 先把上述输入收为共享黄金夹具，锁定“输入→分段/跨度→规范化→序列化→下游展示”链。版本化约定仅覆盖跨语言共享的格式。提供商私有标签、CLI 进度、受控配置校验、CSS/路径检查等短规则留在所属模块。在下一轮按附录补齐 OCR 标题/页码、表格/目录识别、日志状态提取、LLM 包络与结构化 JSON 的正常和歧义样本。凡已有结构化阶段、schema 或语法解析器的入口，先读取结构字段，正则仅作有测试的兼容路径。验收要求确定性用例全部精确通过，正常样例的转义、顺序、幂等及显式假值保持正确。性能在同机交替跑基线与候选版，固定文本和预热次数，分别报告耗时分位数与误判/漏判数。

<a id="delivery"></a>

## 7. Windows、Linux、依赖与交付

| 优先 | 观察 | 建议与验收 |
| --- | --- | --- |
| 高 · Linux 干净构建 | `docker/Dockerfile.app` 的 Rust builder 只复制 Cargo 文件、`build.rs` 与 `src`，在 `cargo build --release` 前缺 `backend/config/paddle_optional_payload.json`、`backend/config/runtime_assets.json`。两者是 `include_str!` 的编译输入。后续运行阶段 COPY 无法供应早先的 builder。[Dockerfile](../../docker/Dockerfile.app#L15) · [Paddle 常量](../../backend/rust_api/src/job_runner/ocr_flow/paddle_payload.rs#L5) · [资产清单](../../backend/rust_api/src/runtime_assets/manifest.rs#L7) | 按相对布局在 builder 中先复制这两份资源。Linux CI 从干净 checkout 构建 app 与 web、启动空卷、提交本地 fixture、重启同一测试卷并检查历史。该项目以 Linux 自建交付，不需要上传官方镜像 |
| 中 · 服务状态 | Windows 等待问答子进程失败可只记日志，重启返回成功。Linux 同时起 Rust 和 AI，进程等待及健康检查偏重 Rust。现有 capabilities 的问答配置状态可由模型密钥推断。[Windows 启动](../../desktop/main.js#L643) · [桌面重启](../../desktop/src/main/backend-restart.js#L16) · [Linux 入口](../../docker/entrypoint-app.sh#L89) | 兼容期分别显示主 API、问答已关闭/降级、翻译所需资产。退役时清理专用端口、IPC 显示、`requirements-ai-service.txt` 的专用打包引用、Docker 入口及文档。翻译凭据存在不应单独点亮问答。测 API 可用而 AI 已停、整机重启、外部后端复用 |
| 中 · Windows 最终安装包与双轨 Release | 已有类型检查、桌面同步、内置 Python、Typst 及 MCP CJS 测试。配置面板生成命令、bundled server 和拷贝安装的 Skills 仍有独立升级生命周期；现版 `desktop/package.json` 与 `release-desktop.yml` 仅支持单轨 `v*` 覆盖安装。[桌面打包](../../desktop/scripts/prepare-app.mjs#L835) · [发布工作流](../../.github/workflows/release-desktop.yml#L141) · [桌面配置](../../desktop/package.json#L28) | 按 §2.0 将精简版切为独立 `appId`（`com.wxyhgk.retainpdf.lite`）、`productName`（`RetainPDF Lite`）、`userData`（`retain-pdf-lite-desktop`）与安装包名（`RetainPDF-Lite-Windows-${version}-Setup.exe`）；工作流对 `lite-v*` 设 `make_latest: "false"` 并自动附带版本提示与老版 `v5.2.0` 下载链接。Windows 10/11 x64 分验同机安装 `RetainPDF v5.2.0` + `RetainPDF Lite` 共存（确认 `%APPDATA%\retain-pdf-desktop` 零变动、老版检查更新仍停在 `v5.2.0`），再用安装包生成的真实命令做 stdio 握手，由 PaperQuay `v0.14.3` 自动发现并拉起 |
| 中 · 依赖、版本与 CI | Rust/Python 架构检查与 Python requirements 同步本轮已通过。当前 Docker 默认版本参数可能呈现 `local`。现有 PR 门禁有 Rust、部分 Python、前端与桌面校验，要补干净 Linux 构建、Node/Python/随包 MCP 语义对齐及跨仓兼容测试。[CI](../../.github/workflows/rust-api-architecture.yml) · [Compose](../../docker/delivery/docker-compose.yml#L32) · [版本生成](../../frontend/scripts/generate-app-version.mjs#L61) | 发布时从同一版本源生成 UI、诊断和构建信息。外部联调夹具独立于本地 job 数据、真实密钥和用户 profile。按平台记录构建、启动、升级和恢复，失败项可复现。保留必要的字体、适配器样例和 Typed Stage Spec |

**维护范围。** `experiments/` 的归档可单列低优先级事项。仍被测试引用的 Paddle 夹具、旧 reader 链接、转发入口和运行时字体分别找出真实消费者再处理。调优前优先补齐每阶段耗时、页数、重试次数、缓存使用、下载字节数、实际返回的 usage、失败类别与任务轮次。日志沿用现有脱敏协议。这样能从“哪个阶段、哪份产物、哪一次执行”定位问题。

<a id="rollout"></a>

## 8. 分批交付、依赖与决策

下表是按一位熟悉仓库的工程师估算的实施人日，包含实现、夹具和代码评审。能并行的批次可以缩短日历时间。真实长文和安装升级占用的机器时间需另排。迁移数据规模只有在获准清点旧库后才能换算。推荐基线为 **22–39 人日**，PaperQuay 自身的可靠性修复和可选的一键导入另计。

| 批次 | 人日 | 依赖、主要交付与代码归属 | 放行条件及回退 |
| --- | ---: | --- | --- |
| PQ-1　PaperQuay 配套迭代（计划 `v0.14.3`） | 1–2 | 独立于 RetainPDF 代码改造，可最先执行。PaperQuay 侧追加 `RetainPDF Lite`（`retain-pdf-lite-desktop` / `RetainPDF Lite`）动态端口与可执行文件自动发现，收口 §3.3 的 5 项独立修复（含桌面重译 `TRANSLATION_CONFLICT`），按 `docs/RELEASE.md` 预检、提交、推送 `v0.14.3` 标签并发布 Release | PaperQuay `release:preflight` 与 RetainPDF/附件测试全绿；同时兼容老版 `RetainPDF v5.2.0` 与新版 `RetainPDF Lite` 自动发现与拉起；Release CI 绿灯 |
| B0　冻结接口与夹具 | 1–2 | 固定 `legacy/v5.2-full` 分支保护老版；固定 10 条 HTTP、发现、凭据能力、错误形状和附件变体。建立合成 PDF、旧库、正则跨层样本和四档 MCP 目录基准。保留 v5.2.0 客户端与服务端作对照 | 现行及 `v0.14.3` PaperQuay 能命中本地新旧服务或夹具。每个首批问题有失败用例。只增加验收基础，可独立交付 |
| B1　先修会产生错误成果的路径 | 4–7 | 依赖 B0。OCR 负责人修父子分块、缺页及元数据。渲染负责人修选页双栏、横向溢出。翻译负责人修矩阵和占位。MCP 负责人修 glob，各项可独立回归 | 11 页为 10+1，缺页不会发布成功，节选双栏逐页对齐，矩阵/映射精确，兄弟目录零误选。以 fixture 回放对照，按单项回退 |
| B2　作业和翻译恢复 | 4–7 | 依赖 B0。Rust 统一身份占用、取消轮次和可恢复判定，改列表过滤与稳定事件。Python 修去重、尾项 flush、术语和用量指标。先交 correctness，再测负载收益 | 并发提交/取消、重启、10,001 条事件、跨页筛选、尾项中断、同文异境全部通过。旧客户端仍可 offset 轮询。持久化格式增量升级 |
| B3　源文档持有解耦与可选旧库导出 | 2–4 | 依赖 B0，可与 B1/B2 并行。把 `RetainPDF Lite` 内部的 uploads/documents/GC、job 投影与 FTS 写入拆开；因双版安装目录与数据完全隔离，§2.3 的老版清点与通用导出包作为面向 `v5.2.x` 老用户的可选迁出工具，不再阻塞 Lite 首发 | Lite 无 FTS/馆藏表仍可上传、去重、复译、恢复、下载；可选导出工具对 2,001 条会话、source-only、旧截图和分支完整回读 |
| B4　切出 `RetainPDF Lite` 精简界面、MCP 与独立身份 | 3–5 | 依赖 B3 的内部解耦。切首页/两代 reader 去除知识库与问答入口、移除问答侧车与 `requirements-ai-service.txt` 打包、收敛 MCP 目录与 3 套保留 Skills；按 §2.0 切换 `appId`/`productName`/`userData`/安装包名与 `lite-v*` 更新检查通道 | 无问答侧车即可启动、翻译、重渲染、预览、挂回；与老版 `RetainPDF v5.2.0` 同机共存零冲突；老版检查更新仍停在 `v5.2.0`；技能白名单不触碰 PaperQuay 内置技能 |
| B5　交互、排版与规则余项 | 4–7 | 依赖 B0，涉及新主页的部分等 B4。修页码、换文件竞态、单栏恢复、笔记存储、规则与术语差异。产物分代提交和扫描资源预算。低优先级外观及续读可排在核心功能之后 | 键盘/窄屏、失联/重开、旧深链和固定版面样本分别验收。视觉变更逐状态审阅差异。旧基线可回放，保留上一代译品直至成套发布 |
| B6　双轨发布、文档标注与跨平台交付 | 2–4 | Linux builder 两份资源缺失可与 B0 同时修。完整放行在 B1/B3/B4 后。配置 `lite-v*` 工作流 `make_latest: "false"`，更新 README 顶部双版本选择表与新旧 Release 相互提示，验证 Windows 双版共存、Lite 首次安装及 Linux app/web 自建 | PaperQuay `v0.14.3`→`RetainPDF Lite` 自动发现/拉起、PaperQuay→`v5.2.0` 老版兼容、双 MCP 回挂三条路径全通；老版 `v5.2.0` Release 仍为 `Latest` 且直达链接可用 |

如需先发 `RetainPDF Lite` 首个预览/正式版，可优先执行 **PQ-1 → B0 → B1 → B3（内部解耦）→ B4 → B6**，老版 `v5.2.x` 的离线导出工具按需后续补发。Linux 编译输入缺失和 B1 的错误成品也可独立发补丁。**当前所有代码修改、提交推送、PaperQuay 发版与用户旧库迁移均为后续实施动作，尚未动工。**

### 作者已确认的四项关键决策

| 决策 | 已锁定结论 | 影响 |
| --- | --- | --- |
| D1　产品定位与发行模式（已确认） | 采用**同仓双轨 + 独立身份发行 `RetainPDF Lite`**。老版 `RetainPDF`（Classic `v5.2.x`）保留知识库与问答并保持为 `Latest`；新版 `RetainPDF Lite` 专注 PDF 翻译/排版/质检/MCP，独立 `appId`/`userData`/`lite-v*` + `make_latest: "false"`，必须专门下载安装包 | 老用户零被动更新、零数据覆盖，双版本可同机共存；README 与新旧 Release 首页清晰并列两版入口 |
| D2　历史资料如何处理（已确认） | 老版 `v5.2.x` 资料留在原数据目录无损保留；§2.3 通用导出包与按需导入 PaperQuay 退为可选工具，不阻塞 `RetainPDF Lite` 首发 | 大幅降低首发工程量与数据风险，老用户可随时按需迁出或继续使用 Classic |
| D3　什么时候删除物理数据（已确认） | **永不自动删除或改写老版 `v5.2.x` 物理数据**；`RetainPDF Lite` 使用独立 `%APPDATA%\retain-pdf-lite-desktop` 目录 | 彻底消除升级覆写/GC 误删老用户知识库与问答的风险 |
| D4　PaperQuay 是否同步发版（已确认） | **需要同步小版本迭代（计划 `v0.14.3`）**：补齐 `RetainPDF Lite` 自动发现/拉起与 §3.3 的 5 项独立修复（含桌面重译 `TRANSLATION_CONFLICT`），按 `docs/RELEASE.md` 提交推送并发布 Release（当前仅写入计划，待指令后执行） | 新旧两版 RetainPDF 均可被 PaperQuay 免配置自动发现与拉起，桌面重译回归同步根治 |

<a id="verification"></a>

## 9. 本次验证与后续发布验收

### 9.1 已运行

所有主动联调使用隔离配置与临时数据。合成 PDF、假模型、回环 OCR 接收端和本地 SQLite 副本均可独立重建。这里区分现有回归通过、定向样本观察到的错误，以及尚待在发布机器上验证的环节。

| 本次入口 | 结果 |
| --- | --- |
| `python backend/rust_api/scripts/check_architecture.py`、`python backend/scripts/devtools/check_pipeline_architecture.py`、`sync_python_requirements.py --check` | 各退出 0。文档健康检查也在交付前重新执行 |
| PowerShell 下 `cargo build --offline --manifest-path backend/rust_api/Cargo.toml`。同目录 `cargo test --offline --manifest-path backend/rust_api/Cargo.toml --lib api_tests::` | 构建退出 0。HTTP/API 定向集 **80 通过**，另外 412 个用例由该过滤器排除 |
| `backend/python-tests/run_python_tests.py` 定向跑 OCR 契约、normalize spec、Paddle chunk/metadata、本地命令 OCR、翻译 worker、扫描修补 7 个文件 | **66 通过**，退出 0，5 条依赖弃用提示。编排和结构回归为本次证据，真实论文画质另验 |
| 内部 Agent 三个包的 `tests/` 及 `test_translation_agent_repair_pipeline.py` | 翻译 Agent **151/151**、修复 **9/9**。表格 **28/30**、目录 **60/63**，后二者各退出 1。五项失败均定位到 Windows 工作树的提示文件换行，隔离 LF 副本重跑失败项 **5/5**。本轮保留原工作树以便复查 |
| `npm --prefix frontend run typecheck`。前端现行测试入口（Node 并发上限 4）。`desktop-first-run-smoke.mjs` | 类型检查退出 0，**884/884**，首启模拟通过 |
| `node frontend/scripts/visual-check.mjs`，使用与锁定版本匹配的 Chromium headless shell 1228 | **27/27**，27 个状态报告差异 **0.000%**（脚本显示精度），窄屏布局断言通过。只比较已有基线 |
| `node desktop/scripts/run-tests.mjs`。`python -m pytest mcp/test_retainpdf_mcp.py -q`。`node --test mcp/node/test/node-mcp.test.mjs`。`python mcp/install_skills.py --verify` | 桌面 **50/50**、Python MCP **19/19**、Node MCP **8/8**（含 Electron-as-Node），四项 Skills 校验通过，引用 50 个工具名。初次 Node 对齐测试因隔离解释器缺 `httpx` 失败，按仓库 requirements 在临时环境安装后复跑通过 |
| PaperQuay（已于 2027-01-01 在 `0586a51b` / `v0.14.2` 复跑）的 `tests/retainPdfIntegration.test.mjs`、`retainPdfIntegrationFlow.test.mjs`、`retainPdfRecovery.test.mjs`、`retainPdfStageRetryFlow.test.mjs`、`retainPdfUi.test.ts`、`mcpAttachmentLifecycle.test.ts`、`translatedPdfMcp.test.ts`，以及 `libraryTranslatedPdfAttachments.test.ts`、`backendStateSyncAudit.test.ts` | 模拟 HTTP 与恢复 **61/61**（退出 0）；UI、附件预览提交（含 `zh-CN` 默认语言断言）与 MCP **48/48**（退出 0）；译版语言唯一性与 BE-M5 附件可用性缓存失效 **19/19**（退出 0） |
| 真实 Rust 服务 + PaperQuay 的 `probeRetainPdf/requestJson/buildRetainPdfJobPayload/createRetainPdfJob/getRetainPdfJob/getRetainPdfStageActions` | 隔离动态端口上 health 和完整能力可读，上传 11 页，创建 `book`，同键重放取得同一 job ID，阶段接口返回 `job_id/stages`。一次上传已经形成 1 个 document。回环 OCR 端接到整份 11 页后按脚本返回 422，任务进入预期失败态。此次联调覆盖到 OCR 提交和失败查询 |
| 成品/规则专项 | PyMuPDF 合成原译文件实际生成了五页错配双栏。矩阵规整改变行分隔。Node 两种指定目录的 glob 分别漏选、误选。隔离 HTTP 保存双语境术语只剩 1 项，按不存在的 job ID 筛选仍返回 2 项，2,001 条分支消息仅返 2,000 条且缺 head。这些是本次直接观察到的当前行为 |

**复跑入口。** 在独立测试配置、临时数据根和受支持的 Python 3.11 环境中运行。Python 测试另需安装仓库声明的 core/devtools 依赖。MCP 的 Python 和 Node 对齐测试共用安装了 `mcp/requirements.txt` 的解释器。下面两组示例分别用于最初的流水线定向集和 PaperQuay 的集成集。

~~~powershell
# RetainPDF 根目录
$cases = @(
  'document_schema/test_document_contract_v1.py',
  'document_schema/test_normalize_stage_spec.py',
  'document_schema/test_paddle_chunked.py',
  'document_schema/test_paddle_metadata_and_captions.py',
  'document_schema/test_local_command_ocr_driver.py',
  'translation/test_translation_batch_runner_workers.py',
  'rendering/test_scan_inpaint_and_batch_b.py'
) | ForEach-Object { 'backend/scripts/devtools/tests/' + $_ }
python backend/python-tests/run_python_tests.py @cases -q -p no:cacheprovider

# PaperQuay 根目录（v0.14.2 / 0586a51b 复跑入口）
node --test tests/retainPdfIntegration.test.mjs tests/retainPdfIntegrationFlow.test.mjs tests/retainPdfStageRetryFlow.test.mjs tests/retainPdfRecovery.test.mjs
node --test tests/retainPdfUi.test.ts tests/mcpAttachmentLifecycle.test.ts tests/translatedPdfMcp.test.ts
node --test tests/libraryTranslatedPdfAttachments.test.ts tests/backendStateSyncAudit.test.ts
~~~

### 9.2 发布前仍需取得的证据

- **跨产品完整成功链。** 现有 PQ 模拟测试与真实 Rust 的部分联调分别通过。新增一条可重复的完整成功流程，用相同合成输入从 PaperQuay 发起，经本地 OCR/翻译替身和真实渲染得到 PDF，打开标准/双栏附件，停 RetainPDF 服务后从 PaperQuay 再次打开。给退役后的包重复该流程，另验 409 接管、取消中回写和双 MCP 预览提交。
- **平台及历史升级。** Windows 用测试账户/隔离 profile 验 portable 与 NSIS 上一版→候选版，独立目录运行 `npm --prefix desktop run verify-frontend-sync` 后核对最终包。Linux 在 `docker/delivery` 分别执行 `docker compose build --no-cache app`、`docker compose build --no-cache web`、`docker compose up -d --wait`，在空卷与旧版测试卷检查 API 与数据。当前 Linux 结论来自 Dockerfile 与编译期引用，尚无本轮 Linux 构建结果。
- **数据与真实样本。** 在作者认可的旧库副本做清点、全量导出/回读和 GC 演练，真实读屏器核对焦点与播报。经授权的论文、扫描书和长文样本分别核对质量、耗时、Token、内存及磁盘。本轮没有实测的生产性能收益、线上提供商效果、真实旧用户资料迁移成功率或实机升级结论。
- **发版判据。** 已知的错误页、公式损坏、误选文件、不可回读的人工数据、丢失既有附件和平台构建失败任一仍在，就推迟对应改动上线。无关的小修仍可单独交付。发布说明要列出被退役的具体工具与数据取回方式，以及第 3.3 节中实际发生的 PaperQuay 协议变化。

## 附录　生产源码的正则命中索引

索引按仓库路径排序。文件链接指向首个命中，右列列出该文件的全部命中行号。统计范围及语义复核见第 6 节。

<details>
<summary>backend/ai_service · 3 个文件，7 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [retainpdf_ai/agent.py](../../backend/ai_service/retainpdf_ai/agent.py#L36) | 36, 38, 39, 590, 591 |
| [retainpdf_ai/memory/compress.py](../../backend/ai_service/retainpdf_ai/memory/compress.py#L10) | 10 |
| [retainpdf_ai/tools.py](../../backend/ai_service/retainpdf_ai/tools.py#L24) | 24 |

</details>

<details>
<summary>backend/rendering-engine/engine · 48 个文件，243 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [src/fit-model/collision.js](../../backend/rendering-engine/engine/src/fit-model/collision.js#L16) | 16 |
| [src/fit-model/constants.js](../../backend/rendering-engine/engine/src/fit-model/constants.js#L14) | 14, 62, 63, 64 |
| [src/fit-model/content.js](../../backend/rendering-engine/engine/src/fit-model/content.js#L13) | 13, 37, 38, 53, 71, 74, 111, 134, 181 |
| [src/fit-model/document.js](../../backend/rendering-engine/engine/src/fit-model/document.js#L15) | 15, 182, 228, 242, 256 |
| [src/fit-model/fill-policy.js](../../backend/rendering-engine/engine/src/fit-model/fill-policy.js#L44) | 44 |
| [src/fit-model/geometry.js](../../backend/rendering-engine/engine/src/fit-model/geometry.js#L15) | 15, 260 |
| [src/fit-model/index.js](../../backend/rendering-engine/engine/src/fit-model/index.js#L15) | 15 |
| [src/fit-model/line-models/base.js](../../backend/rendering-engine/engine/src/fit-model/line-models/base.js#L14) | 14 |
| [src/fit-model/line-models/css.js](../../backend/rendering-engine/engine/src/fit-model/line-models/css.js#L15) | 15, 68 |
| [src/fit-model/line-models/index.js](../../backend/rendering-engine/engine/src/fit-model/line-models/index.js#L13) | 13 |
| [src/fit-model/line-models/measurer.js](../../backend/rendering-engine/engine/src/fit-model/line-models/measurer.js#L15) | 15, 52 |
| [src/fit-model/line-models/retain.js](../../backend/rendering-engine/engine/src/fit-model/line-models/retain.js#L27) | 27, 52, 54, 56, 92 |
| [src/fit-model/passes/clamps.js](../../backend/rendering-engine/engine/src/fit-model/passes/clamps.js#L13) | 13 |
| [src/fit-model/passes/final-audit.js](../../backend/rendering-engine/engine/src/fit-model/passes/final-audit.js#L13) | 13 |
| [src/fit-model/passes/formulas.js](../../backend/rendering-engine/engine/src/fit-model/passes/formulas.js#L14) | 14 |
| [src/fit-model/passes/justify.js](../../backend/rendering-engine/engine/src/fit-model/passes/justify.js#L23) | 23 |
| [src/fit-model/passes/retain-body.js](../../backend/rendering-engine/engine/src/fit-model/passes/retain-body.js#L42) | 42, 171, 587, 588 |
| [src/fit-model/passes/retain-smoothing.js](../../backend/rendering-engine/engine/src/fit-model/passes/retain-smoothing.js#L31) | 31, 58, 171, 176 |
| [src/fit-model/passes/retain-titles.js](../../backend/rendering-engine/engine/src/fit-model/passes/retain-titles.js#L22) | 22 |
| [src/fit-model/passes/titles.js](../../backend/rendering-engine/engine/src/fit-model/passes/titles.js#L14) | 14, 135 |
| [src/fit-model/rects.js](../../backend/rendering-engine/engine/src/fit-model/rects.js#L13) | 13 |
| [src/fit-model/run.js](../../backend/rendering-engine/engine/src/fit-model/run.js#L14) | 14 |
| [src/fit-model/serialize.js](../../backend/rendering-engine/engine/src/fit-model/serialize.js#L14) | 14 |
| [src/fit-model/tuning.js](../../backend/rendering-engine/engine/src/fit-model/tuning.js#L15) | 15 |
| [src/fit-model/typography-retain.js](../../backend/rendering-engine/engine/src/fit-model/typography-retain.js#L21) | 21, 232, 480, 549, 550, 553, 558, 559, 560, 563, 568 |
| [src/fit-model/widen-policy.js](../../backend/rendering-engine/engine/src/fit-model/widen-policy.js#L35) | 35 |
| [src/fit.js](../../backend/rendering-engine/engine/src/fit.js#L862) | 862, 1317 |
| [src/model.js](../../backend/rendering-engine/engine/src/model.js#L50) | 50, 51, 52, 53, 54, 146, 158, 164, 180, 192, 208, 214, 246, 264, 279, 280, 285, 305, 307, 308, 337, 338, 388, 389, 390, 391, 392, 393, 426, 427, 429, 442, 443, 444, 445, 446, 502, 624, 627, 628, 629, 638, 643, 650, 655, 656, 657, 663, 674, 675, 676, 677, 949, 1260, 1326, 1327, 1328, 1330, 1331, 1332, 1333, 1356, 1605, 1610, 1614, 1632 |
| [src/output/math-stamps.js](../../backend/rendering-engine/engine/src/output/math-stamps.js#L44) | 44, 48, 57, 65, 71, 92, 104, 113, 247, 251, 252 |
| [src/output/math-store.js](../../backend/rendering-engine/engine/src/output/math-store.js#L104) | 104, 105, 111, 134, 138 |
| [src/output/pdf/fonts.js](../../backend/rendering-engine/engine/src/output/pdf/fonts.js#L13) | 13, 21, 38, 71, 108 |
| [src/output/pdf/layout.js](../../backend/rendering-engine/engine/src/output/pdf/layout.js#L154) | 154 |
| [src/output/pdf/pdf-file.js](../../backend/rendering-engine/engine/src/output/pdf/pdf-file.js#L28) | 28, 33, 37 |
| [src/output/pdf/pdf-font.js](../../backend/rendering-engine/engine/src/output/pdf/pdf-font.js#L57) | 57 |
| [src/output/pdf/shaping.js](../../backend/rendering-engine/engine/src/output/pdf/shaping.js#L27) | 27, 30 |
| [src/output/pdf/svg-pdf.js](../../backend/rendering-engine/engine/src/output/pdf/svg-pdf.js#L33) | 33, 34, 66, 68, 70, 78, 84, 183, 184, 185, 190, 198, 223 |
| [src/output/typst-source.js](../../backend/rendering-engine/engine/src/output/typst-source.js#L12) | 12, 18, 19, 20, 21 |
| [src/render.js](../../backend/rendering-engine/engine/src/render.js#L22) | 22, 23, 24, 25, 26, 30, 41, 42, 44, 47, 204, 269, 286, 290, 302 |
| [src/retain/continuation-balance.js](../../backend/rendering-engine/engine/src/retain/continuation-balance.js#L39) | 39, 46 |
| [src/retain/fit.js](../../backend/rendering-engine/engine/src/retain/fit.js#L88) | 88, 90, 111 |
| [src/retain/job-model.js](../../backend/rendering-engine/engine/src/retain/job-model.js#L36) | 36, 135, 137, 165, 177, 179, 203 |
| [src/retain/list-groups.js](../../backend/rendering-engine/engine/src/retain/list-groups.js#L23) | 23 |
| [src/retain/measured.js](../../backend/rendering-engine/engine/src/retain/measured.js#L217) | 217, 224, 413, 434 |
| [src/retain/run.js](../../backend/rendering-engine/engine/src/retain/run.js#L39) | 39, 204 |
| [src/text/linebreak.js](../../backend/rendering-engine/engine/src/text/linebreak.js#L203) | 203, 204, 220, 223, 235, 242, 248, 270, 271, 283, 286, 288, 298, 493, 534 |
| [src/text/mathjax-node.js](../../backend/rendering-engine/engine/src/text/mathjax-node.js#L54) | 54, 60, 85, 87, 91 |
| [src/text/measurer.js](../../backend/rendering-engine/engine/src/text/measurer.js#L72) | 72, 355, 408, 409, 410, 411, 414, 429, 447 |
| [src/text/metrics.js](../../backend/rendering-engine/engine/src/text/metrics.js#L40) | 40 |

</details>

<details>
<summary>backend/rust_api · 4 个文件，15 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [src/job_runner/ocr_flow/paddle_markdown.rs](../../backend/rust_api/src/job_runner/ocr_flow/paddle_markdown.rs#L227) | 227, 266, 282, 291, 301, 310 |
| [src/job_runner/stdout_parser/metric_rules.rs](../../backend/rust_api/src/job_runner/stdout_parser/metric_rules.rs#L9) | 9, 11, 13, 15, 17 |
| [src/ocr_provider/mineru/errors.rs](../../backend/rust_api/src/ocr_provider/mineru/errors.rs#L7) | 7 |
| [src/services/jobs/downloads/markdown.rs](../../backend/rust_api/src/services/jobs/downloads/markdown.rs#L138) | 138, 141, 143 |

</details>

<details>
<summary>backend/scripts/foundation · 1 个文件，6 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [shared/structured_errors.py](../../backend/scripts/foundation/shared/structured_errors.py#L19) | 19, 24, 25, 157, 170, 272 |

</details>

<details>
<summary>backend/scripts/services/document_schema · 15 个文件，71 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [empty_text.py](../../backend/scripts/services/document_schema/empty_text.py#L10) | 10, 78 |
| [formula_number_ocr.py](../../backend/scripts/services/document_schema/formula_number_ocr.py#L48) | 48, 49, 169 |
| [formula_numbers.py](../../backend/scripts/services/document_schema/formula_numbers.py#L24) | 24, 27, 30, 31, 82, 101, 620, 621, 622 |
| [overlap_dedup.py](../../backend/scripts/services/document_schema/overlap_dedup.py#L30) | 30 |
| [page_margins.py](../../backend/scripts/services/document_schema/page_margins.py#L5) | 5, 6, 39 |
| [pdf_text_recovery.py](../../backend/scripts/services/document_schema/pdf_text_recovery.py#L39) | 39, 124, 125, 128 |
| [provider_adapters/paddle/asset_links.py](../../backend/scripts/services/document_schema/provider_adapters/paddle/asset_links.py#L8) | 8 |
| [provider_adapters/paddle/content_extract.py](../../backend/scripts/services/document_schema/provider_adapters/paddle/content_extract.py#L72) | 72 |
| [provider_adapters/paddle/continuation.py](../../backend/scripts/services/document_schema/provider_adapters/paddle/continuation.py#L9) | 9 |
| [provider_adapters/paddle/markdown_match.py](../../backend/scripts/services/document_schema/provider_adapters/paddle/markdown_match.py#L21) | 21, 22 |
| [provider_adapters/paddle/relations.py](../../backend/scripts/services/document_schema/provider_adapters/paddle/relations.py#L10) | 10, 16, 22, 26, 27, 28, 29, 30, 31, 32, 33, 139, 144 |
| [symbol_pages.py](../../backend/scripts/services/document_schema/symbol_pages.py#L39) | 39, 48, 50, 93, 94, 96, 97, 440, 479 |
| [text_flow.py](../../backend/scripts/services/document_schema/text_flow.py#L8) | 8, 9, 10, 11, 12 |
| [toc.py](../../backend/scripts/services/document_schema/toc.py#L5) | 5, 12 |
| [toc_pages.py](../../backend/scripts/services/document_schema/toc_pages.py#L58) | 58, 59, 60, 66, 68, 72, 74, 77, 79, 86, 113, 312, 456, 457, 894 |

</details>

<details>
<summary>backend/scripts/services/mineru · 1 个文件，3 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [document_v1.py](../../backend/scripts/services/mineru/document_v1.py#L23) | 23, 48, 49 |

</details>

<details>
<summary>backend/scripts/services/ocr_provider · 1 个文件，5 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [paddle_markdown.py](../../backend/scripts/services/ocr_provider/paddle_markdown.py#L12) | 12, 13, 14, 15, 19 |

</details>

<details>
<summary>backend/scripts/services/pipeline_shared · 1 个文件，9 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [direct_typst_math.py](../../backend/scripts/services/pipeline_shared/direct_typst_math.py#L24) | 24, 25, 26, 29, 30, 31, 32, 58, 232 |

</details>

<details>
<summary>backend/scripts/services/rendering · 37 个文件，234 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [document/link_relocation.py](../../backend/scripts/services/rendering/document/link_relocation.py#L51) | 51, 52, 54, 61, 63, 297, 305, 319 |
| [layout/chinese_body_fit.py](../../backend/scripts/services/rendering/layout/chinese_body_fit.py#L11) | 11, 12, 13, 14, 62 |
| [layout/fit_decision/planner.py](../../backend/scripts/services/rendering/layout/fit_decision/planner.py#L17) | 17, 46 |
| [layout/font_roles.py](../../backend/scripts/services/rendering/layout/font_roles.py#L60) | 60, 78 |
| [layout/inline_content/complexity.py](../../backend/scripts/services/rendering/layout/inline_content/complexity.py#L7) | 7 |
| [layout/inline_content/core/cjk_text.py](../../backend/scripts/services/rendering/layout/inline_content/core/cjk_text.py#L12) | 12, 17, 20, 29, 34, 35, 37, 38, 39, 40, 41, 42, 45, 68 |
| [layout/inline_content/core/inline_math.py](../../backend/scripts/services/rendering/layout/inline_content/core/inline_math.py#L16) | 16, 23, 28, 31, 34, 37, 38, 39, 40, 41, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71 |
| [layout/inline_content/core/markdown.py](../../backend/scripts/services/rendering/layout/inline_content/core/markdown.py#L14) | 14, 47, 52, 53, 78 |
| [layout/inline_content/fallback/latex_normalizer.py](../../backend/scripts/services/rendering/layout/inline_content/fallback/latex_normalizer.py#L31) | 31, 32, 33, 34, 35, 36, 39, 42, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 59, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 75, 78, 79, 80, 81, 82, 85, 86, 87, 88, 91, 92, 93, 95, 96, 97 |
| [layout/inline_content/fallback/placeholder_markdown.py](../../backend/scripts/services/rendering/layout/inline_content/fallback/placeholder_markdown.py#L15) | 15, 40 |
| [layout/inline_content/fallback/png_renderer.py](../../backend/scripts/services/rendering/layout/inline_content/fallback/png_renderer.py#L139) | 139, 140, 141, 142, 143, 144, 145, 146, 147, 148, 154, 166, 173, 197, 198, 199, 200, 201, 206, 207 |
| [layout/inline_content/math_rules.py](../../backend/scripts/services/rendering/layout/inline_content/math_rules.py#L9) | 9 |
| [layout/payload/capacity.py](../../backend/scripts/services/rendering/layout/payload/capacity.py#L12) | 12 |
| [layout/payload/formula_cost.py](../../backend/scripts/services/rendering/layout/payload/formula_cost.py#L9) | 9, 12, 21, 23, 36, 38, 40 |
| [layout/payload/formula_safety.py](../../backend/scripts/services/rendering/layout/payload/formula_safety.py#L8) | 8, 11, 82, 86 |
| [layout/payload/line_structure.py](../../backend/scripts/services/rendering/layout/payload/line_structure.py#L13) | 13, 14, 15, 16, 17, 18, 19, 24, 107, 119, 121, 189, 247, 250, 260, 279, 303, 308 |
| [layout/payload/suspicious_ocr.py](../../backend/scripts/services/rendering/layout/payload/suspicious_ocr.py#L24) | 24 |
| [layout/payload/text_common.py](../../backend/scripts/services/rendering/layout/payload/text_common.py#L15) | 15, 16, 26, 61 |
| [layout/payload/toc_structure.py](../../backend/scripts/services/rendering/layout/payload/toc_structure.py#L9) | 9, 14, 50 |
| [layout/text_analysis/service.py](../../backend/scripts/services/rendering/layout/text_analysis/service.py#L20) | 20, 23, 169 |
| [layout/typography/baseline.py](../../backend/scripts/services/rendering/layout/typography/baseline.py#L43) | 43 |
| [layout/typography/compactness.py](../../backend/scripts/services/rendering/layout/typography/compactness.py#L49) | 49 |
| [layout/typography/content.py](../../backend/scripts/services/rendering/layout/typography/content.py#L15) | 15 |
| [layout/typography/line_count.py](../../backend/scripts/services/rendering/layout/typography/line_count.py#L51) | 51, 91 |
| [output/rpr/engine_cli.py](../../backend/scripts/services/rendering/output/rpr/engine_cli.py#L122) | 122 |
| [output/rpr/text.py](../../backend/scripts/services/rendering/output/rpr/text.py#L39) | 39, 48, 49, 102, 115, 152, 158, 168 |
| [output/rpr_fit/formula_check.py](../../backend/scripts/services/rendering/output/rpr_fit/formula_check.py#L24) | 24, 44 |
| [output/toc_replace/plan.py](../../backend/scripts/services/rendering/output/toc_replace/plan.py#L187) | 187 |
| [output/toc_replace/text.py](../../backend/scripts/services/rendering/output/toc_replace/text.py#L11) | 11, 12, 13, 130, 146, 151, 159, 172, 185, 233, 271 |
| [output/typst/block_renderer.py](../../backend/scripts/services/rendering/output/typst/block_renderer.py#L30) | 30, 67, 68, 69, 70 |
| [output/typst/overlay_runtime.py](../../backend/scripts/services/rendering/output/typst/overlay_runtime.py#L12) | 12, 13 |
| [output/typst/overlay_source_cache.py](../../backend/scripts/services/rendering/output/typst/overlay_source_cache.py#L14) | 14 |
| [output/typst/repair.py](../../backend/scripts/services/rendering/output/typst/repair.py#L16) | 16, 17, 21 |
| [source/background/extract.py](../../backend/scripts/services/rendering/source/background/extract.py#L50) | 50 |
| [source/items.py](../../backend/scripts/services/rendering/source/items.py#L11) | 11, 12 |
| [source_cleanup/planning/formula_classifier.py](../../backend/scripts/services/rendering/source_cleanup/planning/formula_classifier.py#L12) | 12, 13, 14, 15, 16, 55 |
| [source_cleanup/planning/mixed_content.py](../../backend/scripts/services/rendering/source_cleanup/planning/mixed_content.py#L42) | 42 |

</details>

<details>
<summary>backend/scripts/services/translation · 52 个文件，258 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [artifacts/aggregator.py](../../backend/scripts/services/translation/artifacts/aggregator.py#L19) | 19 |
| [core/context/models.py](../../backend/scripts/services/translation/core/context/models.py#L14) | 14, 19 |
| [core/ocr/json_extractor.py](../../backend/scripts/services/translation/core/ocr/json_extractor.py#L91) | 91, 256, 257, 376, 403, 410, 418, 425, 427, 429, 431, 433 |
| [core/payload/formula_protection.py](../../backend/scripts/services/translation/core/payload/formula_protection.py#L16) | 16, 17, 18, 19, 24, 25, 26, 27, 53, 70, 83, 84, 85, 86, 87, 88, 89, 90, 156, 164, 218, 240, 250, 272, 289, 619 |
| [core/payload/parts/apply.py](../../backend/scripts/services/translation/core/payload/parts/apply.py#L27) | 27, 28, 72 |
| [core/payload/parts/formula_gaps.py](../../backend/scripts/services/translation/core/payload/parts/formula_gaps.py#L10) | 10 |
| [core/payload/parts/group_split.py](../../backend/scripts/services/translation/core/payload/parts/group_split.py#L9) | 9, 10, 11, 14, 29, 51, 151 |
| [core/payload/parts/result_entries.py](../../backend/scripts/services/translation/core/payload/parts/result_entries.py#L7) | 7, 8, 9, 11, 12, 13, 14, 15, 16, 17, 29, 30, 31, 32 |
| [core/payload/parts/units.py](../../backend/scripts/services/translation/core/payload/parts/units.py#L24) | 24, 25, 26, 69 |
| [core/payload/template_contract.py](../../backend/scripts/services/translation/core/payload/template_contract.py#L15) | 15 |
| [core/terms/abbreviations.py](../../backend/scripts/services/translation/core/terms/abbreviations.py#L10) | 10, 31, 34, 92 |
| [core/terms/glossary.py](../../backend/scripts/services/translation/core/terms/glossary.py#L133) | 133, 134, 135, 157, 159, 166, 192, 193 |
| [core/text_rules.py](../../backend/scripts/services/translation/core/text_rules.py#L5) | 5, 10, 11, 12, 16, 21, 22, 23, 24, 25, 26, 33, 34, 35, 36, 37, 40, 41, 42, 47, 48, 49 |
| [llm/placeholder_transform.py](../../backend/scripts/services/translation/llm/placeholder_transform.py#L58) | 58, 59 |
| [llm/providers/deepseek/client.py](../../backend/scripts/services/translation/llm/providers/deepseek/client.py#L62) | 62, 63, 64, 65, 142 |
| [llm/providers/deepseek/translation_client.py](../../backend/scripts/services/translation/llm/providers/deepseek/translation_client.py#L27) | 27, 30, 33 |
| [llm/result_payload.py](../../backend/scripts/services/translation/llm/result_payload.py#L11) | 11 |
| [llm/shared/cache.py](../../backend/scripts/services/translation/llm/shared/cache.py#L30) | 30 |
| [llm/shared/orchestration/common.py](../../backend/scripts/services/translation/llm/shared/orchestration/common.py#L19) | 19, 23, 28, 29, 30, 31, 32, 33, 34, 35 |
| [llm/shared/orchestration/direct_typst_salvage.py](../../backend/scripts/services/translation/llm/shared/orchestration/direct_typst_salvage.py#L82) | 82 |
| [llm/shared/orchestration/segment_parsing.py](../../backend/scripts/services/translation/llm/shared/orchestration/segment_parsing.py#L12) | 12, 40, 64 |
| [llm/shared/orchestration/segment_plan.py](../../backend/scripts/services/translation/llm/shared/orchestration/segment_plan.py#L109) | 109, 145, 178, 179 |
| [llm/shared/orchestration/segment_risk.py](../../backend/scripts/services/translation/llm/shared/orchestration/segment_risk.py#L51) | 51, 128 |
| [llm/shared/orchestration/short_text_retry.py](../../backend/scripts/services/translation/llm/shared/orchestration/short_text_retry.py#L12) | 12 |
| [llm/shared/prompt_protocols.py](../../backend/scripts/services/translation/llm/shared/prompt_protocols.py#L20) | 20 |
| [llm/shared/response_parsing.py](../../backend/scripts/services/translation/llm/shared/response_parsing.py#L7) | 7, 8, 14, 37, 194 |
| [llm/shared/structured_output.py](../../backend/scripts/services/translation/llm/shared/structured_output.py#L10) | 10, 11, 12, 13, 14, 86, 87, 88, 89 |
| [llm/validation/english_residue.py](../../backend/scripts/services/translation/llm/validation/english_residue.py#L23) | 23, 24, 25, 29, 114, 175 |
| [llm/validation/math_safety.py](../../backend/scripts/services/translation/llm/validation/math_safety.py#L8) | 8 |
| [llm/validation/placeholder_tokens.py](../../backend/scripts/services/translation/llm/validation/placeholder_tokens.py#L8) | 8, 9, 10, 11 |
| [llm/validation/protocol_shell.py](../../backend/scripts/services/translation/llm/validation/protocol_shell.py#L6) | 6 |
| [llm/validation/quality.py](../../backend/scripts/services/translation/llm/validation/quality.py#L31) | 31, 32, 288, 290 |
| [llm/validation/self_correction.py](../../backend/scripts/services/translation/llm/validation/self_correction.py#L33) | 33, 42, 65, 66, 67, 73, 74, 77, 78, 81, 82, 85, 86, 89, 90, 93, 97, 101, 102, 105, 106, 112, 113, 116, 168 |
| [llm/validation/text_features.py](../../backend/scripts/services/translation/llm/validation/text_features.py#L6) | 6, 7, 8, 9, 10 |
| [services/agents/review_artifact.py](../../backend/scripts/services/translation/services/agents/review_artifact.py#L118) | 118, 121, 123, 124, 126, 127, 131 |
| [services/agents/tables_stage.py](../../backend/scripts/services/translation/services/agents/tables_stage.py#L19) | 19, 20 |
| [services/context/windows.py](../../backend/scripts/services/translation/services/context/windows.py#L13) | 13, 14, 18 |
| [services/continuation/rules.py](../../backend/scripts/services/translation/services/continuation/rules.py#L7) | 7, 8, 9, 11, 16, 23, 120, 128 |
| [services/memory/constants.py](../../backend/scripts/services/translation/services/memory/constants.py#L19) | 19, 20, 21, 23 |
| [services/memory/filters.py](../../backend/scripts/services/translation/services/memory/filters.py#L21) | 21, 24, 52, 63, 113, 116, 118 |
| [services/memory/text.py](../../backend/scripts/services/translation/services/memory/text.py#L8) | 8, 38 |
| [services/policy/metadata_filter.py](../../backend/scripts/services/translation/services/policy/metadata_filter.py#L10) | 10 |
| [services/policy/payload_rules/legacy_policy_checks.py](../../backend/scripts/services/translation/services/policy/payload_rules/legacy_policy_checks.py#L12) | 12, 13, 14, 15 |
| [services/policy/payload_rules/legacy_policy_mutations.py](../../backend/scripts/services/translation/services/policy/payload_rules/legacy_policy_mutations.py#L77) | 77 |
| [services/policy/reference_section.py](../../backend/scripts/services/translation/services/policy/reference_section.py#L25) | 25, 34, 35 |
| [services/policy/special_blocks.py](../../backend/scripts/services/translation/services/policy/special_blocks.py#L8) | 8, 15, 16, 17 |
| [services/policy/structured_technical_blocks.py](../../backend/scripts/services/translation/services/policy/structured_technical_blocks.py#L9) | 9, 10 |
| [services/policy/verdict.py](../../backend/scripts/services/translation/services/policy/verdict.py#L15) | 15 |
| [services/postprocess/garbled_reconstruction.py](../../backend/scripts/services/translation/services/postprocess/garbled_reconstruction.py#L29) | 29, 30, 31, 32, 33, 34, 35 |
| [services/terms/preserve.py](../../backend/scripts/services/translation/services/terms/preserve.py#L11) | 11 |
| [services/terms/symbol_table.py](../../backend/scripts/services/translation/services/terms/symbol_table.py#L8) | 8 |
| [workflow/execution_runner.py](../../backend/scripts/services/translation/workflow/execution_runner.py#L23) | 23 |

</details>

<details>
<summary>backend/table-agent · 5 个文件，11 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [retainpdf_table_agent/cells.py](../../backend/table-agent/retainpdf_table_agent/cells.py#L15) | 15 |
| [retainpdf_table_agent/json_text.py](../../backend/table-agent/retainpdf_table_agent/json_text.py#L7) | 7, 8, 14, 29, 186 |
| [retainpdf_table_agent/memory.py](../../backend/table-agent/retainpdf_table_agent/memory.py#L67) | 67 |
| [retainpdf_table_agent/output.py](../../backend/table-agent/retainpdf_table_agent/output.py#L10) | 10 |
| [retainpdf_table_agent/validate.py](../../backend/table-agent/retainpdf_table_agent/validate.py#L17) | 17, 18, 19 |

</details>

<details>
<summary>backend/toc-agent · 4 个文件，18 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [retainpdf_toc_agent/context/draft.py](../../backend/toc-agent/retainpdf_toc_agent/context/draft.py#L39) | 39, 40, 42, 195, 197, 198 |
| [retainpdf_toc_agent/context/signals.py](../../backend/toc-agent/retainpdf_toc_agent/context/signals.py#L80) | 80, 81, 82, 89 |
| [retainpdf_toc_agent/match.py](../../backend/toc-agent/retainpdf_toc_agent/match.py#L15) | 15, 16, 17, 18 |
| [retainpdf_toc_agent/validate.py](../../backend/toc-agent/retainpdf_toc_agent/validate.py#L8) | 8, 9, 10, 11 |

</details>

<details>
<summary>backend/translation-agent · 14 个文件，103 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [retainpdf_translation_agent/agent.py](../../backend/translation-agent/retainpdf_translation_agent/agent.py#L59) | 59, 154, 606, 607, 618, 622, 888, 983 |
| [retainpdf_translation_agent/breaks.py](../../backend/translation-agent/retainpdf_translation_agent/breaks.py#L16) | 16, 17, 24, 116, 152 |
| [retainpdf_translation_agent/checks.py](../../backend/translation-agent/retainpdf_translation_agent/checks.py#L11) | 11, 15, 24, 25, 26, 27, 29, 30, 32, 33, 35, 36, 37, 41, 64, 65, 66, 67, 83, 95, 110, 130, 131, 178, 194, 316, 318, 337, 343, 347, 348, 349 |
| [retainpdf_translation_agent/memory.py](../../backend/translation-agent/retainpdf_translation_agent/memory.py#L102) | 102, 103, 324, 333, 334 |
| [retainpdf_translation_agent/reader.py](../../backend/translation-agent/retainpdf_translation_agent/reader.py#L110) | 110, 112, 187, 227, 233, 257, 273, 365 |
| [retainpdf_translation_agent/review.py](../../backend/translation-agent/retainpdf_translation_agent/review.py#L42) | 42, 174, 227 |
| [retainpdf_translation_agent/rewrite.py](../../backend/translation-agent/retainpdf_translation_agent/rewrite.py#L159) | 159 |
| [retainpdf_translation_agent/runner.py](../../backend/translation-agent/retainpdf_translation_agent/runner.py#L63) | 63 |
| [retainpdf_translation_agent/section.py](../../backend/translation-agent/retainpdf_translation_agent/section.py#L64) | 64, 65, 69, 171, 186, 266, 288, 292, 293, 321, 326, 363, 364, 365, 507 |
| [retainpdf_translation_agent/tools.py](../../backend/translation-agent/retainpdf_translation_agent/tools.py#L83) | 83, 85, 98, 99 |
| [retainpdf_translation_agent/translationese.py](../../backend/translation-agent/retainpdf_translation_agent/translationese.py#L12) | 12, 13, 14, 15, 16, 17, 18, 19, 20, 30 |
| [retainpdf_translation_agent/typography.py](../../backend/translation-agent/retainpdf_translation_agent/typography.py#L19) | 19, 20 |
| [retainpdf_translation_agent_engine/agent_flow.py](../../backend/translation-agent/retainpdf_translation_agent_engine/agent_flow.py#L115) | 115, 121, 122, 123, 257, 272, 366, 460 |
| [retainpdf_translation_agent_engine/agent_openai.py](../../backend/translation-agent/retainpdf_translation_agent_engine/agent_openai.py#L26) | 26 |

</details>

<details>
<summary>desktop/src · 6 个文件，21 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [main/desktop-config.js](../../desktop/src/main/desktop-config.js#L382) | 382, 392 |
| [main/desktop-windows.js](../../desktop/src/main/desktop-windows.js#L218) | 218, 219 |
| [main/mcp-integration.js](../../desktop/src/main/mcp-integration.js#L6) | 6, 47, 91 |
| [main/port-occupant.js](../../desktop/src/main/port-occupant.js#L58) | 58, 59, 65, 71, 99, 102, 113, 117, 122 |
| [main/python-runtime.js](../../desktop/src/main/python-runtime.js#L293) | 293, 316 |
| [main/stale-backend-cleanup.js](../../desktop/src/main/stale-backend-cleanup.js#L8) | 8, 58, 60 |

</details>

<details>
<summary>frontend/src · 63 个文件，180 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [js/api/ai.ts](../../frontend/src/js/api/ai.ts#L32) | 32, 153, 264, 286, 292 |
| [js/api/conversations.ts](../../frontend/src/js/api/conversations.ts#L42) | 42, 233, 235, 237, 253, 287 |
| [js/api/http.ts](../../frontend/src/js/api/http.ts#L77) | 77, 80, 94 |
| [js/api/job-images.ts](../../frontend/src/js/api/job-images.ts#L20) | 20, 21, 67, 72, 80, 82 |
| [js/api/library-books.ts](../../frontend/src/js/api/library-books.ts#L30) | 30 |
| [js/config/providers.ts](../../frontend/src/js/config/providers.ts#L126) | 126, 152 |
| [js/config/runtime.ts](../../frontend/src/js/config/runtime.ts#L52) | 52, 66, 67 |
| [js/features/app-update/github-release.ts](../../frontend/src/js/features/app-update/github-release.ts#L6) | 6, 10, 16 |
| [js/features/credentials/deepseek-flow.ts](../../frontend/src/js/features/credentials/deepseek-flow.ts#L17) | 17 |
| [js/features/documents-library/delete-error.ts](../../frontend/src/js/features/documents-library/delete-error.ts#L7) | 7, 8, 9, 14 |
| [js/features/documents-library/document-card-item.ts](../../frontend/src/js/features/documents-library/document-card-item.ts#L43) | 43, 44 |
| [js/features/glossaries/import.js](../../frontend/src/js/features/glossaries/import.js#L15) | 15, 26, 44, 52, 57 |
| [js/features/recent-jobs/runtime-item.ts](../../frontend/src/js/features/recent-jobs/runtime-item.ts#L130) | 130, 131 |
| [js/features/recent-jobs/runtime-patches.ts](../../frontend/src/js/features/recent-jobs/runtime-patches.ts#L374) | 374 |
| [js/features/recent-jobs/state.ts](../../frontend/src/js/features/recent-jobs/state.ts#L170) | 170 |
| [js/features/workflow/budget.ts](../../frontend/src/js/features/workflow/budget.ts#L11) | 11 |
| [js/features/workflow/rules.ts](../../frontend/src/js/features/workflow/rules.ts#L62) | 62 |
| [js/islands/library-search/view-model.ts](../../frontend/src/js/islands/library-search/view-model.ts#L7) | 7 |
| [js/job/artifacts.ts](../../frontend/src/js/job/artifacts.ts#L45) | 45, 66, 137, 138, 158, 179, 184, 268, 280, 297, 324, 329 |
| [js/mock/live-jobs.ts](../../frontend/src/js/mock/live-jobs.ts#L284) | 284 |
| [js/mock/responses.ts](../../frontend/src/js/mock/responses.ts#L85) | 85 |
| [js/reader/ai/answer-enhance.ts](../../frontend/src/js/reader/ai/answer-enhance.ts#L44) | 44, 60, 84, 121, 165, 250, 252, 254, 310 |
| [js/reader/ai/ask-answerer.ts](../../frontend/src/js/reader/ai/ask-answerer.ts#L22) | 22 |
| [js/reader/ai/chat-sessions-view-model.ts](../../frontend/src/js/reader/ai/chat-sessions-view-model.ts#L19) | 19 |
| [js/reader/ai/markdown-answerer.ts](../../frontend/src/js/reader/ai/markdown-answerer.ts#L7) | 7, 8, 9, 10, 11, 17, 18, 26, 27 |
| [js/reader/ai/render-answer-html.ts](../../frontend/src/js/reader/ai/render-answer-html.ts#L33) | 33, 44, 56, 57, 58, 77 |
| [js/reader/ai/sanitize-answer.ts](../../frontend/src/js/reader/ai/sanitize-answer.ts#L5) | 5, 6, 9, 14, 51, 52, 53, 54, 59 |
| [js/reader/markdown-export.ts](../../frontend/src/js/reader/markdown-export.ts#L33) | 33, 34, 35, 38, 69, 81, 87, 90, 169, 170, 171, 173, 174, 176, 210 |
| [js/reader/markdown-math.ts](../../frontend/src/js/reader/markdown-math.ts#L56) | 56, 57, 59, 61, 104 |
| [js/reader/markdown-preview.ts](../../frontend/src/js/reader/markdown-preview.ts#L24) | 24, 30 |
| [js/reader/markdown-render.ts](../../frontend/src/js/reader/markdown-render.ts#L58) | 58, 64 |
| [js/reader/region-interactions.ts](../../frontend/src/js/reader/region-interactions.ts#L302) | 302 |
| [js/runtime/vendor-url.ts](../../frontend/src/js/runtime/vendor-url.ts#L4) | 4 |
| [js/utils/downloads.ts](../../frontend/src/js/utils/downloads.ts#L13) | 13, 133, 141 |
| [js/utils/error-diagnostics.ts](../../frontend/src/js/utils/error-diagnostics.ts#L33) | 33 |
| [pages/home/features/app-update/AppUpdateBanner.tsx](../../frontend/src/pages/home/features/app-update/AppUpdateBanner.tsx#L38) | 38, 41, 42, 43, 44 |
| [pages/home/features/credentials/OcrProviderPanels.tsx](../../frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx#L140) | 140 |
| [pages/home/features/home-ask/HomeAskComposer.tsx](../../frontend/src/pages/home/features/home-ask/HomeAskComposer.tsx#L99) | 99 |
| [pages/home/features/home-ask/HomeAskSidebar.tsx](../../frontend/src/pages/home/features/home-ask/HomeAskSidebar.tsx#L46) | 46 |
| [pages/home/features/home-ask/document-picker.ts](../../frontend/src/pages/home/features/home-ask/document-picker.ts#L106) | 106 |
| [pages/home/features/home-ask/use-home-ask-runtime.ts](../../frontend/src/pages/home/features/home-ask/use-home-ask-runtime.ts#L464) | 464 |
| [pages/home/features/library/detail/use-book-detail-document.ts](../../frontend/src/pages/home/features/library/detail/use-book-detail-document.ts#L149) | 149 |
| [pages/home/features/library/domain/controller.ts](../../frontend/src/pages/home/features/library/domain/controller.ts#L93) | 93, 94 |
| [pages/home/features/settings/mcp-config-builder.ts](../../frontend/src/pages/home/features/settings/mcp-config-builder.ts#L82) | 82, 85, 163, 232 |
| [pages/home/features/status/StatusCardEmbedded.tsx](../../frontend/src/pages/home/features/status/StatusCardEmbedded.tsx#L105) | 105, 117, 118, 119 |
| [pages/home/features/status/merge-snapshot-with-fallback.ts](../../frontend/src/pages/home/features/status/merge-snapshot-with-fallback.ts#L39) | 39 |
| [pages/reader/ReaderAppReactPdf.tsx](../../frontend/src/pages/reader/ReaderAppReactPdf.tsx#L50) | 50 |
| [pages/reader/components/react-pdf/ReaderCloseHome.tsx](../../frontend/src/pages/reader/components/react-pdf/ReaderCloseHome.tsx#L77) | 77 |
| [pages/reader/components/react-pdf/ReaderMarkdownPanel.tsx](../../frontend/src/pages/reader/components/react-pdf/ReaderMarkdownPanel.tsx#L43) | 43, 50 |
| [pages/reader/components/react-pdf/ReaderSelectionToolbar.tsx](../../frontend/src/pages/reader/components/react-pdf/ReaderSelectionToolbar.tsx#L15) | 15 |
| [pages/reader/components/react-pdf/ReaderZoomHud.tsx](../../frontend/src/pages/reader/components/react-pdf/ReaderZoomHud.tsx#L77) | 77 |
| [pages/reader/components/react-pdf/assistant/ReaderConversationBar.tsx](../../frontend/src/pages/reader/components/react-pdf/assistant/ReaderConversationBar.tsx#L49) | 49 |
| [pages/reader/components/react-pdf/assistant/use-reader-ask-runtime.ts](../../frontend/src/pages/reader/components/react-pdf/assistant/use-reader-ask-runtime.ts#L98) | 98, 120, 1180, 1328 |
| [pages/reader/entry.tsx](../../frontend/src/pages/reader/entry.tsx#L77) | 77 |
| [pages/reader/hooks/use-reader-session.ts](../../frontend/src/pages/reader/hooks/use-reader-session.ts#L80) | 80, 94 |
| [pages/reader/hooks/use-reader-text-selection.ts](../../frontend/src/pages/reader/hooks/use-reader-text-selection.ts#L47) | 47 |
| [pages/reader/hooks/use-server-excerpt.ts](../../frontend/src/pages/reader/hooks/use-server-excerpt.ts#L21) | 21 |
| [pages/reader/legacy/ai/answer-view.ts](../../frontend/src/pages/reader/legacy/ai/answer-view.ts#L157) | 157, 197, 201, 205 |
| [pages/reader/legacy/ai/use-reader-ai-chat.ts](../../frontend/src/pages/reader/legacy/ai/use-reader-ai-chat.ts#L27) | 27 |
| [shared/decor/DecorStage.tsx](../../frontend/src/shared/decor/DecorStage.tsx#L46) | 46 |
| [shared/decor/contract.ts](../../frontend/src/shared/decor/contract.ts#L82) | 82, 83, 84, 94 |
| [shared/decor/stage-plan.ts](../../frontend/src/shared/decor/stage-plan.ts#L56) | 56 |
| [shared/navigation/soft-reader.ts](../../frontend/src/shared/navigation/soft-reader.ts#L59) | 59, 60, 89, 90 |

</details>

<details>
<summary>mcp/node · 8 个文件，26 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [src/client.mjs](../../mcp/node/src/client.mjs#L197) | 197, 214, 224, 239, 270, 303, 677 |
| [src/config.mjs](../../mcp/node/src/config.mjs#L228) | 228, 371, 377, 478, 509 |
| [src/helpers.mjs](../../mcp/node/src/helpers.mjs#L65) | 65, 175, 176, 177, 178, 182 |
| [src/protocol.mjs](../../mcp/node/src/protocol.mjs#L18) | 18, 24, 29 |
| [src/tools/artifacts.mjs](../../mcp/node/src/tools/artifacts.mjs#L13) | 13 |
| [src/tools/glossaries.mjs](../../mcp/node/src/tools/glossaries.mjs#L192) | 192, 324 |
| [src/tools/ocr.mjs](../../mcp/node/src/tools/ocr.mjs#L361) | 361 |
| `src/tools/reader_and_ai.mjs`（Lite 版已退役移除） | 359 |

</details>

<details>
<summary>mcp/retainpdf_mcp · 1 个文件，3 行</summary>

| 文件 | 命中行号 |
| --- | --- |
| [config.py](../../mcp/retainpdf_mcp/config.py#L66) | 66, 67, 68 |

</details>
