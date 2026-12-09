# 前端与桌面端贡献指南

## 目录边界

- `frontend/`：生产前端，index / reader / detail 三页 React SPA（`src/pages/`），esbuild + Tailwind 4 构建；也是桌面 bundle 的输入。
- `frontend-react/`：新 React 前端迁移区，当前不直接替代 `frontend/`。
- `desktop/`：Electron 桌面端打包。
- `desktop/app/frontend/**`：桌面端实际读取的前端 bundle，不应该作为主要编辑入口。

## 本地启动

初次启动或修改源码后先运行 `npm --prefix frontend run build`。

```bash
cd frontend
python3 -m http.server 40001 --bind 0.0.0.0
```

React 迁移区如需单独启动：

```bash
cd frontend-react
npm run dev
```

默认端口：`40002`。该入口仍是迁移区，不直接替代生产 `frontend/`。

默认端口：

- Web 前端：`40001`
- Rust API：`41000`
- multipart 异步提交 API：`42000`

前端 API base 规则见 [本地启动与配置](../api/local-dev.md)。

## 桌面端同步

修改 `frontend/src/**`、`frontend/*.html`、`frontend/src/styles/**` 或其他会进入桌面端 bundle 的前端资源后，必须同步桌面端：

```bash
npm --prefix desktop run verify-frontend-sync
```

这个命令会重新构建静态前端、同步到桌面端 bundle，并跑桌面端前端 smoke。

## 改动规则

- 设置中心 Tab 为 `api`、`translation`、`rendering`、`runtime`、`glossary`、`appearance`、`update`；保留既有 DOM ID、data 属性与 `forceMount + hidden` 契约。
- 新参数应贯通持久化、桌面配置、新建任务、书架翻译和阶段重试；渲染表单仅提交差异 overrides，原地重渲染使用 `stage=render`、`create_new_job=false`；按当前翻译设置重试时显式覆盖当前翻译配置。
- 引擎可用性和 OCR 限额优先读 `/api/v1/capabilities`，提交前检查实际使用的引擎；服务端负责最终校验。
- 首页与阅读器收藏共同使用服务端 favorites CRUD；AI 问答走 `/api/v1/ai/ask`，新代码不消费已废弃的 `fetchReaderAiChat`。

- 不要只改 `desktop/app/frontend/**`，应改 `frontend/**` 源文件后同步。
- UI 逻辑优先放到现有 feature/controller/view 模块，不要把新流程塞回一个大入口文件。
- 新增下载、reader、状态卡、术语表能力时，确认桌面端 bundle 也能通过 `npm --prefix desktop run verify-frontend-sync`。
- 前端需要新增 API 字段时，先确认后端是否有稳定 view/projection，不要让前端从内部 payload、raw artifact 或数据库字段里猜。
- `frontend-react/` 的改动应明确是迁移区能力，除非 PR 目标就是切换生产入口。

## 常用检查

```bash
npm --prefix frontend run typecheck
npm --prefix frontend test
npm --prefix frontend run visual:check
npm --prefix frontend run build
npm --prefix desktop test
npm --prefix desktop run verify-frontend-sync
```

以上构建 / 同步会改写 bundle、CSS 和版本文件；纯文档改动无需运行。能力与参数契约、组件和视觉基线由 `frontend/tests/phase*-*.test.mjs` 与 `visual:check` 覆盖。实现入口与桌面运行设置见 [前端文档](../frontend/README.md)。

前端端到端状态 smoke 会真实提交任务，通常需要本地 Rust API、OCR token、模型 key 和样本 PDF；具备这些条件时再跑：

```bash
cd frontend
npm run smoke:status -- --file ../data/temPDF/test1.pdf
```
