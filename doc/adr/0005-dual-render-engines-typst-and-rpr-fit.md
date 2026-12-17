> Status: Accepted

# 0005 双渲染引擎共存（`typst` 默认 + `rpr_fit` 能力探测按需启用）

## 背景

ADR-0002 确立了 Typst 作为默认译文叠加引擎。但随着高密度学术论文和复杂排版场景扩展，项目引入了基于 Node.js 的 `rpr_fit` 排版引擎（位于 `backend/rendering-engine/`），需要 Node ≥ 22.8 与独立 npm 依赖。在 Windows 桌面安装包与轻量 Docker 环境中，不能强迫所有用户默认安装完整 Node 渲染运行环境，也不能在缺失依赖时导致任务静默崩溃。

## 决策

保留 `typst` 作为全局默认渲染引擎，同时把 `rpr_fit` 作为显式可选引擎通过 `render.engine` 接入：

- 服务端通过只读接口 `GET /api/v1/capabilities`（离线探针、短超时、不触发下载或安装）报告 `render_engines.rpr_fit.available` 与不可用原因。
- 前端先查能力探针；`rpr_fit` 未就绪时在 UI 中禁用并展示原因，提交前复查实际引擎。
- Worker 在 `rpr_fit` 运行条件不满足时允许按契约回退至 `typst`；`render.engine = "rpr"` 统一归一化为 `rpr_fit`。

## 后果

- 渲染参数契约（`backend/rust_api/RENDER_OPTIONS_CONTRACT.md`）与 Stage Spec 必须透传 `engine` 及引擎专属参数（如 `rpr_font_weight`）。
- 无法以“移除 Typst”简化渲染栈；两套引擎必须共享上游 `document.v1` 与翻译产物，不得各自侵入翻译或 OCR 阶段。

## 被拒替代方案

- **用 `rpr_fit` 全面替换 Typst**：会大幅增加桌面端安装包体积与 Node 运行时维护风险，且破坏已有 Typst 资产与离线回退路径。
- **在服务端启动或探针请求时自动联网安装 Node/npm 依赖**：在离线/受限网络环境下不可控，违背“能力探针只读无副作用”原则。
