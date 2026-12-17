# RetainPDF 前端（生产主站）

`frontend/` 是当前生产前端与 Windows 桌面端 bundle 输入目录（三页静态 SPA：`index` / `detail` / `reader`，esbuild + Tailwind 4）。仓库根目录的 `frontend-react/` 是独立 Vite 迁移区（端口 40002），不替代本目录。

## 常用命令与桌面同步

```bash
npm run build        # 编译按页 CSS (dist/css/*.css + 兼容 styles.css) + JS + 版本戳
npm run typecheck
npm test
npm run visual:check
python scripts/serve_static.py --host 127.0.0.1 --port 40001 --root .
```

修改 `frontend/src/**` 后，必须同步到桌面端 bundle 并在提交前验收：

```bash
npm --prefix desktop run sync-frontend
npm --prefix desktop run verify-frontend-sync
```

## 按任务触发路由

| 触发场景 | 权威文档 | 状态 |
| :--- | :--- | :--- |
| 改 v5 设置中心、能力探针、原地重渲染、收藏或桌面配置联动 | [前端专题索引](../doc/core/frontend/README.md) | Canonical |
| 查全站源码布局、双 `features` 树与页面边界 | [src/FEATURES.md](./src/FEATURES.md) | Canonical |
| 改 CSS 拆包（`home`/`detail`/`reader`/`reader-legacy`）与样式隔离 | [src/styles/README.md](./src/styles/README.md) | Canonical |
| 改主页 React 功能域或页面装配 | [src/pages/home/features/README.md](./src/pages/home/features/README.md)、[src/pages/home/composition/README.md](./src/pages/home/composition/README.md) | Canonical |
| 改阅读器（默认 react-pdf vs 共享 ports vs legacy） | [src/pages/reader/README.md](./src/pages/reader/README.md)、[src/js/reader/README.md](./src/js/reader/README.md) | Canonical |
| 改任务详情页与 external 依赖规则 | [src/pages/detail/README.md](./src/pages/detail/README.md) | Canonical |
