# Changelog

本文件记录 RetainPDF（[Dongyurocket/retain-pdf](https://github.com/Dongyurocket/retain-pdf)）的用户可见变更与发布历史。

格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [SemVer](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [lite-v1.3.0] - 2027-01-02

### 突破 PaddleOCR 999 页限制与超长文档全链路加固

- **突破 PaddleOCR 999 页硬拦截与统一自动分片准入**：
  - 新增纯数值共享页码解析模块 `PageSelection`（支持 `all`、区间去重排序与越界/逆序拦截）与统一 `PaddleSubmissionPolicy`，官方默认 Paddle 本地上传的 `Book`、`Translate`、独立 `Ocr` 以及指定 `page_ranges` 全部支持有界自动分片（默认 `20 页/片`、`50 MiB/片`），默认开启统一开关 `RUST_API_PADDLE_OVER_999_CHUNKING_ENABLED=true`。
  - 修复 `validate_upload_limit` 在 `max_pages=0` 时反向拒绝所有 PDF 的缺陷，并修正 `env_bool` 对空值/非法布尔环境变量的默认回退；明确拒绝 Paddle 远程链接 + `page_ranges`；保留全局上传限制独立生效与自定义 `RUST_API_PADDLE_BASE_URL` 非分片边界。
  - **根治详情页选页二次裁剪**：文献库详情页勾选「指定页码范围」后仅提交 `ocr.page_ranges`，不再叠加 1-based `translation.start_page/end_page`；后端在创建阶段（消耗 OCR 额度前）统一校验显式翻译范围对有效页数的合法性，同时完整保留合法 MCP 双范围与 `artifact_job_id` 复用语义。
- **单进程 PyMuPDF 批量切片、严格流式合并与确定性 ID 重映射**：
  - 通过 `worker_command` 契约接入单进程 PyMuPDF 批量切片器（`run_split_paddle_chunks.py` / `paddle_chunk_splitter.py`），单次打开源 PDF 流式写出分片并原子发布 `chunks.manifest.json`（支持递归二分、尾注预留字节、旧区间复用、超时/取消终止与 Windows 非 ASCII 路径），替代原先同步逐片重复加载 `lopdf`。
  - 严格校验 `returned == expected_pages` 及 4 条独立总页数/分片数不变量（拒绝少页、多页与末片缺失）；以按分片顺序确定的双命名空间 `(chunk_index, orig_id) -> new_id` 映射替代 `start_page * 1000` 偏移（保留 `null`/`-1` 哨兵）；改为逐片流式写入 `ocr/result.json` 与一次性发布 `md/full.md`（结构化重写 HTML/Markdown 图片引用，不误伤正文；图片按 `(local_page_index, raw_image_key)` 隔离并以并发 4、30s 超时、50 MiB 上限与 SSRF 防护下载）。
- **跨作业内容寻址分片缓存、精准重试与额度保护**：
  - 在 `DATA_ROOT/cache/paddle_ocr_chunks/v1/<scope>/` 实现 7 元规范化缓存、`ocr_ready` → `assets_ready` → `complete` 两阶段落盘校验、进程内 Singleflight 去重、活跃租约保护与后台 TTL/LRU 清理；支持通过 `artifacts.ocr_job_id` 定位原 OCR 子作业实际区间计划，在跨任务/跨重启普通重试时零重复扣费复用已完成分片；多 API Key 无用户隔离时自动隔离为作业私有暂存并同步声明 `supports_resume=false`。
  - 修复 `HTTP 400 + code=10010` 与 `HTTP 429`（含整数秒与 RFC 2822 `Retry-After`）重试短路问题，超过最大退避预算停止早重提；将单文件 submit/poll/download 重试预算彻底分离，轮询与 JSONL 下载失败均优先重试原任务/原 URL 杜绝重复扣费；遇 `12001` 额度耗尽时在持有并发许可期内立即设置全局止损标志阻止排队分片提交，并在 Book/Translate 父任务终态完整保留已保存页数与恢复提示；普通 OCR 重试自动清除上一次强制重跑遗留的 `no_cache` / `force_full_reprocess` / `bypass_cache`。
  - 全局分片进度改为状态求和与高水位单调递增；取消监听接入 RAII `AbortOnDrop`，并在最终流式合并与 Markdown 发布阶段逐片检查取消。
- **超长文档下游渲染防崩、阶段化超时与前端能力协商**：
  - **修复 Windows Typst ≥600 页栈溢出崩溃（`0xC00000FD`）**：将 `source_pages.py` 与 `emitter.py` 的逐页顶层 `#set page(...)` + `#pagebreak()` 改为平铺 `#page(...)[...]` 块（1169 页编译从崩溃降为 0.31s–0.75s），并修复 `pipeline_shared/events.py` `ContextVar` 跨作用域状态泄漏及 `inspect_translation_repair_candidates.py` 四位数页码数值排序。
  - `GET /api/v1/capabilities` 向后兼容新增 `auto_chunking` 细化能力对象；前端落实新旧前后端四象限兼容、文献库入库与 OCR 引擎限制分离、详情页超长文档非阻断提示条以及普通重试（条件复用）/强制重跑清晰文案区分；按实际处理页数与 worker 阶段扩展默认超时预算（Book/Translate 最高 24h、独立 Render 最高 8h、NormalizeOcr 最高 2h）并新增 600s 无进展停滞诊断日志。

### 验证

- **全栈自动化门禁（3,398 passed, 0 failed）**：
  - **Rust 后端**：`cargo build` 0 警告、`cargo test` **650 passed, 0 failed**（含 1169 页 59 片端到端、117 片第 80 片 `12001` 跨重启恢复、3 并发止损竞态、`11,690 items` `reader_regions` 314.6 ms / 4.06 MiB 基准与多 API Key 边界测试）、`check_architecture.py` 通过。
  - **Python 流水线与 MCP**：`run_python_tests.py` **1,731 passed, 2 skipped, 0 failed**（含 1169 页中文路径 PyMuPDF 切片 0.469s / 1.49 MB 峰值堆内存、1169 页真实 `normalize_pipeline` → 翻译 → Typst `overlay`/`typst` 渲染与 501–1000 双语 500 页全链路回归）、`check_pipeline_architecture.py`、`sync_python_requirements.py --check` 与 MCP Python **22 passed** 全部通过。
  - **前端与桌面端**：`frontend` `typecheck` 0 错误、`build` 通过、全量单测 **932 passed, 0 failed**；`desktop` `verify-frontend-sync` 与单测 **63 passed, 0 failed**；Docker `entrypoint-app.sh` Linux 语法校验通过；Codex（Medium）两轮独立源码审计与终验签收 `PASS`。
- **说明**：上述验证基于本地合成 1169 页 PDF 与离线 mock OCR/LLM 服务；Windows 安装包内置 Python 3.11 实机运行、Linux Docker 容器全链路与真实 Paddle 线上配额/跨日续跑随本次 Release 产物交付后在真实环境进一步复核。

[lite-v1.3.0]: https://github.com/Dongyurocket/retain-pdf/releases/tag/lite-v1.3.0

## [lite-v1.2.1] - 2027-01-02

### 实测体验热修与 PaddleOCR 瞬态容错增强

- **API 设置凭据状态如实展示**：修复 PaddleOCR / MinerU / DeepSeek 已保存密钥仍显示灰色「未配置」的误导问题——存在已保存凭据或服务端预配置且尚未点击「检测」时显示绿色 `✓ 已配置`（悬停提示可点击检测连通性），仅真正为空时显示「未配置」，样式严格复用语义 token `--ok`（零字面色值）。
- **全局修复 Tailwind v4 `@utility` 吞掉滚动声明的 5 处滚动容器**：将 `StatusDetailDialog` 任务详情（`.detail-tab-panel`）、`GlossaryEditor` 术语表（`.glossary-editor-scroll`）、历史侧栏（`.recent-jobs-sidebar-body`）以及阅读器批注面板（`.reader-annotations-panel`）和 Markdown 面板（`.reader-markdown` / `.reader-markdown-raw`）从 `@utility` 嵌套块转为普通类选择器并拆分 `::-webkit-scrollbar`，彻底恢复滚轮与滚动条滑动。
- **PaddleOCR 分片/单文件/远程 URL 瞬态错误自动重试与退避**：针对上游偶发 HTTP 500/502/503/504、429 与网络瞬断导致「按当前设置重跑」直接整任务失败的问题，为 PaddleOCR 新增最多 3 次尝试（`2s` / `5s` 可取消退避，每 100ms 检查取消标记）；分片模式仅重试失败分片并完整保留已完成分片与最终合页，轮询瞬断容忍连续 3 次重试，同时登记 `retry_count` 与 `retry_scheduled` 事件；明确鉴权/参数/文件超限错误仍快速失败。
- **书籍详情弹窗终态实时同步**：修正 `mergeBookDetailPayloadWithLive` 合并顺序与 `BookDetailDialog` 实时状态推导，弹窗保持打开期间任务由 `running` 转为 `succeeded` / `failed` / `canceled` 时，外层标题、封面角标与进度条、左侧「对照阅读」按钮与底部提示即时同步更新，不再卡在「翻译中」。

### 验证

- **Rust 后端**：`cargo test` **589 passed, 0 failed, 0 ignored**（新增 15 项 PaddleOCR 分类/分片保留/瞬态 500 恢复/取消回归测试，0 warning）；`check_architecture.py` 通过。
- **前端**：`typecheck` 0 错误、`build` 与桌面同步通过、全量单测 **921 passed, 0 failed**（含 `lite-v121-bugfixes.test.mjs` 与零字面色值守卫）；桌面端 `desktop test` 全通过。
- **真机浏览器（Playwright Chromium）**：实测验证 API 设置 PaddleOCR & DeepSeek 双绿色 `✓ 已配置`、`任务详情 → 事件` 80 条事件滚轮滚动 1000px（`overflow-y: auto`）与术语表 30 条滚动、以及 `BookDetailDialog` 保持打开下从 `running` 实时切换至 `已完成` + 展示「对照阅读」。

[lite-v1.2.1]: https://github.com/Dongyurocket/retain-pdf/releases/tag/lite-v1.2.1

## [lite-v1.2.0] - 2027-01-02

### 线上回归修复、单一「任务历史工作台」重构与收藏夹/多标签分类全栈上线

- **线上高优缺陷彻底修复**：
  - **历史译文产物清单 409 与首页封面缺失根治**：Rust 后端启动新增 `artifacts_json` 幂等迁移，自动归一化 `lite-v1.0.x` 遗留的 Windows verbatim/UNC 与旧目录 `events_jsonl` 绝对路径，读取端对可归一化次级路径原地兼容，不再对历史译文误报 `409 Conflict`；前端 `job-images` 与 `document-card-item` 补齐文档级 `/api/v1/documents/:id/{thumbnail,cover}` 双层回退，杜绝首页封面退化为灰框。
  - **版本更新缓存陈旧修复**：`app-update` 启动读取缓存强校验 `cached.currentVersion === APP_VERSION`，升级后自动驱逐旧版缓存并重算 `hasUpdate`，展示版本号始终钉死实时运行版本（同步桌面桥接）；修正更新红点压字与更新详情模态居中。
  - **全局三段式弹性弹窗壳层与初次设置重构**：修复 `.desktop-dialog` 贴顶不居中，统一「固定顶栏 + 唯一可滚主体 + 固定底栏」三段式布局，彻底解决初次设置弹窗（展开高级参数或切 MinerU）与原地重渲染弹窗在 `1280×760` 下滚轮锁死及保存钮裁出视口问题；初次设置重构为 700px 单列两步清晰引导（OCR + AI 翻译），修复 `.credential-input-row` 三元素换行错位。
  - **设置中心与阅读器确定性缺陷清零**：修复 API「请求控制」核采样 `top_p` 默认值失配空白（归一化 `1.0`）、设置中心滚走 `×` 关闭钮与未吸底保存栏（新增 `SettingsPaneFooter`）、术语表编辑器「语境」列压扁至 3px（弹窗加宽至 `1080px` 并重分 7 列宽）、冷启动 `./runtime-config.local.js` 404；双栏阅读器修复 `60%+` 缩放中缝撞边与左缘裁切、HUD 当前页判定滞后（35% 视口焦点线）、缩放上限对齐 `200%` 与快捷键浮层防溢出、Markdown/批注浮窗高不透明度背板，并新增可选「夜间柔和护眼」滤镜开关。
- **单一「任务历史工作台」IA 重构与审美升级**：
  - 移除冗余顶部单标签「任务历史」栏与底部常驻大胶囊（彻底解决顶栏竖排事故与 `1280×760` 列表遮挡），重构为左侧可折叠轻量化导航栏（`232px ↔ 56px` 及 `<900px` 抽屉）+ 右侧一体化顶栏（含 `Ctrl+K` 搜索、排序、网格/列表切换、批量、刷新与 `+ 新建翻译`）+ 条件式浮动批量栏；暗色主题 `BrandLogo` 改用 `currentColor` 自适应。
  - `BookCard` / `BookListRow` 移除 JS 30 字硬截断改用 CSS `line-clamp-2` / 整行省略、高对比失败红底与清晰勾选框、区分「排队中」与「翻译中（底部细进度条）」、支持悬停快捷条与右键上下文菜单；拆分真正空库态与无匹配筛选态（提供「清空全部筛选」），全部批量/单篇/分类删除替换原生 `window.confirm` 为应用内确认弹窗。
  - 详情弹窗（`BookDetailDialog`）清理 Classic 残留「合集/未知作者」并移除「更多」Tab 重复导出面板，固定右栏最小高度消除切 Tab 跳动，「简介」Tab 嵌入收藏开关、多标签分类管理与 Lite 真实元数据；修复状态卡失败态阶段标红与真实耗时展示。
- **收藏夹（Favorites）与多标签分类（Multi-Tag Categories）全栈实现**：
  - SQLite 无损迁移至 v5（新增 `categories` 与 `document_categories` 多对多关联表及 `documents.is_favorite` / `favorited_at` 列，零触碰 `LITE_RETIRED_TABLES`），删除分类仅清理关联关系、绝不删文档。
  - 新增 `GET/POST/PATCH/DELETE /api/v1/categories`、`PATCH /api/v1/documents/:id/favorite`、`PUT/POST/DELETE /api/v1/documents/:id/categories`、`POST /api/v1/documents/batch`（单事务原子回滚）并扩展 `GET /api/v1/documents` 服务端多标签（`any`/`all`/`__uncategorized__`）、收藏、状态、关键词、排序与 `include_counts` 批量计数（无 N+1 查询）；前端接入乐观更新、失败回滚与撤销提示。

### 验证

- **Rust 后端**：`cargo test` **574 passed, 0 failed**（含老库 verbatim `events_jsonl` 迁移、v4→v5 升级、多标签 CRUD 与批量回滚回归）；`check_architecture.py` 通过。
- **前端**：`typecheck` 0 错误、`build`（4 套 CSS + 3 套 JS）通过、全量单测 **918 passed, 0 failed**（含零字面色值与架构边界守卫）。
- **真机浏览器（Playwright Chromium）**：覆盖 `1440×900` / `1280×760` / `840×760` 与浅色/暗色主题 19 项核心链路实测与全量人工视觉核验，0 `pageerror`、初次设置展开 6 项折叠后滚轮正常且保存钮 100% 在视口内、术语表 7 列完整无横滚、阅读器缩放与 HUD 同步正常。

[lite-v1.2.0]: https://github.com/Dongyurocket/retain-pdf/releases/tag/lite-v1.2.0

## [lite-v1.1.0] - 2027-01-02

### 全栈深度优化：可靠性、排版保真度、翻译质量与 UI/UX 全面升级

- **桌面端冷启动、凭证安全与 Lite / Classic 同机隔离**：
  - **动态端口前置加载与容错**：三页生产入口（`home` / `detail` / `reader` 及软阅读器 iframe）在首次 API 请求前先加载桌面动态端口；桌面配置 IPC 加载失败时阻塞初始化并渲染可重试错误页，不再误发往默认 `41000`；限制 `?api_base=` 仅桌面授权环境生效。
  - **零明文凭证落盘与待重启闭环**：彻底剥离桌面模式写入 `localStorage` 的顶层与嵌套凭证明文影子，主进程 `desktop-config.js` 对 4 类配置对象全递归清洗嵌套敏感键；修复生产入口 `initialDesktopMode` 与首次向导 `firstRunCompleted` 持久化、合并为单次原子 IPC；保存失败完整回滚运行态、支持显式清空（含不可解密密文）；维护后端实际生效快照与外部复用后端持久 `pendingRestartRequired`，消除重复重启。
  - **双轨安全隔离与防误杀**：`GET /health` 免鉴权增量追加 `edition`/`data_root_id`/`instance_id`/`counts_valid`/`runtime_id`，后端启动持有 `<data_root>/.retainpdf-backend.lock` 独占锁；桌面端遇 Classic、身份不完整或 `degraded`/`db=error` 时绝不误杀，自动退避至 `41200+`；`runtime-ports.json` 退出清理强制校验单实例锁、`pid` 与随机 `runtime_id`；发布工作流补齐标签轨道与安装包身份强校验。
- **Rust 后端状态机、进程树治理、脱敏与 MCP 安全发现**：
  - **强删防复活与 OCR 子任务隔离**：外部请求统一禁止 `-ocr` 后缀，`create_ocr_child_job` 改用无覆盖 `INSERT`；强删引入短事务 `deleting_documents` 删除资格锁、父子/文档归属校验，确认进程退出前保留 `pid` 防止二次强删绕过，PID 启动注册被拒立即终止进程；解除 Lite 历史 `favorites` 删锁。
  - **Windows 进程树与可靠性**：Worker 接入 Windows Job Object（`KILL_ON_JOB_CLOSE`）+ `CREATE_NO_WINDOW` + `pid_created_at` 持久化与归属校验（重启恢复绝不误杀未登记进程）；辅助 Python 进程补齐 `kill_on_drop`、超时与限流，AI 诊断移出 `job_slots`；取消事件补发与静默进程监听；非 UTF-8 管道容错、`shutdown_noise` 归属与新鲜度严检、`stdout_parser` 解耦 MinerU、multipart 1 MiB 限额、`events_jsonl` 归一化、`IMMEDIATE` 孤儿清理事务、按任务清理互斥、`markdown` `canonicalize` 防逃逸；运行时资产按 `asset_id` 顺序加锁、不截断心跳检错、不可变版本目录原子切换与 HTTP Range 206 续传。
  - **ADR-0008 全链路脱敏与 MCP 零泄露发现**：补齐 `job_events`（SQLite + JSONL）、`stage_detail`/`failure`/`runtime`/`translation.options`、AI 诊断与 `replay` 错误路径全脱敏，`session_ocr_secrets` 绑定 `(job_id, execution_generation)` 并在终态清理；PDF 下载补 `Cache-Control: no-store`（保留 Range 206）；410 响应增量补齐结构化 `error` 信封；MCP Node/Python 先免鉴权验证 RetainPDF 特征 `/health` 再传 API Key，冷启动与重发现失败均 0 次向未验证地址发鉴权请求，重建单文件 `server.cjs`（174.9 KB）。
- **排版保留与 PDF 渲染质量升级**：
  - **双语模式、原地重渲染与选页原子一致性**：修复 `render_mode="dual"` `fast_save` 崩溃、左栏原件引用与双栏内部链接偏移/左栏注释；原地重渲染实现源清理（Layer 1）与版面/字体（Layer 2）分层缓存失效与 `cache_tier` 隔离；`RenderPageMap` 新增 0 基索引统一驱动目录/符号替换、链接重定位与 `reader-layout` 显式双索引；TOC 擦除失败回流、单代次 `staged_render_publish` + `rendered/reader-layout.previous`/`.absent` + `render_config.previous.meta.json` 跨引擎原子回滚，链接/布局后处理异常触发整组回滚。
  - **源清理、公式与中文排版拟合**：`preserve_line_breaks` 多行分支接入 `cmarker`/`mitex` 二分拟合；Typst 公式降级改用纯 Unicode 数学符号并二分定位坏块；Windows 路径 POSIX 化与跨盘符暂存、矢量兜底遮盖与 `typst_fill` 修复、overlay 逐页回退透传遮盖；`pikepdf_text_strip` 修正 CTM/Tm 缩放、不可靠 CID 字宽保守保留+遮盖兜底、跨栏续删与 `q_depth==0` 保护、三线表/分数线与含 `\text{...}` 公式保护；修复 `\left`/`\right` 与 `tabular`/`\textbf`/`\mbox` 归一化；改进 `chinese_body_fit`、TOC 缩字、标题扩展、`plain` 拟合、`leading_fit` 与碰撞阈值，保护浅色高亮框与彩色标题，支持局部公式重排与统一并行 `deadline`。
- **翻译质量与 OCR 归一化升级**：
  - **MinerU 覆盖率与严格导出门禁**：修复 MinerU 5 类块（标题/图注/表注/图表脚注）漏译与 `ref_text` 误译，新增普通学术脚注可配置开关；死信与长段部分失败建立持久阻断标志（不被后续清洗或历史修复标志绕过），`cleanup_policy` 放行 `partial_export_marker` 消除部分导出双层重影；翻译缓存改为保护态 `<t1-xxx/>` 存储、升版隔离脏缓存并补齐 `bypass_cache`/`extra_body`/Prompt/表格与 Agent 术语指纹。
  - **译文精度与后处理收口**：角色化残留校验、`response_parsing.py` 修复 JSON LaTeX 控制字符同时保护正文与双货币 `$100...$200` 区间、`first_word` 续接判定与公式权重/单调锚点切分、平衡括号公式保护与防 `<t1-xxx/>` 泄漏、术语表空 target `preserve` 与 Agent `LOCKED` 强制约束、双栏阅读顺序上下文、抽离 `services/document_schema/postprocess.py` 统一后处理与 `SUB_TYPE_CLASS` 补全。
- **UI 美观度、CSS 瘦身与全链路交互体验**：
  - **暗色主题、浮层修复与设计系统统一**：修复 `night` 皮肤不可读色值并将 `css-color-literals-baseline.json` 归零至 `0`；修复详情页 Radix Portal 事件流样式与滚动链、`ReaderFab` 300px 矮窗双轴钳制；统一 Windows 原生字体栈、弹窗/按钮 Token 与 `--z-*` 阶梯、三页同步防 FOUC 脚本；拆包 `mojia.css` 并移除 Lite 已退役死样式，CSS 包 Gzip 体积削减 **17.4%–56.5%**。
  - **状态隔离与交互护栏**：彻底解决 `BookDetailDialog` 跨书状态/二级详情串台、React 无限更新循环与历史查看中断后台轮询；修复阅读器 `fileCache` Worker detach 重试失败、隐藏栏虚拟化、缩放锚点与 1.5×/canvas 硬上限；清除残余 410 调用、统一 Rust 错误码中文映射、补齐高代价操作应用内确认弹窗、设置 `dirtyTabs` 放弃还原、PDF 拖拽上传、如实标注实验性表格 Agent 产出说明与 `DetailApp` 自动刷新。

### 验证

- **全栈自动化门禁（3,419 passed, 0 failed）**：Rust `cargo test`（**564 passed**）+ `check_architecture.py`（5 类守卫含 `books.rs` 精确基线）；Python `run_python_tests.py`（**1,696 passed, 2 skipped**）+ `translation-agent`（**153 passed**）+ `check_pipeline_architecture.py` + `sync_python_requirements.py --check`；MCP Python（**22 passed**）+ Node（**10 passed**，`server.cjs` 174.9 KB）；Frontend `typecheck`/`build`/`test`（**911 passed**）；Desktop `verify-frontend-sync`/`test`（**63 passed**）；`git diff --check HEAD` 退出码 `0`。

[lite-v1.1.0]: https://github.com/Dongyurocket/retain-pdf/releases/tag/lite-v1.1.0

## [lite-v1.0.1] - 2027-01-01

### 修复

- **修复 Lite 首页任务历史加载报 `读取图书馆失败，请稍后重试。(410)`**：Lite 后端已退役 `/api/v1/library/books*`（返回 `410 Gone`），但前端首页在库中存在带 `active_job_id` 的文档时仍请求该旧接口导致列表无法加载。现将 `fetchJobList` 补齐 `job_ids` 查询参数透传，`fetchLibraryBookList` 统一改走 `GET /api/v1/jobs?job_ids=...`，并清理封面/缩略图候选列表中已退役的 `library/books/:job_id/{thumbnail,cover}` 旧路径。
- **补充回归测试与环境隔离**：新增前端回归锁校验 `/api/v1/jobs?job_ids=` 在 `/api/v1/library/books` 返回 `410` 时的完整加载与卡片映射流程，并隔离 `RecentJobsLibrary` 错误态单测对本机 `127.0.0.1:41000` 服务的外部网络依赖。

[lite-v1.0.1]: https://github.com/Dongyurocket/retain-pdf/releases/tag/lite-v1.0.1

## [lite-v1.0.0] - 2027-01-01

### RetainPDF Lite 独立纯翻译版（双轨发布 · 零覆盖老版 `v5.2.0`）

- **双轨独立发行与更新隔离**：保留 `legacy/v5.2-full` 分支及 `v5.2.0` 为仓库 `Latest`，老版用户不受影响且不会收到推送；`RetainPDF Lite` 使用独立安装身份（`appId: com.wxyhgk.retainpdf.lite`、`productName: RetainPDF Lite`、`userData: %APPDATA%\retain-pdf-lite-desktop`、`RetainPDF-Lite-Windows-1.0.0-Setup.exe`）、独立标签轨（`lite-v*`、`make_latest: "false"`）与独立更新检测，支持与老版 `RetainPDF v5.2.0` 同机并存、零数据覆盖。
- **聚焦 PDF 排版翻译核心与移除内置知识库/AI 问答**：
  - **Rust API**：停写 `blocks_fts` 索引，退役 `/api/v1/ai/*`、`/api/v1/search`、`/api/v1/favorites*`、`/api/v1/collections*`、`/api/v1/library/books*` 等馆藏/问答路由（返回结构化 `410 Gone / feature_retired`），保留全部 10 条 PaperQuay HTTP 契约与源文件去重/复译路由；`/api/v1/capabilities` 新增 `edition: "lite"` 与 `ai_service.retired: true`。
  - **前端与桌面端**：首页收口为上传与任务历史，现代/旧阅读器去除 AI 问答与馆藏收藏入口，保留双栏原译对照、Markdown、区域、批注与下载；桌面端与 Docker 移除 `ai_service` 侧车及 `requirements-ai-service.txt` 打包。
  - **MCP 与 Skills**：Python / Node / `server.cjs` 统一收敛为 **42 工具**（`readonly` 28 / `standard` 40 / `full` 41 / `full+raw` 42，移除 8 项馆藏/问答工具），优先发现 `retain-pdf-lite-desktop` 并向下兼容 Classic；保留 3 套 Lite Skills（`retainpdf-translate`、`retainpdf-quality-and-rerender`、`retainpdf-ops-and-glossary`），补齐 PaperQuay `v0.14.2+` 预览确认与 `zh-CN` 语言契约，白名单安全退役 `retainpdf-library-and-qa`。
- **全栈正确性、恢复力与排版/规则修复**：
  - **成品与规则（B1/§6）**：修复选页双栏 PDF 原译页错配（Rust `--page-map` 穿透 + Python 自动检测与显式映射）、Paddle 父子任务大书 10+1 分块断链与缺页/多行 `dataInfo` 元数据错位、Node MCP 批量 `glob` 跨兄弟目录误选、`rpr_fit` 横向溢出（`overflow_right_pt`）漏报、Direct Typst 矩阵 `\\` 换行破坏、公式占位偏移漂移、金额与数学定界统一、阅读器 Markdown 行内代码/`$5 and $7`/`$a$$b$` 解析、图片说明转义括号重写、术语 `(mode, source, context)` 重复键对齐与正则校验、CJK Extension B–G 宽度估算及大写 `HTTPS://` URL 规范化。
  - **作业与翻译恢复（B2）**：原子化 `runtime.job_id` 占位与 409 冲突检测、幂等表崩溃恢复、`execution_generation` 取消/重跑代际防覆盖、SQL 分页前过滤（`q`/`job_ids`/`provider`）、组合事件去 10,000 行截断、ZIP 缓存分径与流式 multipart 上传、同文异境去重、尾重试批计数断点 flush、按单元统计术语采用率及 DeepSeek 空流补偿 Token 记账。
  - **UX、布局与平台交付（B5/B6）**：修复“不使用术语表”误清选页、文件切换进度竞态、能力探测态区分、双栏独立加载与错误重试、本地损坏笔记保护与剪贴板错误提示、RPR↔Typst 分代提交、扫描修补空间聚类防内存膨胀、`.gitattributes` 锁定 `table-agent`/`toc-agent` 提示文件 LF 换行，以及 `docker/Dockerfile.app` Rust builder 补齐编译期资源文件。

[lite-v1.0.0]: https://github.com/Dongyurocket/retain-pdf/releases/tag/lite-v1.0.0

## [v5.2.0] - 2026-12-22

### 全权 MCP Server v2 与外部 Agent Skills 体系

- **后端与桌面端零明文凭证与能力元信息补口（P0/P1）**：桌面端配置与启动环境（`desktop/src/main/{desktop-config,backend-env,runtime-ports}.js`、`desktop/main.js`）同步向内置 `retainpdf-ai` 发布 `RETAIN_AI_LLM_API_KEY`（未单配时自动回退复用 `RETAIN_TRANSLATION_API_KEY`，`backend/ai_service/retainpdf_ai/config.py` 同步兜底）；`GET /api/v1/capabilities`（`backend/rust_api/src/services/capabilities.rs`）增量暴露脱敏 `defaults`（默认 OCR Provider、翻译模型、端点、渲染引擎）与 `ai_service` 就绪元信息；`runtime-ports.json` 增补 `app_version`、`data_root` 与 `mcp_compatible: true`，全链路严格遵循 ADR-0008 零明文密钥泄露。
- **Python MCP Server v2 全能力包化升级**：将原 18 工具脚本重构为 `mcp/retainpdf_mcp/` 模块包并保留 `mcp/retainpdf_mcp.py` 兼容入口；覆盖 8 大领域共 **49 个核心工具 + 1 个显式开关逃生舱（`retainpdf_api_request`，共 50 上限）**、**4 个只读 Resources** 与 **3 个预设 Prompts**，覆盖能力探测、运行时资产下载、Provider 校验与 DeepSeek 余额、批量翻译、原地重渲染与阶段重试、逐块译文诊断与单块重放、OCR-only 流水线、双语对照 PDF/页级预览图/阅读器 bbox、术语表 CSV/XLSX 全生命周期 CRUD、文档/合集/收藏/FTS5 全文检索与 AI 多轮会话；内置零配置动态端口探测与断线重探、白名单 `credential_ref` 自动优先、三级权限 Profile（`full` 49 / `full --allow-raw-api` 50 / `standard` 47 / `readonly` 34）、标准 `ToolAnnotations` 与 `confirm=true` 防误删预检闸门。
- **零依赖单文件 Node MCP（`server.cjs`）随桌面安装包分发**：新增 `mcp/node/`（纯 Node 20+ 内置 API 零外部运行时依赖），通过 `mcp/node/build.mjs` 使用 `esbuild` 打包为 ~197 KB 单文件 `server.cjs`，与 Python MCP v2 保持 50/50 工具、Schema、注解、Resources、Prompts 与权限策略 100% 对齐；`desktop/scripts/prepare-app.mjs` 与 `desktop/package.json` 已将 `retainpdf-mcp/server.cjs` 与 `skills/` 纳入 `extraResources` 打包，Windows 安装包用户可直接通过 `ELECTRON_RUN_AS_NODE=1` 零外部依赖运行本地 MCP。
- **外部 Agent Skills 套件与桌面设置中心「MCP 与 Skills」面板**：新增 `skills/retainpdf-{translate,quality-and-rerender,library-and-qa,ops-and-glossary}/` 四套面向 Antigravity / Claude Code / Codex / Proma / Cursor 的场景化 Skills（含 PaperQuay 联动范式与参数速查）及 `mcp/install_skills.py` 一键安装/校验工具；前端设置中心新增「MCP 与 Skills」标签页（`McpIntegrationPanel.tsx`、`mcp-config-builder.ts`、`desktop/src/main/mcp-integration.js`），支持实时连接与凭证就绪状态展示、按客户端与权限 Profile 一键复制 JSON/TOML 配置片段、一键打开与安装本地 Skills。

### 验证

- Rust 与 Python 后端：`cargo test`（**492 passed, 0 failed**）、`backend/ai_service` pytest（**42 passed, 0 failed**）、`python backend/rust_api/scripts/check_architecture.py`、`check_pipeline_architecture.py`、`sync_python_requirements.py --check` 与 `check_docs_health.py` 全部通过。
- MCP 与 Skills：`pytest mcp/test_retainpdf_mcp.py -v`（**19 passed**）、`node --test mcp/node/test/node-mcp.test.mjs`（**8 passed**，50/50 工具契约与 Electron-as-Node 验证通过）、`python mcp/install_skills.py --verify`（4 个 Skills、50/50 工具精确对齐）；隔离实例真实 stdio JSON-RPC 端到端实测通过（Python MCP v2 36 次工具调用 + Node `server.cjs` Electron-as-Node 4 会话 43 次工具调用，0 失败、零密钥泄露）。
- 前端与桌面端：`RETAIN_PDF_VERSION=5.2.0` 下 `frontend` `typecheck`、`test`（**884 passed, 0 failed**）、`visual:check`（**27/27** 差异 `0.000%`，含新增 `settings-mcp` 状态），以及 `desktop` `npm test`（**50 passed, 0 failed**）与 `verify-frontend-sync`（`APP_VERSION = "5.2.0"`、`desktop-first-run-smoke`、`desktop frontend bundle check`）全部通过。

[v5.2.0]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.2.0

## [v5.1.0] - 2026-12-21

### 扫描件遮盖与排版增强

- **纯 Pillow 零依赖扫描件遮盖升级（Tier 0 + Tier 1）**：扫描/图片背景页主链路引入局部 160 dpi 裁剪修补（`scan_inpaint.py`），通过整环统一极性 Coons 双线性渐变背景重建、`<= 6px` 细线表格线/图框保护、文字墨迹膨胀羽化及相邻块即时回贴，显著改善漏遮、啃表格线与硬边色差补丁感；同步修复条带扫描页路由漏判、`fill.py` 取色 5 处缺陷、Typst 盖块裁回内框与双层叠涂回字框、`formula_guard` 启用 `text_rects`、伪可编辑扫描件放行 `ocr_crop` 公式补号，以及 `rpr_fit` 保留完整 LaTeX 公式。
- **OCR 重复图注去重与排版碰撞治理**：归一化新增同页重叠重复 OCR 块去重（`overlap_dedup.py`，四道门禁防误删并取并集 `A ∪ B`），消除 PaddleOCR 嵌套重影图注；新增双语图注括号副标题字号对齐（不合并块、豁免 `(a)` 子图标签）；修复统一字号扁框正文严重超框碰撞仍跳过缩字、以及合成过宽 `preserve_lines` 图注槽造成中间大白缝的问题。

### 翻译质量与 Token 降耗

- **参数穿透与多模型适配**：修复 `timeout_seconds`、`max_retries`（修正 `0/1` 重试语义反转）与 `temperature`（公式/结构化块锁定 `0.0`、正文尊重配置、OpenAI `o1`/`o3`/`o4`/`gpt-5` 推理模型自动豁免）穿透失效；`reasoning_effort="disabled"` 改为按协议/厂商映射（不再直发非法字面量）；全链剥离 `<think>...</think>` 思考过程、流式补 `include_usage`、进程内缓存 `json_schema` 能力回退。
- **质量防误杀与成本削减**：收紧响应协议壳正则（消除正文含 `decision`/`translations` 误报）与 `salvage_reasoning_leak` 原文对照护栏；补齐 `direct_typst` 硬术语占位校验、滑窗半译残留检测与货币 `$` 转义；精简 System+User 重复指令并将动态术语/缩写统一移入 user 侧保前缀缓存；停用接续组盲猜双份 JSON 输出、默认统一 `batch_size=1`、排除 `allow_partial_export` 出请求体、删除非 DeepSeek 任务下静默切往 `api.deepseek.com` 的逻辑。

### 设置中心精简、安全打包与架构加固

- **设置断链修复与界面瘦身**：修复前端留空默认填官方 `paddle_api_url` 导致静默废掉本地自动分片与 `>100MB` 豁免；收紧 `workers=0` 自动并发（官方 `64` / 公网第三方 `16` / 本地 `4`）；重翻显式透传 `bypass_cache: true`；隔离桌面/前端 `translationOptions` 双 schema 冲突；前端淘汰 5 项死配置（`classify_batch_size`/`precise`/`toc_context="rules"`/`MinerU extra_formats`/`compile_workers`）与 3 项死别名，收口唯一「自定义翻译规则」，折叠工程微调项并明确标注实验性高消耗 Agent。
- **Rust API 热点与竞态加固**：读路径移除 `repair_trailing_jsonl` 写截断竞态、JSONL 写入改为 O(1) 末字节检查；stdout 500ms 节流与 64 KiB 截断且非终态跳过全量产物 `stat`/重插；失败上传即删孤儿目录；去重压缩副本并流式写入；排队改为异步 `Notify`、派生制品迁入 `spawn_blocking` 并兼容 Windows `qpdf.exe`；Unix 增补 `SIGTERM` 优雅停机。
- **安全打包瘦身、Docker/MCP 与文档治理**：桌面与 Docker 打包补白名单过滤（杜绝本地 `.env`/`devtools`/`tests` 泄漏）并消除重复打包的 **51.6 MB** 字体；修复 `desktop/main.js` `appRoot` 崩溃与并行启动；补齐 Docker 下 Agent 与 `ai_service`、修复 MCP 端口重探/连接复用/`mineru_token` 与 `ai_service` SSE 断连取消；删除废弃 `frontend-react/`；精简并同步全仓 30+ 篇现行文档与健康检查门禁。

[v5.1.0]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.1.0

## [v5.0.11] - 2026-12-19

### 翻译与排版

- PaddleOCR-VL-1.8 默认关闭跨页重组、跨页合表和标题层级重建，保留已保存的显式选择。
- 任务状态卡支持按当前设置或原任务快照重跑，提交前可核对页码范围、OCR、翻译和排版参数。新任务保存原始选页范围，避免重跑扩大到整本。
- 修复内页正文被误判为首页信息的问题，保护重复页眉和页边 DOI。可从文本层恢复符合条件的独立空段，疑似跨页倒并仅记录诊断。
- 改进公式编号配对和连字图引用定位，按翻译单元与拆分成员分别检查截断，并增加题注和原文清理诊断。
- 流式翻译正常结束却没有返回内容时，在现有重试预算内最多补偿一次。

[v5.0.11]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.0.11

## [v5.0.10] - 2026-12-18

### 修复与工程加固

- **修复流水线阶段契约、任务取消竞态与重启恢复死角**：
  - **恢复 Worker 退出产物完整性校验**：`backend/rust_api/src/job_runner/process_contract.rs` 的 `WorkerContract::from_command` 改为跳过 `-u` 等 Python 标志并识别 Console 入口（含 `.exe`），修复生产 `translate`/`render` 及 Console 模式命令落入 `Unknown` 导致产物契约被静默跳过的问题。
  - **加固任务取消传播与防复活守卫**：`ocr_flow` 调用 `execute_process_job` 透传 `parent_job_id`，`translation_flow` 在 OCR 完成后复核父取消，`process_runner/startup.rs` 与 `wait_for_runtime_assets` 返回后先查取消再落 `Running`；同时在 `job_runner/cancel_registry.rs` 统一 `is_job_canceled` 与 `mark_job_canceled`，收敛 7 处分散手写分支。
  - **修复取消响应失真与阶段投影错误**：`services/jobs/facade/command/control.rs` 的 `cancel_submission` 返回落库真实状态（避免竞态已完成的任务被伪造为 `canceled`）；`services/jobs/stage_view.rs` 修正已取消任务不再把 `ocr`/`translation`/`render` 全部投影为 `failed`。
  - **回收重启后遗留 `queued` 孤立任务**：`backend/rust_api/src/app/state_recovery.rs` 在启动恢复时同步回收滞留的 `queued` 任务，避免服务重启后永久卡死并阻塞后续重试与桌面空闲热重启。
  - **修复快队列翻译收尾竞态误报早退**：`backend/scripts/services/translation/workflow/batch_runner.py` 在 `result_queue.get(timeout=0.5)` 超时且全部 worker 完成时先 `get_nowait()` 排空末批结果再判早退，消除 100% 完成的翻译在末批边界误报 `RuntimeError` 的风险。
- **模块深化与架构治理**：
  - **前端可选运行资产安装模块深化**：新增 `OptionalAssetInstallControl.tsx` 统一 `rpr_fit` 与 `scan_ocr` 的按需安装状态机与进度 UI，移除 `SettingsHubDialog.tsx` 3 个未引用死图标，保持全部 26 项视觉基线零差异。
  - **领域术语表与 ADR 校准**：校准 `GLOSSARY.md`（补齐 `Runtime Assets` 可选资产、`Capabilities`、`credential_ref`、`policy.translate`、`Translation Manifest`、`fast-queue`/`slow-queue`），新增 `doc/adr/0008-credential-redaction-and-allowlisted-credential-ref.md`。

### 验证

- Rust：`cargo check --tests`（0 警告）、边界单测（tar PAX/GNU 元数据安全、长文档超时缩放、`process_contract`、`cancel` 竞态、`stage_view`、启动恢复与预取消守卫）全绿；`python backend/rust_api/scripts/check_architecture.py` 通过。
- Python：`test_translation_batch_runner_workers.py`（`21 passed`）与翻译全套（`750 passed, 1 skipped`）通过；`check_pipeline_architecture.py`、`sync_python_requirements.py --check` 与 `check_docs_health.py`（272 篇文档零死链）全部通过。
- 前端与桌面端：`RETAIN_PDF_VERSION=5.0.10` 下 `frontend` `typecheck`、`test`（`870 passed, 0 failed`）、`visual:check`（`26/26` 差异 `0.000%`），以及 `desktop` `npm test` 与 `verify-frontend-sync`（`APP_VERSION = "5.0.10"`、`desktop-first-run-smoke`、`desktop frontend bundle check`）全部通过。

[v5.0.10]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.0.10

## [v5.0.9] - 2026-12-12

### 修复与优化

- **修复低并发/本地中转场景下长文档翻译线程空转与 30 分钟超时中断**：
  - **快队列双向动态窃取**：`backend/scripts/services/translation/workflow/batch_runner.py` 让 `batched_fast` 与 `single_fast` 线程池在各自优先队列排空后互相窃取对方剩余批次，消除轻任务先跑完导致线程长期空转、重批次退化为单线程串行的瓶颈；总快并发上限与 `single_slow` 慢队列隔离策略保持不变。
  - **按待译条数加权分配并发**：`backend/scripts/services/translation/workflow/scheduling/allocation.py` 与 `pending_units.py` 新增可选工作量权重参数并传入各队列实际待译条数，使低并发下多条合批队列（`batched_fast`）不再因批数少而被饿死到 `1` 线程（不传权重时保持原有分配行为兼容）。
  - **长文档默认进程超时自适应放宽**：`backend/rust_api/src/job_runner/process_runner/timeout_support.rs` 与 `execution.rs` 仅在 `book`/`translate` 任务采用默认 `1800s` 进程墙且源文档超过 40 页时，按 `min(page_count × 45, 14400)` 放宽有效进程超时（如 89 页文档自动放宽至 4005 秒），避免长文档在 99% 进度被默认超时误杀；所有显式自定义超时与外部调用参数原样保留。

### 验证

- Python：`run_python_tests.py` 5 个翻译调度/批量回归测试套件 `46 passed, 0 failed`（含快队列双向窃取、并发上限、562 条真实工作量分配验证）；`check_architecture.py`、`check_pipeline_architecture.py` 与 `sync_python_requirements.py --check` 全部通过。
- Rust：`cargo build`（0 警告）与 `cargo test --lib timeout_support` `5 passed, 0 failed`。
- 前端与桌面端：`RETAIN_PDF_VERSION=5.0.9` 下 `frontend` `npm run typecheck`、`desktop` `npm test`（`42 passed, 0 failed`）与 `verify-frontend-sync`（`APP_VERSION = "5.0.9"`、`desktop-first-run-smoke`、`desktop frontend bundle check`）全部通过。

[v5.0.9]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.0.9

## [v5.0.8] - 2026-12-12

### 新增与安全加固

- **桌面加密凭证引用与能力发现契约（面向本地集成端免重复配 Key）**：
  - **显式拦截加密密文误传**：`backend/rust_api/src/error.rs` 新增结构化 400 错误 `ReasonedBadRequest`（`AppError::bad_request_because`）；`services/job_validation.rs` 在任务准备与 OCR 校验阶段拦截 `ocr.paddle_token`、`ocr.mineru_token`、`ocr.options[credential|token|api_key]` 与 `translation.api_key` 中误传的 `safe:v1:` Electron 密文，直接返回 HTTP 400（`code: 40000`，`error.code: "encrypted_credential_rejected"`），不再转发给上游触发 401。
  - **创建任务白名单 `env:` 凭证引用解析**：`models/input/translation.rs` 为 `TranslationInput` 增补可选 `credential_ref`（保留 `#[serde(deny_unknown_fields)]` 向后兼容）；`services/jobs/creation/prepare.rs` 与 `services/job_validation.rs` 在校验前按严格白名单解析 `ocr.credential_ref`（仅允许对应 provider 声明的环境变量，如 `env:RETAIN_PADDLE_API_TOKEN`、`env:RETAIN_MINERU_API_TOKEN`）与 `translation.credential_ref`（仅允许 `env:RETAIN_TRANSLATION_API_KEY`），拒绝越权/空值环境变量并保持数据库持久化脱敏不落盘明文。
  - **`GET /api/v1/capabilities` 脱敏凭证就绪摘要**：新增 `supports_desktop_credential_ref: true` 与 `desktop_credentials`（`has_paddle_token`、`has_mineru_token`、`has_translation_api_key`、`ocr_env_refs`、`translation_env_ref`），严格不含任何明文密钥。
  - **桌面端保存凭证同步与空闲自动重启**：`desktop/src/main/desktop-config.js` 在显式清空凭证字段时同步清除对应环境变量，并新增 `snapshotCredentialEnv` / `syncCredentialBackend`；`desktop/main.js` 的 `save_desktop_config` 检测到凭证变更时，若自有内置后端处于空闲（`running_jobs === 0 && queue_depth === 0`）则自动热重启后端使新凭证立即生效，忙碌或外部后端则跳过重启并返回 `backendRestartRequired: true`。

### 验证

- Rust：`cargo build`（0 警告）与契约/验证/能力/重试/安全测试 `45 passed, 0 failed`（覆盖 `safe:v1:` 结构化拒收、白名单 `env:` 凭证解析、越权引用拒收、DB 脱敏回放与 `/api/v1/capabilities` 无明文摘要）；双架构门禁 `check_architecture.py`、`check_pipeline_architecture.py` 与 `sync_python_requirements.py --check` 全部通过。
- 前端与桌面端：`RETAIN_PDF_VERSION=5.0.8` 下 `frontend` `npm run typecheck`、`desktop` `npm test`（`42 passed, 0 failed`）与 `verify-frontend-sync`（`APP_VERSION = "5.0.8"`、`desktop-first-run-smoke`、`desktop frontend bundle check`）全部通过。

[v5.0.8]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.0.8

## [v5.0.7] - 2026-12-11

### 优化与修复

- **设置中心视觉、字体、字号与布局深度统一（基于 `/qiaomu-ui-learn` 规范）**：
  - **统一字体栈、字号标尺与字重层级**：在设置中心及关联弹窗（`#app-settings-dialog`、`#browser-credentials-dialog`、`.capability-options-form`、`app-update-dialog`、`glossary-manager-dialog`、`render-retry-dialog`）统一 Windows/macOS 无衬线字体栈，收敛为 4+1 档清晰字号标尺（`16 / 14 / 13 / 12px` + `11px` 徽标）与标准字重（`400 / 600 / 700`，取消易在 Windows 中文字体跳变的 `550 / 650`）；切断输入框/下拉框/文本框继承 `<label>` 粗体的链路，彻底消除“输入框文字粗体、标签细体、多行框字体不同”的倒置观感。
  - **统一表面、圆角与对齐节奏**：建立同心圆角层级（`24 → 12 → 10 → 8px`），统一卡片与折叠区内输入框亮底清晰描边；升级 `API 设置 / 任务选项` 子标签为现代分段控件；修复左侧 OCR 展开高级参数时右侧翻译卡片被拉伸出大片空白与内层嵌套滚动裁切的问题；将「翻译与 Agent」策略区改为 3 列对齐下拉 + 独立整行标题开关，并将多轮 Agent 引擎与组织方式并排 2 列；修复「任务选项」同行网格偏移、拉齐主保存（`36px`）与内联次按钮（`32px`）高度、统一「术语表」Tab 为标准全宽卡片并优化「原地重渲染」弹窗标题与错误告警渲染。
- **彻底清理面向用户的带下划线英文词与工程术语**：
  - 保留底层协议键名与 DOM ID 契约不变，全设置区及单次任务/能力提示中所有 `rpr_fit` 统一改为「精准排版引擎」（同步更新 `backend/config/runtime_assets.json` 资产标题）；「运行与存储」资产卡片按钮不再直出 `rpr_fit` / `scan_ocr` 资产 ID，改为直白「安装 / 重试安装」并附带完整无障碍标签。
  - 「阅读 AI 问答独立模型」字段标签与顺序全面对齐翻译模型卡片（`模型名称`、`API 密钥`、`基础 API 地址`、`完整请求地址（可选）`）；精简 `DocLayoutV4` → `新版版面增强`、`DeepSeek / LLM 流式请求` → `翻译流式传输`、`允许连接本地或局域网私网端点` → `允许连接本地或局域网服务`、`0 = 无损原图` → `无损原图` 等工程表述，并将渲染未就绪折叠头收短为单行「精准排版引擎未就绪」。
- **PaddleOCR-VL-1.8 适配云端 API 默认体验**：
  - 前后端（`OcrProviderPanels.tsx`、`backend/rust_api/src/job_runner/ocr_flow/paddle_payload.rs`、`backend/scripts/services/ocr_provider/paddle_api.py`）统一将 PaddleOCR-VL-1.8 的跨页后处理三项（`跨页重组`、`跨页合表`、`标题层级重建`）恢复默认开启（与 VL-1.6 一致，显式传入 `false` 仍可关闭），移除过时的「约 100× CPU 耗时」警告、「VL-1.8 建议关闭」标注及「一键关闭跨页项」按钮，改为简洁提示说明云端 API 开启对速度影响很小。

### 验证

- 前端与桌面端：`RETAIN_PDF_VERSION=5.0.7` 下 `frontend` `typecheck`、`npm run build`、`npm test`（870 passed）、视觉回归 26/26（18 项非设置页零回归、8 项设置/重渲染页逐图核验并更新基线），以及 `desktop` `npm test`（40 passed）与 `verify-frontend-sync` 全部通过。
- 后端与架构门禁：Rust `cargo test paddle_payload`（3 passed）、`cargo test runtime_assets`（34 passed）、CI 架构/烟测用例及 Python `test_paddle_api_retry.py`（17 passed）、`check_architecture.py`、`check_pipeline_architecture.py`、`sync_python_requirements.py --check` 全部通过。

[v5.0.7]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.0.7

## [v5.0.6] - 2026-12-10

### 修复

- **修复 `scan_ocr` 离线包解压误报 `unsafe tar path` 导致安装失败的问题**：
  - `backend/rust_api/src/runtime_assets/download.rs` 的 `for_each_tar_entry` 仅对最终生效路径 `name`（PAX `b'x'` 或 GNU `b'L'` 长路径覆盖后的路径，无覆盖时回退为 USTAR `header_name`）执行 `safe_relative_path` 校验，不再校验已被长路径覆盖丢弃的 100 字节截断 `header_name`（解决 `scan-ocr-runtime-v3.10.0-cp311-win32-x64.tgz` 中 102 字节合法路径 `.../DeprecatedKernelCreateInfos.py` 因 USTAR 100 字节截断为尾 `.` 被误拒的问题）。
  - 同步加固 PAX `b'x'` 扩展头解析：仅在存在 `path`/`size` 字段时更新待覆盖值，避免不含 `path` 的 PAX 元数据头清空已有长路径覆盖。
  - `backend/rust_api/src/runtime_assets/tests.rs` 新增 PAX 尾点截断精确复现、尾 `/`/尾空格/GNU `b'L'` 边界正向用例，以及 PAX/GNU 恶意路径安全反向用例。

### 验证

- Rust：`cargo test runtime_assets` `34 passed, 0 failed`（含新增 3 项长路径/安全回归测试）。
- 前端与桌面端：`RETAIN_PDF_VERSION=5.0.6` 下 `frontend` 构建与 `desktop` `verify-frontend-sync`（`desktop-first-run-smoke`、`desktop frontend bundle check`）全部通过。

[v5.0.6]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.0.6

## [v5.0.5] - 2026-12-10

### 修复与新增

- **安装版任务频繁失败修复（流式帧读取 / 旧 OCR 几何 / 自动并发 / 错误分类）**：
  - **SSE 帧按原始字节读取**：DeepSeek 流式响应改为按 UTF-8 原始字节切分 `data:` 帧，不再依赖 `iter_lines(decode_unicode=True)` / `splitlines()`，消除中文 UTF-8 字节 `0x85` 被误判为换行导致的 `JSONDecodeError`、零重试与 499 风暴；新增 `StreamFrameDecodeError`、有限重试与 `RETAIN_TRANSLATION_SSE_READER=legacy` 回滚开关。
  - **旧 OCR 产物几何迁移**：翻译入口读取旧 `document.v1.json` 时，仅当 `block.bbox` 在页内且 `geometry.bbox` 越界/不一致时按需迁移，并写出 `artifacts/document_geometry_migration.json` sidecar；原文件不被覆盖，迁移幂等，`block.bbox` 本身越界仍失败。
  - **本地/私网自动并发**：`workers=0` 在 `127.0.0.1`、`localhost`、RFC1918 与 IPv6 ULA 端点统一解析为 `4`，公网 DeepSeek 维持原值；显式 `workers>0` 仍优先。
  - **失败可观测性**：未解决片段改用 `failure_code=translation_unresolved_items`，摘要为「翻译未完成：N 个片段未解决」，任务终态写入 `ERROR job terminal failure ...` 主日志，前端同步提示。
- **导出闸门与部分导出（P2-1）**：
  - 严格导出闸门保持默认；导出前对阻塞片段自动执行一次「只重试失败片段」，成功则继续导出，仍失败才按原闸门报错，错误包含片段 ID、页码、原因与下一步动作。
  - 新增 `translation.options.allow_partial_export`（默认 `false`）：仅在显式开启时保留未翻译片段原文，并在 PDF 中追加可见的「〔未翻译〕」标记，同时写出 `artifacts/translation_partial_export.json` 列出未翻译片段（页码、原因、最终状态，不含正文）。
- **凭证脱敏（P2-2）**：
  - `jobs.db` 的 `request_json` 不再保存 `ocr.paddle_token`、`ocr.mineru_token`、OCR option 凭证与翻译模型 API Key，仅保留 `credential_ref`（如 `env:RETAIN_PADDLE_API_TOKEN`）；从 DB 重试/续跑时按 `credential_ref` 或 `RETAIN_TRANSLATION_API_KEY` 从环境或当前桌面配置重新解析，同进程内以内存凭证缓存兜底，避免脱敏导致重试不可用。
  - 桌面端 `desktop-config.json` 中的 Paddle / MinerU / 翻译模型 / AI 问答 Token 使用 Electron `safeStorage` 加密；首次读取旧明文配置时自动迁移，解密失败或安全存储不可用时明确提示重新输入并拒绝明文写盘；配置中的凭证同步注入 Rust API 环境，供脱敏后的重试解析。
  - 公开任务详情与阶段 spec 不再暴露 OCR option 凭证；`allowPrivateProviderUrls`、`allow_partial_export` 与严格闸门默认值均保持不变。

### 验证

- Python 全量回归：`1509 passed, 3 skipped`（含 SSE 流式 15 项、旧几何迁移 10 项、未解决片段 6 项、部分导出闸门 9 项及 `test_phase1_capability_options` 15 项全部通过；仅存基线既有 `test_bbox_text_strip_document` pikepdf 环境失败）；真实网关探针 60/60 零坏帧。
- Rust：`cargo test` `455 passed, 0 failed`。
- 前端与桌面端：`RETAIN_PDF_VERSION=5.0.5` 下 `frontend` `typecheck`、`npm test`（870 passed）、`npm run build`，以及 `desktop` `npm test`（40 passed）与 `verify-frontend-sync` 全部通过。

[v5.0.5]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.0.5

## [v5.0.4] - 2026-12-10

### 修复与新增

- **修复打开 PDF 预览（软阅读层）后无法关闭的问题**：
  - **跨帧通信兼容 `file://` 与 `http://`**：`ReaderCloseHome` 改用 `readerMessageTargetOrigin()`，修复 Windows Electron 桌面端 `file://` 协议下向 `postMessage` 传入 `"null"` 抛出 `SyntaxError` 导致父页收不到关闭信号的问题，并禁止嵌入态在消息失败时把主页嵌套加载进 iframe；`SoftReaderHost` 绑定 `iframeRef` 并通过 `isTrustedWindowMessage` 严格校验消息来源。
  - **确定性关闭状态机**：`soft-reader.ts` 与 `navigate-to-reader.ts` 记录 `pushed` / `returnUrl` 并透传 `replace` 语义，支持 `file://` 下 `pushState` 异常降级；收到关闭请求后先同步派发 `SOFT_READER_FORCE_CLOSE_EVENT` 立即卸层，再按历史状态安全 `back()` 或 `replaceState`，辅以 120ms 地址还原兜底与 600ms `popstate` 防重开守卫。
  - **加载遮罩层级、宿主兜底关闭与 `Escape` 快捷键**：将 `.reader-close-home-btn` 提升至 `z-index: 45`（高于 `.reader-boot-loading` 的 `40`）；`SoftReaderHost` 在 iframe 未加载或报错时展示宿主兜底关闭按钮 `#soft-reader-fallback-close-btn`；宿主页与阅读器（react-pdf / legacy）均补齐 `Escape` 快捷键（优先关闭子面板/选区，再关闭预览）。
- **扫描件公式编号识别（`ocr_crop` / `scan_ocr`）按需一键下载安装**：
  - **离线包构建与分发**：新增可复现构建脚本 `backend/scripts/devtools/build_scan_ocr_bundle.py`，面向桌面端 Windows x64 + Python 3.11（`cp311`）生成 `rapidocr==3.10.0` + `onnxruntime` `.tgz` 离线包（内置 `BUNDLE_META.json` 与 ONNX SHA-256 强校验），并经 GitHub Releases（`scan-ocr-runtime-v3.10.0-cp311`）按需分发。
  - **Rust `runtime_assets` 与 Python ABI 保护加载**：`runtime_assets.json` 与 `manifest.rs` 新增分平台可选 `archive_tree` 资产 `scan_ocr`（支持 `RETAIN_PDF_SCAN_OCR_ARCHIVE_URL` 覆盖）；Python `foundation/config/runtime_assets.py` 新增带 `python_abi` 校验的 `ensure_scan_ocr_on_sys_path()`，统一接入 `runtime_capabilities.py`、`formula_number_ocr.py` 与 `toc-agent/context.py`。
  - **前端一键安装入口**：「API 设置 → OCR 卡片」与「运行与存储」双入口支持 `scan_ocr` 一键安装、实时进度条、失败重试、Python ABI 不匹配提示与就绪后自动刷新能力状态。

### 验证

- Rust：`cargo test runtime_assets`、`cargo test capabilities` 全部通过。
- Python：`backend/python-tests/run_python_tests.py` 覆盖 `build_scan_ocr_bundle`、`runtime_assets_scan_ocr`、`formula_number_ocr`、`toc-agent` 全部通过。
- 前端与桌面端：`RETAIN_PDF_VERSION=5.0.4` 下 `npm --prefix desktop run verify-frontend-sync`、`frontend` `typecheck` 与全量 `npm test`（含新增 `soft-reader-navigation` 与 `scan-ocr-install-ui` 单测）全部通过。

[v5.0.4]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.0.4

## [v5.0.3] - 2026-12-10

### 优化与修复

- **全设置中心美观度与低心智负担重构（7 个设置 Tab + 原地重渲染弹窗）**：
  - **视觉底座与原语统一**：直接复用主题契约 `--warn` / `--warn-weak` 与 `--ok` / `--ok-weak` 令牌升级警示条（暖琥珀 + 3px 左边条 + `⚠` 标识 + 可选快捷动作槽）与成功态提示，修复默认经典主题下警告条发灰及 `.is-valid` 旧纯黑规则覆盖问题；折叠区内控件统一使用 `var(--paper)` 亮底 + 清晰描边，隐藏数字框原生粗箭头；`ToggleField` 扩展内嵌 `description` 副标题。
  - **API 设置全域升级**：
    - **OCR 卡片**：补齐 `Access Token` 字段标签，顺位调整为 `OCR 引擎 → Access Token → 模型 → API 地址`（保持 API 地址直接外露不折叠），将「检测连接」及内联图标/文字反馈前移至高级区上方；移除直出变量名（`use_layout_deform`、`layout_split_formula`、`ocr_crop`），将高级参数重构为单层分组胶囊开关（版面与识别增强 / 跨页后处理），新增 VL-1.8 跨页警告「一键关闭跨页项」按钮，版面变形阈值改为勾选联动 + 2×2 网格 + 默认值占位提示；清理 MinerU 裸 `<details>` 与无效的 `no_cache / cache_tolerance` 孤立说明。
    - **翻译模型与接口**：保持 `基础 API 地址` 与 `完整请求地址（可选）` 外露，去冗余英文括号、精简单行说明并缩短占位符防截断；模型名新增常用官方模型 `<datalist>` 预设；检测结果升级为图标 + 可读内联文案（直接展示余额或失败原因）。
    - **AI 问答独立模型**：角标改为动态态（`复用翻译模型` / `已启用独立模型`），关闭态隐藏 4 个凭据框，改用条件渲染 `SettingAlert` 与标准动作栏；实现与主「保存」按钮双向同步落盘（且主保存校验失败时严防误同步）。
    - **任务选项**：清理全部选项的英文枚举前缀，常用参数排为 2 列、采样与网络容错收进高级折叠区并修复异步 `rAF` 回填后角标同步；重置默认值补齐成功提示，自定义翻译规则明确共享关系并增加「前往「翻译与 Agent」」快捷跳转。
  - **翻译与 Agent / 渲染与排版 / 运行与存储 / 术语表 / 更新**：
    - 「翻译与 Agent」新增「前往「API 设置」」跳转、2 列紧凑策略栅格、Agent 开关副标题、目录多模态条件警告、2 列高级批大小说明以及底部非默认计数 + 「恢复默认」。
    - 「渲染与排版」删去重复首行说明，引擎选项补直白定位，合并 `rpr_fit` 未就绪为单层 `.render-probe-details` 折叠提示，补字号/行距默认提示与 2×2 收缩参数网格，原地重渲染主按钮收敛至 `36px`。
    - 「运行与存储」将 `TTL` 改为「翻译与 Agent 缓存保留」，3 个桌面开关内嵌副标题，底部动作栏统一右对齐，资产网格支持自适应列数消除 `2+1` 空洞。
    - 全设置中心命名统一为「术语表」（保持既有 DOM 契约）；「更新」Tab 升级为结构化版本状态卡，直接展示当前版本、检查状态角标与更新入口。

### 验证

- `npm --prefix frontend run build`、`typecheck`、`test`（`847 passed`）、`visual:check`（`26/26 passed`，含长路径零溢出断言）。
- `npm --prefix desktop test`（`36 passed`）与 `npm --prefix desktop run verify-frontend-sync`（`Electron Node runtime verified: 24.23.0`）。

[v5.0.3]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.0.3

## [v5.0.2] - 2026-12-10

### 新增与优化

- **`rpr_fit` 排版引擎按需一键下载安装闭环（路线 A1）**：
  - 桌面端 Electron 升级至 **`45.7.0`**（内置 Node **`24.23.0`** ≥ 22.8），在 `backend-env.js` 默认注入 `RETAINPDF_NODE_BIN` 与 `RETAIN_PDF_OPTIONAL_ASSETS=on_demand`，`prepare-app.mjs` 增设 Node ≥ 22.8 校验并保持安装包体积极简（不内置引擎）。
  - 新增可复现裁剪打包脚本 `backend/rendering-engine/scripts/pack-runtime.mjs`（产出 7.18 MB 零链接 `.tgz` 归档，经 GitHub Releases 静态直链分发）。
  - Rust `runtime_assets` 扩展可选资产（`optional`）与整包校验模式（`archive_tree`），支持流式 SHA-256 / 解压容量上限 / 路径穿越与链接拒绝、`POST /api/v1/runtime-assets/download` 兼容空 body 与 `asset_ids` 过滤、`bundled_elsewhere` 双路径+依赖校验；`capabilities.rs` 显式透传数据目录并放宽探针超时至 6 秒。
  - Python `engine_cli.py` 支持 `runtime-assets/rpr_fit` 缓存目录兜底与 3 秒 Node 探活超时，`runtime_capabilities.py` 输出结构化错误码与 `node_ok` / `node_version`。
  - 前端「渲染与排版」与「运行与存储」双入口提供一键安装 `rpr_fit`、实时进度条轮询、失败重试、Node ≥ 22.8 前置拦截及就绪后自动刷新解锁下拉选项；消除 `useCapabilities` 父子重复探测。
- **设置中心四项 UI/文案问题修复与全局排版标尺拉齐**：
  - PaddleOCR 折叠标题按模型去歧义（`VL-1.8` 显示 `PaddleOCR 版面（DocLayoutV4）与后处理参数`，其他 VL 显示 `PaddleOCR 识别与后处理参数`），补齐 `use_layout_deform` / `layout_split_formula` 作用域说明。
  - 修复「渲染与排版」超长 Windows 路径撑爆左列 Grid 穿入右列的问题，补全 `minmax(0, 1fr)` 与 `overflow-wrap: anywhere`，将原始探测路径收敛至默认收起的「环境探测详情」并均衡左右列卡片（完整保留 `compact` 原地重渲染模式与测试契约）。
  - 重构「运行与存储」面板：`SettingSection` 新增 `actions` 插槽收纳紧凑「刷新资产状态」按钮、资产列表升级为 2 列结构化卡片、运行参数改为 3 列网格、状态提示改为条件渲染 `SettingAlert`。
  - 在 `#app-settings-dialog` 作用域内统一全部 7 个设置 Tab 的标题、标签、元信息、徽标与按钮标尺（隔离独立弹窗 `#browser-credentials-dialog`），并在 `visual-check.mjs` 新增真实超长路径 Mock 与卡片横向溢出断言。

### 验证

- `npm --prefix frontend run build`、`typecheck`、`test`（`843 passed`）、`visual:check`（`26/26 passed`，含长路径展开/收起零溢出断言）。
- `npm --prefix desktop test`（`36 passed`）与 `npm --prefix desktop run verify-frontend-sync`（`Electron Node runtime verified: 24.23.0`）。
- Rust `cargo test`（`434 passed`，含 `runtime_assets` 27/27 与 `capabilities` 5/5）及 Python `test_rpr_engine_runtime.py`（`53 passed`）。

[v5.0.2]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.0.2

## [v5.0.1] - 2026-12-10

### 优化与修复

- **设置中心 UI 壳层与统一表单原语重构**：
  - 将设置弹窗放宽至 `940×680`（含窄屏响应式布局），为 7 个分类 Tab 配备独立语义图标；严格保留既有 `#app-settings-dialog`、`[data-settings-tab]` 与 `forceMount + hidden` DOM 契约。
  - 统一 `OptionFields` 表单控件（`36px` 控件高度、现代胶囊开关 Pill Switch、带展开指示箭头的 `SettingDisclosure` 折叠区、四态 `SettingAlert` 提示条与底部 `.capability-actions-bar` 动作栏），修复 `NumberField` 临时清空输入时的边界态；全部样式使用语义 CSS Token。
  - 重构渲染与排版、翻译与 Agent、运行与存储、OCR V4 及 AI 独立模型面板排版，增加跨 Tab 引导并明确区分 AI 独立保存按钮与主保存按钮。
- **默认配置优选调优**：
  - `DEFAULT_WORKERS` 调整为 `0`（自动并发，避免通用/本地端点触发 429 限流）。
  - 桌面端 `derivedCacheRetentionDays` 默认调整为 `14` 天（自动回收过期渲染中间缓存），`deepseekStream` 默认调整为 `true`（开启流式请求提升长任务稳定性）。

### 验证

- `npm --prefix frontend run typecheck`、`npm --prefix frontend test`（`839 passed`）、`npm --prefix frontend run visual:check`（`26/26 passed` 零差异）。
- `npm --prefix desktop test`（`35 passed`）与 `npm --prefix desktop run verify-frontend-sync` 通过。

[v5.0.1]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.0.1

## [v5.0.0] - 2026-12-10

### 新增

- **前端配置中心三层重构与能力全量补全**：
  - 设置中心新增「翻译与 Agent」「渲染与排版」「运行与存储」三大面板（保留既有 DOM 测试契约）。
  - 渲染与排版全量接入 `render.*` 14 项参数（排版引擎 `typst` / `rpr_fit`、渲染模式、底本清理策略 `pikepdf_text_strip` / `typst_fill`、字体族、字号统一、字号/行距系数、压缩 DPI、编译并发、内框收缩），并将 `render.toc_mode`（目录原位矢量替换）、`render.symbol_replace`（符号表原位替换）、`render.rpr_font_weight` 升格为正式 API 可选字段。
  - 翻译与 Agent 面板补齐 `precise` 翻译模式、`memory_mode`、`rule_profile_name`、`skip_title_translation`、`translation.options.repair_profile`（`fast` / `quality`），以及 `translation-agent`、`table-agent`、`toc-agent` 三大独立精翻流水线配置与成本/多模态提示。
  - 新增只读能力探针 `GET /api/v1/capabilities`，自动探测本机 Node ≥22.8、`rpr_fit`、`scan_ocr` 与各 OCR Provider 生效限额，防止静默回退与前端硬编码误拒。
- **阶段重试带参原地重渲染与诊断导出闭环**：
  - 上传选项升级为单次任务覆写（词表/档位/引擎/仅翻译 `workflow=translate`）；阶段重试支持「调整排版参数并原地重渲染（`create_new_job=false`）」与「使用最新设置重翻」，状态主卡补齐「彻底重跑」。
  - 状态详情与独立详情页 (`pages/detail`) 均接入 `render_diagnostics` 渲染诊断、翻译调试（含单条 `replay`）与统一产物导出中心（译文 PDF、双栏对照 PDF、双语 Markdown ZIP、整包 ZIP、归一化 JSON 与报告）。
- **动态 OCR、运行环境治理与阅读协作闭环**：
  - 接入 `GET /api/v1/providers/ocr` 动态发现，支持 `local` 命令式 Provider 只读选用；Paddle 面板开放 VL-1.8 形变矫正/阈值/公式拆分与跨页后处理风险提示；MinerU 面板补齐 `is_ocr` / 轮询 / `extra_formats` 配置。
  - 新增「运行与存储」Tab 展示字体与 Typst 运行时资产状态与按需下载；桌面端支持系统代理、LLM 流式、私网端点放行、并发任务数、缓存保留天数设置及「重启本地后端服务」IPC。
  - 新 `react-pdf` 阅读器打通服务端收藏 CRUD 闭环（选区摘录、备注编辑、删除），补齐 AI 问答独立模型配置（含 Full URL）与长会话「压缩历史记忆」（`force_compress=true`）。

### 修复

- **P0 伪配置与配置链路断链清零**：修复 `rules.ts` 静默丢弃 9 项翻译参数、`workers=0` 被强改为 `100`、请求超时与进程墙超时混淆、前后端 `context_mode` / `glossary_mode` 枚举值失配（`none/full` → `off/all`）与桌面端保存异步回刷。
- **书架与上传/术语表/后端契约修复**：书架详情翻译补齐 `render`/`runtime`、术语表、凭据预检、`Idempotency-Key` 与 `409 derived_job_active` 切转；修复术语表编辑器「备注/语境」列错位与 `TXT_TEMPLATE` 缺换行；补齐 MinerU `/api/v4/file-urls/batch` 本地上传 `enable_formula`/`enable_table`/`language`/`extra_formats`/`is_ocr` 负载，修复 `SOURCE_CLEANUP_STRATEGIES` 重复项并补全原地重渲染参数安全校验与回滚。

### 验证

- 前端 `typecheck`、`build`、`npm test`（`836 passed`）、`visual:check`（`25/25 passed`）；桌面端 `npm test`（`35 passed`）与 `verify-frontend-sync` 全部通过。
- Rust API `cargo test`（`417 passed / 0 warnings`）、`check_architecture.py` 通过；Python 全量测试 `1415 passed / 3 skipped`、`check_pipeline_architecture.py` 通过、`ai_service` `35 passed`。

[v5.0.0]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v5.0.0

## [v4.4.0] - 2026-12-09

### 变更

- 桌面端只发布 Windows 版本（Windows 10/11 x64）：Release Desktop 移除 Linux 与 macOS 构建 job，`desktop/package.json` 移除 `dist:mac` / `dist:linux` 脚本与 electron-builder 的 `mac` / `linux` 配置；文档同步说明只提供 Windows 安装包。Docker 容器部署保留，定位为 Linux 服务器部署方式，与桌面客户端的平台支持无关。
- 不再发布 Docker 镜像：删除 `.github/workflows/release-docker.yml` 与 `.github/workflows/publish-current-web.yml`（构建并推送 Docker Hub 的 CI），以及推送脚本 `docker/release-images.sh`、`docker/build-arm64.sh`。
- `docker/delivery/docker-compose.yml` 默认改为本地构建（镜像名 `retainpdf-app:latest` / `retainpdf-web:latest`），不再指向上游 `wxyhgk/retainpdf-*` 镜像；新增 `docker/build-images.sh`，只构建不推送，支持自定义 tag 与 `PLATFORMS` 交叉构建。
- `README.md` 与 `docker/delivery/README.md` 的容器部署说明改为自行构建，移除 `docker compose pull` 与切换上游镜像版本的步骤；`docker/delivery/README.md` 的 clone 地址改为本 Fork。

### 新增

- **PaddleOCR-VL-1.8 可选接入**：保留 `PaddleOCR-VL-1.6` 为默认模型及别名指向，新增可选模型 `PaddleOCR-VL-1.8`、共享 `backend/config/paddle_optional_payload.json`、V4 选项门控、4 个未映射 `block_label`（`inline_formula`、`reference`、`seal`、`vertical_text`）、`quad`/`warp_params` 透传与 CJK Ext B–I 覆盖。
- **目录与论文符号表原位矢量替换**：新增 `toc_pages` 与 `symbol_pages` 拆分及矢量替换引擎（`toc_replace/`）；保留 `RETAIN_TOC_MODE=reflow` 默认行为，可通过 `RETAIN_TOC_MODE=replace` 与 `RETAIN_SYMBOL_REPLACE=1` 显式启用。
- **Paddle 分片上传与 1000 条术语表**：大文件 / 超 10 页本地 PDF 支持确定性子 PDF（`no_new_id=True`）分片上传并保留 `no_cache` 尾注绕过；术语表上限提升至 1000 条，支持 CSV/TSV/TXT/XLSX 导入（GB18030/UTF-16 解码、无表头 TSV 分隔符评分、UTF-8 BOM 与公式注入转义、PUT 字段保留与 `expected_updated_at` 乐观锁）。
- **全栈防重复提交与阅读器体验**：新增 `Idempotency-Key` 幂等提交与 `409 derived_job_active` 并发派生任务自动切转；阅读器 `textLayer` 仅对近视口页懒挂载；浏览器端纯 TS 无依赖打包下载双语 Markdown `.zip`（原文/译文/双语三份 `.md` + 共享 `images/`）。
- **可选 P2 架构扩展（默认不改变既有主链路）**：
  - 扫描件行间公式编号 CPU 截图小模型 `ocr_crop`（`retainpdf-core[scan-ocr]` 可选 extra，零联网、固定 SHA-256 校验、未安装时静默回退）。
  - 按需字体与 Typst 下载校验缓存 `runtime_assets`（默认关闭，`RETAIN_PDF_RUNTIME_ASSETS=download` 开启；优先本地环境变量与内置资源）。
  - 零第三方依赖独立包 `backend/table-agent/`、`backend/toc-agent/`、`backend/translation-agent/`，通过 `translation.options`（`tables`/`toc`/`engine`）显式启用。
  - 引入自研 `backend/rendering-engine/`（`rpr_fit`）JS 排版引擎及 `render.engine` 可选切换（默认保持 `typst`，缺 Node ≥ 22.8 / 依赖或遇不支持模式自动非致命回退 Typst）。

### 修复与优化

- **P0 稳定性、公式与安全加固**：安全 JSON 解析与公式保护、Paddle caption/relation 规则、Typst 防崩溃与 cover fill 裁切、OCR/LLM 失败分类与熔断器、服务端 OCR 选项锁定、MinerU zip 与路径穿越/符号链接防护、重跑 `.previous.pdf` 备份、Win32 进程存活检测。
- **OCR 几何恢复与排版质量**：PDF 文本层 `U+FFFD` 恢复、自纠/异文字译文守卫、跨栏跨页续流阅读顺序与公式桥接、3 来源行间公式编号、标题原文字号只缩不放、默认扫描墨迹缩进、链接重定位、CJK 文本规范化与 ≥2000 页自动分块编译。
- **运维弹性与代码治理**：OpenAI/DeepSeek 接口探测 `max_completion_tokens` 回退（保留自定义端点余额检查豁免）、共享缓存 TTL、OCR 期间非阻塞领域预热与 Paddle ≥90% 1s 快速轮询、429/503 `upstream_wait` 进度提示、成功任务重复中间文件清理；正则去重预编译（新增规则治理门禁）并清理 26 个 0 调用死代码文件（净减 2,389 行）。
- 修复 `backend/rust_api/scripts/check_architecture.py` 架构门禁并同步 `desktop/scripts/prepare-app.mjs` 打包 `backend/config/` 及 3 个纯 Python agent 包。

### 验证

- Python 主测试 `1365 passed`（基线环境失败由 19 降至 16，0 回归）+ 3 个 agent 包测试 `233 passed`（`table-agent` 30、`toc-agent` 63、`translation-agent` 140），总计 `1598 passed`。
- Rust API 离线测试 `402 passed / 0 warnings`（4 项既有 Windows `python3` Store 别名基线失败），`backend/rust_api/scripts/check_architecture.py` 与 `check_pipeline_architecture.py` 均通过。
- 前端 `npm run typecheck`、`npm run build`、`npm test` `789/789 passed`；桌面端 `npm test` `27/27 passed`、`verify-frontend-sync` 通过。

[v4.4.0]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.4.0

## [v4.3.13] - 2026-11-12

### 修复

- 修复状态卡「彻底重跑」只重新提交 OCR、但翻译阶段仍复用旧缓存的问题：强制重跑现在会删除本次输入对应的翻译单元缓存和领域上下文记录，并真正重新执行翻译。
- 修复 PaddleOCR 远程 URL 重跑仍可能命中 provider 内容缓存的问题：强制重跑时先下载源 PDF，再通过唯一上传副本提交；无法生成副本时直接失败，避免静默提交原文件。
- 保留旧任务产物与事件记录作为历史，同时让新重跑任务使用独立的 OCR、翻译和渲染产物目录。

### 验证

- 本次相关 Python 测试 38 项通过，前端测试 771 项通过，`npm run typecheck` 通过。
- Rust 阶段重试、Paddle 缓存规避副本及强制重跑契约测试通过；Rust 全库测试存在 4 项与本次改动无关的既有 Windows/Python 进程环境失败。

[v4.3.13]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.13

## [v4.3.12] - 2026-11-11

### 修复

- 自定义 OpenAI 兼容翻译接口不再触发 API 连通性检测与余额查询：此前每次提交都会先探测 `/models` 再请求 DeepSeek 官方余额；第三方网关不支持这些端点时会被「无法确认 DeepSeek 余额」反复阻塞。现在按实际生效的 Base URL / 完整 URL 判定，仅 `api.deepseek.com` 官方域名保留余额校验，自定义接口直接放行并提示「余额需自行确认」。

### 验证

- 前端完整测试 771/771 通过，`npm run typecheck` 0 错误。

[v4.3.12]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.12

## [v4.3.11] - 2026-09-29

### 修复

- 设置里的「单次请求超时」（默认 120 秒）不再被当作整段 Python worker 的进程时限。整本翻译在渲染收尾阶段不再因此被杀掉并显示「Python worker 执行超时」。
- 已把单次请求超时原样写入 `runtime.timeout_seconds` 的旧任务，执行时回退到默认 1800 秒进程墙；单次模型请求超时仍按设置生效。
- 断点恢复或重新翻译成功后，详情进度不再挂回旧的失败任务。图书馆与进度卡读取同一份当前任务状态。

### 验证

- 前端相关测试 55 项通过（workflow payload、进度卡跟随、状态详情）。本机缺少 MSVC `link.exe`，Rust API 测试未能在本机构建。

[v4.3.11]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.11

## [v4.3.10] - 2026-09-17

### 修复

- 图书馆手动刷新等待实际加载及排队请求完成，保留当前页和搜索条件；加载失败显示错误并保留已有书籍。
- 修复旧轮询和运行时缓存覆盖较新的失败状态或重试任务的问题。
- OCR 准备、启动及执行异常时正确结束子任务，清理异常进程及读流任务，避免失败后仍被运行状态阻止删除。
- 保留父子任务取消状态；删除冲突区分运行中任务和收藏引用，继续保留普通删除保护，不自动强删。

### 验证

- 前端测试 763/763、Rust API 测试 322/322 通过；类型检查、生产前端构建和桌面前端初始化检查通过。
- 新增整书 OCR 失败后通过真实文档 DELETE 路由删除的回归测试，无需重启或 force 参数。

[v4.3.10]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.10

## [v4.3.9] - 2026-09-15

### 修复与增强

- **DeepSeek 默认模型名修正（修复全新安装默认配置即翻译 400）**：
  - DeepSeek 平台当前可用的模型名为 `deepseek-flash` / `deepseek-v4-pro`，而应用内置默认值 `deepseek-v4-flash` 不在其中——使用默认配置的任务会在翻译阶段首个 LLM 调用被上游 400 拒绝（`invalid_request_error`），整个任务失败；
  - 默认值统一改为 `deepseek-flash`：前端 `model-constants.ts`、桌面端 `desktop-config.js`、MCP 桥、翻译流水线 DeepSeek client、`retainpdf-ai` 服务与开发调试脚本；
  - MCP 阅读问答不再硬编码 `deepseek-chat`，改为跟随 `deepseek_model` 配置。
- **失败分类器修复（结构化失败不再静默退化为“未识别”）**：
  - 修复前：worker 过渡期双写 `stage`/`failed_stage`、`error_type`/`failure_code` 两套键名，而 Rust 侧 `PythonStructuredFailure` 的 `#[serde(alias)]` 对同一字段的重复键报 `duplicate field`，导致整条结构化失败 JSON 解析失败——分类静默退化为通用的 `process_exit_failed`（“未匹配到更具体的失败分类”），并把明确不可重试的上游 400 错误显示为「可重试：是」；
  - 修复后：提取时先规整重复别名键（新键优先）再解析，失败对话框正确展示 worker 上报的分类（如 `upstream_bad_request`）、建议与 `retryable=false`；
  - 新增双键负载回归测试（按真实 deepseek 400 案例构造），Rust API 测试 316/316 通过。
- **MCP 端口自动发现路径修正**：
  - v4.3.8 引入的端口发现误用 `%APPDATA%/RetainPDF` 作为 userData 目录，实际为 `%APPDATA%/retain-pdf-desktop`（Electron userData 取 package.json 的 `name` 而非 `productName`），导致发现功能静默失效、只能回退默认口；
  - 现 Windows / macOS / Linux 三平台均同时探测 `retain-pdf-desktop` 与 `RetainPDF` 两个目录名，兼容开发、打包与历史安装；相关文档路径一并更正。

### 安装包

- Windows：由 GitHub Actions 构建 `RetainPDF-Windows-4.3.9-Setup.exe`
- macOS：由 GitHub Actions 构建 `RetainPDF-Mac-4.3.9.dmg`
- Linux：由 GitHub Actions 构建 `RetainPDF-Linux-4.3.9.deb`

[v4.3.9]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.9

## [v4.3.8] - 2026-09-15

### 修复与增强

- **桌面端三个本地端口全部动态化（根治 HNS 端口保留类启动故障）**：
  - v4.3.7 修复了「系统保留端口被误判为空闲」的探测缺陷并让 multipart 端口可回退，但主 API 端口 `41000` 与 AI 服务端口 `41100` 仍是固定值，落入 Windows HNS 保留块（开机时成块生成、每次位置不同）或被无关进程占用时桌面端依旧无法启动；
  - 本版本将三个端口全部改为候选制真实 bind 探测：主 API `41000 → 上次成功端口 → 41200-41203`，multipart `42000 → 41001-41004`（不变），AI 服务 `41100 → 41300-41302`；候选被系统保留或被无关进程占用时自动取下一个，只有被同项目 rust_api 占用时才不换口（同一数据目录不允许第二个实例），此时按原有语义复用或清理残留；
  - AI 服务端口同步补上真实 bind 探测与回退（原先仍是 connect 探测且无回退），并通过未鉴权的 `/healthz` 辨认占用者是否为 retainpdf-ai 后再复用；
  - 新增环境变量 `RETAINPDF_DESKTOP_API_PORT` / `RETAINPDF_DESKTOP_AI_PORT` 用于显式固定对应端口（设置后只试该端口，失败即报错）。
- **端口发现机制（runtime-ports.json）**：
  - 桌面端启动后把本次实际绑定的端口原子写入 `userData/runtime-ports.json`（Windows 为 `%APPDATA%\RetainPDF\runtime-ports.json`），退出时清理；
  - 前端 apiBase 改为主进程运行时注入实际端口（原先注入的是写死的 `41000` 常量），桌面 UI 在端口回退后依然直连正确地址，无需任何手动配置；
  - MCP 桥 `retainpdf_mcp.py` 新增 `api_base = "auto"` 模式：启动时读取端口文件并逐一 `/health` 验证来发现真实端口，发现失败时回退到 `41000`（与旧固定配置行为一致）；显式配置 `api_base` 时仍优先使用。
- **测试**：
  - 新增 `desktop/src/main/port-plan.test.mjs`（8 项）与 `runtime-ports.test.mjs`（6 项），覆盖三类端口候选解析（默认顺序、env 独占、上次端口去重）与端口文件的原子写、损坏兑底与幂等清理；桌面端主进程测试 27/27 通过。

### 安装包

- Windows：由 GitHub Actions 构建 `RetainPDF-Windows-4.3.8-Setup.exe`
- macOS：由 GitHub Actions 构建 `RetainPDF-Mac-4.3.8.dmg`
- Linux：由 GitHub Actions 构建 `RetainPDF-Linux-4.3.8.deb`

[v4.3.8]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.8

## [v4.3.7] - 2026-09-15

### 修复与增强

- **桌面端端口预检改为真实 bind 试探（修复启动失败误报）**：
  - 修复了 Windows 上 Hyper-V / WSL2 / Docker Desktop 的 HNS 成块保留动态端口时，桌面端启动失败且错误信息完全指错方向的缺陷。这类被保留的端口没有任何监听进程，`netstat` 与 `Get-NetTCPConnection` 均查不到占用，原先仅做 connect 探测的预检会一律误判为「空闲」，随后 `rust_api` 绑定 42000 失败退出，而桌面端仍在等 41000 就绪，最终只弹出 `backend did not become ready on 127.0.0.1:41000`，与真正的故障端口无关；
  - 新增 `desktop/src/main/port-availability.js`，以真实 bind 试探替代 connect 探测，将端口区分为 `free`（可绑定）/ `listening`（有进程监听）/ `reserved`（无人监听但绑不上）三态，`reserved` 场景直接在启动错误中说明 Windows 端口保留成因与排查命令。
- **multipart 提交端口自动回退与可配置**：
  - multipart 异步提交端口（默认 `42000`）在被占用或被系统保留时，按 `42000 → 41001 → 41002 → 41003 → 41004` 自动选取第一个可绑定端口，不再让整个桌面端无法启动；该端口没有前端或 MCP 硬编码依赖，主 API 端口 `41000` 仍固定不变；
  - 新增环境变量 `RETAINPDF_DESKTOP_SIMPLE_PORT` 用于显式指定该端口；显式指定时不再静默回退，而是如实报错。
- **Rust API 绑定失败错误定位**：
  - `rust_api` 两个监听端口的绑定失败信息现在带上具体端口与角色（full api / simple api），并提示 Windows 端口保留的排查命令与 `RUST_API_PORT` / `RUST_API_SIMPLE_PORT` 覆盖方式，替代原先仅有 `os error 10048` 的无定位报错；
  - `listening on` 日志移至绑定成功之后，不再出现「已打印监听地址实际却未绑定」的误导性日志。
- **测试与工程化**：
  - 新增 `desktop/src/main/port-availability.test.mjs`（9 项），覆盖 bind 试探、三态判定、候选端口回退与保留端口文案，其中包含「connect 说空闲但 bind 失败」的核心回归用例；
  - 为 `desktop` 补上此前缺失的 `npm test` 入口（`node --test "src/main/*.test.mjs"`），桌面端主进程测试 13/13 通过。

### 安装包

- Windows：由 GitHub Actions 构建 `RetainPDF-Windows-4.3.7-Setup.exe`
- macOS：由 GitHub Actions 构建 `RetainPDF-Mac-4.3.7.dmg`
- Linux：由 GitHub Actions 构建 `RetainPDF-Linux-4.3.7.deb`

[v4.3.7]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.7

## [v4.3.6] - 2026-09-12

### 修复与增强

- **目录页码重叠修复（TOC Strip Rect 智能扩展）**：
  - 针对学术论文/专著中带有较长稀疏点线（dot leaders）及行末右对齐页码的目录页（Contents / List of Figures / List of Tables），修复了 OCR 识别框因点线间隙截断导致页码未纳入底本清理矩形、并在 PDF 文本流删除前序操作符后发生光标坍塌位移到行首的重大排版缺陷；
  - 在 `source_cleanup/planning` 中引入目录块横向智能扩展，自动将目录条目清理矩形延伸至页面内容安全右边界，确保原版点线与幽灵页码 100% 干净抹除，完全消除双层渲染下的页码重叠现象。
- **航空·航天·力学领域权威双语术语库**：
  - 收录严格符合 RetainPDF 单表容量规范与国家科学技术名词审定委员会标准的专业词库：`aerospace-mechanics-zh-cn.csv`（195 条精选旗舰综合表）、`aviation-200-zh-cn.csv`（200 条航空专精满额表）、`aviation-zh-cn.csv`（100 条）、`spaceflight-zh-cn.csv`（100 条）、`mechanics-zh-cn.csv`（100 条）及 `all-aerospace-mechanics-300-zh-cn.csv`（300 条全量汇编参考表）；
  - 配套新增工程级校验工具 `backend/scripts/devtools/validate_glossary_csv.py`，支持严格表头、词条上限与多学科分布自动化检测。
- **自动化测试强化**：
  - 新增 `backend/python-tests/test_source_cleanup_toc_rect_expand.py`，全覆盖目录识别、A4/Letter 边界扩展计算与端到端清理规划逻辑。

### 安装包

- Windows：由 GitHub Actions 构建 `RetainPDF-Windows-4.3.6-Setup.exe`
- macOS：由 GitHub Actions 构建 `RetainPDF-Mac-4.3.6.dmg`
- Linux：由 GitHub Actions 构建 `RetainPDF-Linux-4.3.6.deb`

[v4.3.6]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.6

## [v4.3.5] - 2026-09-12

### 新增与修复

- **桌面端 MCP 桥接**：新增可纳入 Git 的 stdio MCP 桥，直连本机 RetainPDF 桌面端 Rust API，支持 PDF 上传、OCR/翻译任务、任务事件、产物下载、文档库、术语表、OCR Provider 查询和阅读问答。
- **术语表 CSV 中文兼容**：CSV 模板下载增加 UTF-8 BOM 和正确的 `text/csv` MIME 类型，修复 Excel 打开后中文乱码；TXT 模板行为保持不变。
- **项目文档同步**：补充桌面端 MCP 的连接地址、认证方式和本地部署说明。

### 安装包

- Windows：由 GitHub Actions 构建 `RetainPDF-Windows-4.3.5-Setup.exe`
- macOS：由 GitHub Actions 构建 `RetainPDF-Mac-4.3.5.dmg`
- Linux：由 GitHub Actions 构建 `RetainPDF-Linux-4.3.5.deb`

[v4.3.5]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.5

## [v4.3.4] - 2026-09-09

### 新增与优化

- **阅读器视口窗口虚拟化（长文档性能暴增）**：引入基于 IntersectionObserver 的视口窗口化机制（保持可视区 ±5 页）。非可视区页面以带精确高度（`cachedAspect`）的占位 div 替代，主动卸载 `Page` 的 Canvas 与渲染上下文释放显存。彻底解决 100 页以上大型 PDF 阅读、缩放与快速滚动时的显存爆满与浏览器卡死。
- **桌面端进程治理与退出清理**：
  - 桌面退出（`before-quit`）引入同步整树清理 `killProcessTreeSync`，彻底杜绝后台 Python workers/AI 进程遗留为孤儿进程继续霸占端口；
  - Rust API 接管控制台中断信号走 Axum 优雅停机流程；
  - 端口检测由 PowerShell 升级为原生 C 二进制（`netstat` + `tasklist`），识别速度提升数十倍，覆盖 41000/42000/41002 全端口，并增加中文环境容错与 `/health` 接口认尸回退。
- **任务状态即时联动（主页卡片刷新不丢转圈）**：任务创建、阶段重试（Stage Retry）与彻底重跑（Rerun）时立即反查并写入文档的 `documents.active_job_id`，解决提交任务后刷新页面主页卡片丢失进行中状态的顽疾。
- **流水线韧性与排版容错**：
  - **402 欠费快速失败**：上游异常严格划分为 Transient（指数退避重试）与 Non-retryable；模型账户欠费（402）时立即快速失败并提示充值，与 Fork 现有的非官方中转接口免余额校验无缝协同；
  - **跨栏跨页续接排除图注**：正则特征检测 Figure/Table/Scheme/方案等标题特征，排除出正文续接池，严格限定跨页续接为尾接头（tail-to-head），杜绝图注被误当正文合并的排版崩坏；
  - **续接复核安全降级**：跨页审校大模型返回非标准 JSON 抛出异常时，安全降级为规则判定，避免辅助复核杀整单；
  - **组完成判定修复**：已独立翻译的单块在复核合并为组后增加成员级判断，防止打回重新 pending；
  - **未翻译块数警告**：成功任务若有段落因限流或超时保留原文，在状态详情与后台日志中如实标注警告，消除用户对渲染引擎排版丢字的误解。
- **前端门禁 100% 全绿**：修复测试文件中的 Windows 路径反斜杠切分、CSS 选择器归位、AI 模块走 external 门面网关，并固化字面色值基线，前端自动化测试达到 743/743 全量通过。

### 安装包

- Windows：`RetainPDF-Windows-4.3.4-Setup.exe`（NSIS 安装包）
- macOS：`RetainPDF-Mac-4.3.4.dmg`（Apple Silicon）
- Linux：`RetainPDF-Linux-4.3.4.deb`

[v4.3.4]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.4

## [v4.3.3] - 2026-09-09

### 修复

- 「彻底重跑」对 Paddle OCR 不生效：Paddle 服务端按上传文件的内容指纹复用解析结果（同一文件重复提交会在几秒内直接返回旧结果），且其异步接口没有缓存开关，客户端的 no_cache 标记此前仅对 MinerU 通路生效。现在彻底重跑时 Paddle 通路会提交追加了惰性尾注释的上传副本以改变内容指纹，迫使服务端真实重新解析（实测同一文件从 7 秒缓存命中变为 182 秒全新解析）；本地源文件与既有缓存内容不受影响。

### 安装包

- Windows：`RetainPDF-Windows-4.3.3-Setup.exe`（NSIS 安装包）
- macOS：`RetainPDF-Mac-4.3.3.dmg`（Apple Silicon）
- Linux：`RetainPDF-Linux-4.3.3.deb`

[v4.3.3]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.3

## [v4.3.2] - 2026-09-09

### 修复

- 目录（Contents）译文中页码与标题文字重叠（双页码）：源文本剥离引擎按名义字宽模拟文本推进，目录行长点号 leader 使模拟光标越过剥离区域右缘，行尾页码被误判保留并回绘到行首，叠在译文标题上。剥离引擎新增同行连续移除规则，估算超前时同一基线的后续文本一并正确剥离，目录页码不再残留。

### 安装包

- Windows：`RetainPDF-Windows-4.3.2-Setup.exe`（NSIS 安装包）
- macOS：`RetainPDF-Mac-4.3.2.dmg`（Apple Silicon）
- Linux：`RetainPDF-Linux-4.3.2.deb`

[v4.3.2]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.2

## [v4.3.1] - 2026-09-09

### 修复

- 升级安装后打开报「端口 41000 已被占用」：旧版 rust_api 进程残留时，桌面端现在先确认无进行中任务，再自动清理残留进程并启动全新实例，无需重启电脑；NSIS 安装器同时会在安装前主动结束残留的 rust_api.exe，从源头避免该问题。

### 安装包

- Windows：`RetainPDF-Windows-4.3.1-Setup.exe`（NSIS 安装包）
- macOS：`RetainPDF-Mac-4.3.1.dmg`（Apple Silicon）
- Linux：`RetainPDF-Linux-4.3.1.deb`

[v4.3.1]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.1

## [v4.3.0] - 2026-09-09

### 新增

- **彻底重跑**：状态卡重试菜单新增「彻底重跑」——从 OCR 阶段重新执行，并完全绕过 OCR 与翻译缓存（bypass 期间缓存不读、不写，不污染既有缓存内容），用于排查缓存或上游 OCR 异常导致的坏结果。
- 图书馆首页与合集页新增手动刷新按钮；书籍详情翻译页完成后显示结果操作（打开对照阅读等）。

### 修复

- 自定义 OpenAI 兼容翻译接口不支持余额查询时，不再因「余额未检测」阻塞提交：检测后提示「余额需自行确认」并放行，官方 DeepSeek 接口行为不变。
- 书籍详情封面与操作可用性在书架投影延迟时不更新：详情现以文档详情接口的完成态资源作为回退来源。

### 安装包

- Windows：`RetainPDF-Windows-4.3.0-Setup.exe`（NSIS 安装包）
- macOS：`RetainPDF-Mac-4.3.0.dmg`（Apple Silicon）
- Linux：`RetainPDF-Linux-4.3.0.deb`

[v4.3.0]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.3.0

## [v4.2.2] - 2026-09-09

### 修复

- **含超链接页面翻译后整页变蓝/变红**：部分 PDF（InDesign 等导出）用 Tr 7 文字裁剪路径把链接高亮矩形裁剪到文字字形；源文字剥离删除链接文字后，高亮矩形失去裁剪并无界铺开，导致整页铺满高亮色。现在剥离引擎跟踪 Tr 4–7 文字删除位置，并同步丢弃其 q..Q 作用域内失去裁剪的路径绘制。
- **目录译文错位、双编号/双页码**：目录条目译文对齐误用条目序号而非源行号，任一条目解析缺失（如表头残行）后全部错位。现按源行号（`line_index`）对齐译文行；译文行数与源行数不一致时回退保留原标题，不再强行错位配对。
- 输出 PDF 不再残留原文链接注释（`strip_page_links` 原为空实现，现真正删除），避免译文页链接跳转到原文错误位置。

### 安装包

- Windows：`RetainPDF-Windows-4.2.2-Setup.exe`（NSIS 安装包）
- macOS：`RetainPDF-Mac-4.2.2.dmg`（Apple Silicon）
- Linux：`RetainPDF-Linux-4.2.2.deb`

[v4.2.2]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.2.2

## [v4.2.1] - 2026-09-06

### 修复

- **Windows 上传文件名安全检查漏洞**：含反斜杠路径穿越的上传文件名（如 `..\..\evil.pdf`）在 Windows 上被静默截断为纯文件名而未被拒绝。现统一在路径解析前显式拒绝反斜杠，三平台行为一致。该问题仅影响 Windows 桌面端，macOS/Linux 与 Docker 部署原本即拒绝。
- Windows 本机开发测试两例平台差异失败清零（`cargo test` 310/310 通过）。

### 安装包

- Windows：`RetainPDF-Windows-4.2.1-Setup.exe`（NSIS 安装包）
- macOS：`RetainPDF-Mac-4.2.1.dmg`（Apple Silicon）
- Linux：`RetainPDF-Linux-4.2.1.deb`

[v4.2.1]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.2.1

## [v4.2.0] - 2026-09-06

### 新增

- **自定义翻译模型与推理参数（设置 → API 设置）**：翻译模型卡片升级为通用配置——可自由填写模型名称、API 密钥、基础 API 地址（Base URL，自动拼接 `/chat/completions`）与可选的完整请求端点（Full URL，填写后优先直连该地址），兼容 DeepSeek 官方及任意 OpenAI 兼容网关/中转。任务选项新增可回默认值的高级参数区：采样温度（0.0/0.2/0.5/0.7/1.0 预设，默认 0.2）、核采样 Top P（默认 1.0）、单次请求超时（默认 120 秒）、失败重试次数（默认 2）、思考/推理强度（auto/disabled/low/medium/high）、翻译模式、公式模式、并发线程数、上下文与术语注入策略，以及多行自定义翻译规则（直接注入系统指令）。全部参数一键恢复默认，保存后本机持久生效。
- **术语表快速导入（设置 → 词表）**：词表导入面板支持直接选择或拖放 `.csv` / `.txt` 文件读取内容；解析器新增制表符分隔（Tab）TXT 文本识别（可直接粘贴自 Excel）、UTF-8 BOM 剥离，并继续兼容带中英文表头或无表头的 CSV。面板内置 CSV 与 TXT 两份标准模板样例，一键下载后填充即可导入。

### 安装包

- Windows：`RetainPDF-Windows-4.2.0-Setup.exe`（NSIS 安装包）
- macOS：`RetainPDF-Mac-4.2.0.dmg`（Apple Silicon）
- Linux：`RetainPDF-Linux-4.2.0.deb`

[v4.2.0]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.2.0

## [v4.1.13] - 2026-09-02

### 修复

- **图书馆真正分页**：图书馆固定每页 24 条，新增页码选择、上一页/下一页和空页自动回退；后端与文档库数据源返回过滤后的总数，搜索结果也支持分页。
- **删除后条目复活**：删除时即使 Windows 文件句柄暂时占用文件，也会先完成数据库删除；前端过滤异步刷新和轮询竞态，避免已删除条目重新出现。
- **Markdown ZIP 下载状态延迟同步**：任务成功后短时间重试产物清单，压缩包就绪后立即启用下载按钮，无需重启应用。

### 安装包

- Windows：`RetainPDF-Windows-4.1.13-Setup.exe`（NSIS 安装包）
- macOS：`RetainPDF-Mac-4.1.13.dmg`（Apple Silicon）
- Linux：`RetainPDF-Linux-4.1.13.deb`

[v4.1.13]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.1.13

## [v4.1.12] - 2026-08-26

### 新增

- **桌面版 OCR 引擎可选：MinerU / PaddleOCR（默认 PaddleOCR）**：设置 → API 设置 → OCR 卡片新增引擎选择器，两个引擎的 token 独立保存、互不覆盖。PaddleOCR 暴露 API 地址（留空用公共端点）与模型（默认 PaddleOCR-VL-1.6）；MinerU 暴露模型版本（默认 vlm）、文档语言（默认 ch）与公式/表格识别开关（默认开启，适配扫描 PDF + 行内公式场景）。Token 校验按引擎分发到对应端点（`providers/paddle/validate-token` / `providers/mineru/validate-token`），提交任务时按引擎组装 `ocr` 分组参数。网页版共享同一设置界面，同步获得该能力。

### 修复

- **凭据保存与引擎切换的竞态**：保存的异步落盘完成后会用保存时的旧快照二次回写内存态，期间切换 OCR 引擎会被旧值覆盖。二次回写时引擎以最新状态为准。

### 安装包

- Windows：`RetainPDF-Windows-4.1.12-Setup.exe`（NSIS 安装包）
- macOS：`RetainPDF-Mac-4.1.12.dmg`（Apple Silicon）
- Linux：`RetainPDF-Linux-4.1.12.deb`

[v4.1.12]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.1.12

## [v4.1.11] - 2026-08-25

首个 Fork 自主发布版本。代码基线：上游 `main`（`e5c5d28f`，上游 v4.1.9 之后），叠加以下 Fork 变更。

### 修复

- **图书馆分页只显示第一页**：Rust API 的 documents 列表接口补齐 `total` 字段（与列表同一套过滤条件的 `COUNT(*)`）。前端分页的 `hasMore` 依赖该字段，此前响应缺失导致回退为当前页大小，第一页（24 本）之后"更多"按钮与滚动自动加载全部失效。
- **合集/收藏视图无法纵向滚动**：Tailwind v4 的 `@utility` 生成顺序不跟随源码顺序，产物中 `.library-view{overflow:hidden}` 排在合集/收藏视图的 `overflow-y:auto` 之后将其覆盖。通过给两个 utility 追加双类规则（specificity (0,2,0)）与生成顺序脱钩。
- **合集加载失败无重试**：桌面端启动早期后端未就绪（日志可见约 90s 端口等待）属常见瞬时故障，此前拉取失败一次即定格错误态。现自动静默重试一次（1.5s），仍失败才显示错误，且两个错误态均支持手动重试。
- 修正 `versioned_migrations_are_idempotent` 断言（迁移阶梯在 v4.1.9 已加 v3 消息树分支，断言未跟上）。

以上图书馆分页、合集/收藏滚动、合集加载重试三项修复已同步提交上游 PR [#91](https://github.com/wxyhgk/retain-pdf/pull/91)。

### 变更

- **更新检测源切换到 Fork**：桌面端"检查更新"的查询目标由上游 `wxyhgk/retain-pdf` 改为本仓库（`desktop/package.json` 的 `homepage` 在构建期生成前端使用的 `GITHUB_REPO`）。注意：更新检测地址在构建时写入安装包，只有本版本及之后的安装包查询 Fork 的 Releases，更早的安装包仍查询上游。
- 首页顶栏仓库链接指向本 Fork。

### 维护

- `.gitignore` 补充忽略 `secrets/`、本地 docker compose override 与 `.codegraph/`，防止误提交凭据。

### 安装包

- Windows：`RetainPDF-Windows-4.1.11-Setup.exe`（NSIS 安装包）
- macOS：`RetainPDF-Mac-4.1.11.dmg`（Apple Silicon）
- Linux：`RetainPDF-Linux-4.1.11.deb`

[v4.1.11]: https://github.com/Dongyurocket/retain-pdf/releases/tag/v4.1.11
