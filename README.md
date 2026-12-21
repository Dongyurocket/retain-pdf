# RetainPDF：PDF 保留排版翻译工具

> **说明**：本项目基于原开源项目 [wxyhgk/retain-pdf](https://github.com/wxyhgk/retain-pdf) 进行二次开发。如需查看原项目或上游主线，请前往原项目仓库：[https://github.com/wxyhgk/retain-pdf](https://github.com/wxyhgk/retain-pdf)。
> 本仓库主要维护桌面端增强特性、更新检测与发布包，详细改动与更新记录见 [CHANGELOG.md](CHANGELOG.md)。

<p align="center">
  <img src="resources/brand/RetainPDF-github.svg" alt="RetainPDF" width="320" />
</p>

<p align="center">
  <strong>在保留版面、公式与结构的前提下进行 PDF 翻译，适用于科研与技术文档</strong>
</p>

<p align="center">
  <a href="https://github.com/Dongyurocket/retain-pdf/releases/latest"><img src="https://img.shields.io/github/v/release/Dongyurocket/retain-pdf?color=blue&label=Latest%20Release" alt="Latest Release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License" /></a>
</p>

开源社区做保留排版的项目不少，但大多围绕可复制、可编辑的 PDF 以及行内公式不复杂的场景。

RetainPDF 从设计之初就致力于解决各类 PDF 的保留排版翻译问题，尤其是图片型/扫描版 PDF，以及复杂行内公式的提取与精确排版回填。

在保留排版翻译场景中，RetainPDF 针对翻译后 PDF 的体积控制、排版保真度、运行速度和字号自适应等关键体验进行了深度工程优化。同时，项目采用前后端分离架构，打通了 OCR、翻译、排版渲染与 Windows 桌面端交付全链路，模块间保持解耦，既方便开箱即用，也便于二次开发与组件替换。

### 方案对比

| 特性 | PDFMathTranslate | PolyglotPDF | Doc2X | RetainPDF |
| --- | --- | --- | --- | --- |
| 扫描型 / 图片型 PDF | ❌ | ❌ | ✅ | ✅（支持 PaddleOCR / MinerU） |
| 复杂行内公式保护与渲染 | ❌ | ❌ | ✅ | ✅（Typst 引擎深度渲染） |
| 翻译模型灵活性 | ❌ 固定 | ❌ 固定 | ❌ 闭源 | ✅ 支持任意 OpenAI 兼容端点 / 自定义参数 |
| 代码块防误翻 | ❌ | ❌ | ❌ | ✅ |
| 专业术语表（Glossary） | ❌ | ❌ | 弱 | ✅（支持 CSV / TXT 拖拽批量导入） |
| 表格控制 | 弱 | 弱 | 中 | ✅（可配置开关与提取） |
| 排版保真度 | 一般 | 一般 | 强 | 强 |
| PDF 压缩与体积优化 | 一般 | 一般 | 弱 | ✅（持续工程优化） |
| 开放性与自动化 API | ✅ | ✅ | ❌ 不开放 | ✅（全开源 + API / MCP 支持） |

---

## ✨ Fork 增强特性

相比上游版本，本 Fork 按能力对桌面端实用性、灵活性与工程稳定性做了系统增强（逐版本详细记录见 [CHANGELOG.md](CHANGELOG.md)）：

- **🎛️ 设置中心与运行能力联动**
  - 提供 API 设置、翻译与 Agent、渲染与排版、运行与存储、术语表、外观、更新七个面板，配置贯通 Web / Windows 桌面端、新建任务、书架翻译与阶段重试。
  - 通过 `GET /api/v1/capabilities` 动态获取 Provider 生效上传限额（无统一 50 MB 硬限制；Paddle 本地大文件满足条件时自动分片）以及引擎与扩展就绪状态；「运行与存储」与对应面板支持核心资产（字体 / Typst）及可选运行资产（`rpr_fit` 精准排版引擎、`scan_ocr` 扫描件公式编号识别）的按需安装与进度追踪。
- **🤖 多模型端点、双 OCR 与凭证安全**
  - **翻译模型**：支持官方 DeepSeek 及任意 OpenAI 兼容端点（Base URL / Full URL）、温度 / Top P / 超时 / 重试 / 思考强度 / 并发微调，以及多行自定义翻译规则；不支持余额查询的自定义端点提示后自动放行。
  - **双 OCR 引擎**：支持 PaddleOCR 与 MinerU 双引擎及独立 Token 校验。`PaddleOCR-VL-1.8` 默认关闭跨页重组、跨页合表与标题层级重建（保留显式保存设置）；MinerU 开放模型版本、语言及公式 / 表格识别开关。
  - **零明文凭证契约**：桌面端使用 Electron `safeStorage` 加密存储凭证并在凭证变更后按空闲自动热重启后端；`jobs.db` 与 Stage Spec 不落盘明文密钥，支持白名单 `credential_ref` 解析并显式拦截误传的 `safe:v1:` 密文（详见 [ADR-0008](doc/adr/0008-credential-redaction-and-allowlisted-credential-ref.md)）。
- **🧠 翻译韧性、术语表与质量门禁**
  - 支持 `fast` / `sci` / `precise` 模式、translation / table / toc Agent 与修复档位（`fast` / `quality`）；支持 `.csv` / `.txt`（含 Tab 分隔与 UTF-8 BOM）拖拽批量导入术语表及样例模板下载。
  - **流式与调度加固**：402 欠费快速失败、SSE 原始字节流解码与空流补偿、跨栏跨页续接排除图注、快队列双向动态窃取与加权并发分配、`workers=0` 对本地 / 私网端点自动收紧并发，以及长文档（>40 页）默认进程超时自适应放宽。
  - **严格导出闸门**：导出前自动重试一次阻塞未译块，默认严格阻断并标记 `translation_unresolved_items`；仅在显式开启 `allow_partial_export` 时保留原文并标注 `〔未翻译〕` 提示。
- **🎨 排版保真、原地重渲染与彻底重跑**
  - 支持 `typst`（默认）与 `rpr_fit`（需 Node ≥22.8 与渲染运行时就绪）双引擎、`pikepdf_text_strip` / `typst_fill` 底本清理、目录与符号表原位替换，以及超链接裁剪作用域修复与原文链接注释清理。
  - 已有译文支持带参数**原地重渲染**（复用译文并备份旧 PDF）；状态卡支持**彻底重跑双模式**（按当前设置或原任务快照重跑，绕过 OCR 与翻译缓存、保留原始选页范围并提交前核对关键参数）。
- **📖 图书馆、阅读器与整本 AI 问答**
  - 图书馆支持真实分页（24 项 / 页）、删除防竞态与产物就绪实时同步；阅读器引入 ±5 页视口虚拟化与确定性无刷新关闭，大幅降低百页以上大文档内存占用。
  - 阅读器选区支持服务端收藏 / 摘录（跨首页与阅读器同步编辑备注与定位）；整本 AI 问答（`/api/v1/ai/ask`）支持独立模型 / Full URL 配置与手动压缩历史记忆。
- **🛡️ Windows 桌面端与服务健壮性**
  - 主 API、multipart 与 AI 服务启动时按候选顺序做真实 bind 探测，实际端口写入 `runtime-ports.json`（详见 [本地启动与配置](doc/core/api/local-dev.md)）；退出时同步清理子进程树；内置 Worker 产物完整性校验、父子取消传播与重启后孤立 `running` / `queued` 任务回收；客户端支持一键检查本 Fork Releases 更新。

---

## 效果图

### SCI 论文

<p align="center">
  <img src="resources/brand/readme-gallery/image%201.png" alt="SCI 示例 1" width="860" />
</p>

<p align="center">
  <img src="resources/brand/readme-gallery/image%202.png" alt="SCI 示例 2" width="860" />
</p>

### 图片型 / 扫描版 PDF

<p align="center">
  <img src="resources/brand/readme-gallery/image%203.png" alt="扫描版示例 1" width="860" />
</p>

<p align="center">
  <img src="resources/brand/readme-gallery/image%207.png" alt="扫描版示例 2" width="860" />
</p>

### 图书类

<p align="center">
  <img src="resources/brand/readme-gallery/image%204.png" alt="图书示例 1" width="860" />
</p>

<p align="center">
  <img src="resources/brand/readme-gallery/image%205.png" alt="图书示例 2" width="860" />
</p>

<p align="center">
  <img src="resources/brand/readme-gallery/image%206.png" alt="图书示例 3" width="860" />
</p>

---

## 快速开始

### 桌面端下载（推荐日常使用）

前往 [GitHub Releases](https://github.com/Dongyurocket/retain-pdf/releases/latest) 下载最新安装包（当前源码版本以 [desktop/package.json](desktop/package.json) 与 [CHANGELOG.md](CHANGELOG.md) 为准，当前为 `5.1.0`）：

- **Windows**：`RetainPDF-Windows-<version>-Setup.exe`（NSIS 安装包，Windows 10/11 x64；具体文件名以 Releases 为准）

本项目只发布 Windows 桌面端，不提供 macOS / Linux 安装包。

#### Windows 桌面端界面

<p align="center">
  <img src="resources/brand/RetainPDF-desktop.png" alt="RetainPDF Windows 桌面端" width="860" />
</p>

### 使用指引

1. **配置 OCR 与翻译模型**：
   - 打开应用，点击右上角进入 **设置 → API 设置**。
   - **OCR 设置**：选择使用 PaddleOCR 或 MinerU，输入对应的 Token 并测试连通性。
   - **翻译模型设置**：输入模型名称（如 `deepseek-chat` 或任意兼容模型名）、API Key 与接口地址（Base URL 或 Full URL）。可根据需要在高级参数区调节温度、并发、思考强度或自定义翻译规则。
2. **导入术语表（可选）**：
   - 进入 **设置 → 术语表**，可一键下载 CSV / TXT 模板，填充专业术语后拖入面板完成批量导入。
3. **按需调整翻译与排版**：
   - 「API 设置 → 任务选项」选择翻译模式与并发；「翻译与 Agent」配置 Agent、记忆和修复档位；「渲染与排版」设置引擎、字体与目录 / 符号表替换；「运行与存储」查看或按需安装运行资产并配置桌面运行项。
4. **上传并翻译**：
   - 返回首页，上传待处理的 PDF 文件，按需选择工作流模式（SCI 论文 / 图书），点击开始翻译。
   - 翻译完成后，可在图书馆中查看、翻阅或直接下载排版保留的 PDF 与 Markdown ZIP 产物包。
   - 已有译文可原地调整排版重渲染，或通过状态卡按当前设置 / 原任务快照彻底重跑；阅读器选区可加入收藏 / 摘录。

---

### Docker 部署（自行构建，适合局域网 / 团队服务）

> 定位说明：桌面客户端只支持 Windows（Windows 10/11 x64）。本节是面向 Linux 服务器的 Web 化部署方式，与桌面客户端的平台支持范围无关。

本仓库**不再发布官方 Docker 镜像**，也没有自动构建并推送镜像的 CI。需要容器部署时请从源码本地构建，构建产物只留在本机。

仓库内保留完整的 Docker 构建与编排配置：

- [docker/delivery/README.md](docker/delivery/README.md)
- [docker/delivery/docker-compose.yml](docker/delivery/docker-compose.yml)
- [docker/build-images.sh](docker/build-images.sh)：本地构建镜像的脚本（只构建，不推送）

基本部署步骤：

```bash
git clone https://github.com/Dongyurocket/retain-pdf.git
cd retain-pdf/docker/delivery
docker compose up -d --build
```

`docker compose` 默认使用 `retainpdf-app:latest` / `retainpdf-web:latest` 这两个本地镜像名；镜像不存在时按 compose 里的 `build` 配置从仓库源码构建。首次构建要下载基础镜像与依赖，耗时通常在十几分钟量级。

启动后默认访问地址：

```text
http://127.0.0.1:40001
```

默认端口说明：

- `40001`：Web 前端页面
- `41000`：Rust API 服务
- `42000`：multipart 异步文件提交接口

#### 单独构建镜像

```bash
./docker/build-images.sh local
cd docker/delivery
APP_IMAGE=retainpdf-app:local WEB_IMAGE=retainpdf-web:local docker compose up -d
```

脚本接受自定义 tag（如 `./docker/build-images.sh v5.1.0`），并透传 `http_proxy` / `https_proxy` 等构建参数；需要交叉构建时可用 `PLATFORMS=linux/arm64 ./docker/build-images.sh local`（走 buildx）。

#### 源码更新后重新构建

```bash
cd retain-pdf
git pull
cd docker/delivery
docker compose up -d --build
```

重建会替换容器，`app_data` 数据卷里的任务、图书馆与上传文件保留。

---

## 致谢与原项目

本项目基于原开源项目 [wxyhgk/retain-pdf](https://github.com/wxyhgk/retain-pdf) 开发，感谢原作者 [wxyhgk](https://github.com/wxyhgk) 及开源社区贡献者的优秀工作。如想查看或了解原项目，请访问：

- **原项目仓库**：[https://github.com/wxyhgk/retain-pdf](https://github.com/wxyhgk/retain-pdf)

---

## 开发者

### 文档入口

- **查全仓文档总图与跨层术语表**：[doc/README.md](doc/README.md)、[GLOSSARY.md](GLOSSARY.md)
- **参与开发、本地启动与桌面端打包**：[CONTRIBUTING.md](CONTRIBUTING.md)、[本地启动与配置](doc/core/api/local-dev.md)、[desktop/README.md](desktop/README.md)
- **接入或调试对外 HTTP API**：[API 总入口](doc/core/api/index.md)（总览与最新路由）、[API Wiki](doc/api/README.md)（分场景参数详表）
- **修改 Rust API 架构与模块边界**：[backend/rust_api/README.md](backend/rust_api/README.md)
- **修改 Python OCR / 翻译 / 渲染流水线**：[backend/scripts/README.md](backend/scripts/README.md)、[Pipeline 阶段契约](backend/scripts/runtime/pipeline/README.md)
- **修改前端设置中心与界面能力**：[前端专题索引](doc/core/frontend/README.md)、[frontend/README.md](frontend/README.md)
- **查阅架构决策（ADR）与外部资料**：[doc/adr/README.md](doc/adr/README.md)、[doc/reference/README.md](doc/reference/README.md)
- **查阅历史计划与过程归档**：[doc/ops/README.md](doc/ops/README.md)、`doc/plans/`（含历史验收记录，不作现行规范）

### 代码与模块说明

- [后端脚本说明](backend/scripts/README.md)
- `frontend/`：当前生产前端，也是桌面端 bundle 的输入目录；index/reader/detail 三页均已迁移为 React SPA（`src/pages/`，esbuild 构建打包）。
- `desktop/`：Electron 桌面端打包与运行壳。
- `backend/`：Rust API、Python 流水线核心算法与相关服务。
- `docker/`：Dockerfile、本地构建脚本与交付 compose 配置（不发布官方镜像，需要时本地构建）。
- `mcp/`：stdio MCP 桥接实现，供 AI Agent 自动化调度本地 RetainPDF。

### 核心开发状态与方向

RetainPDF 目前具备完整的产品链路：

- **Rust API**：负责任务状态机、图书馆文档管理、事件流广播、产物引用与进程编排。
- **Python Pipeline**：负责版面 OCR 归一化、智能翻译、公式保护、排版对齐渲染与 PDF 生成。
- **Frontend & Desktop**：三页 React SPA 与 Electron 壳，支持 Windows 本地运行与局域网 Web 访问。

持续关注与改进的方向包括：

- 复杂扫描版面与公式的排版保留精度
- 长段落与紧密公式混合排版下的文字避让与字体自适应
- 翻译一致性与术语注入效果
- Windows 工程化构建与轻量化部署

欢迎对 PDF 解析、排版渲染、大模型翻译应用感兴趣的开发者共同探讨与贡献！

---

## License

本项目遵循 [MIT License](LICENSE)。
