# 前端文档

这里存放前端联调、主题与图标设计、迁移方案、状态检查和优化记录。

## 联调与检查

- [前端状态 Smoke](./status_smoke.md)
- [前端优化记录](./optimization_notes.md)
- [前端状态 Smoke 最新报告](../../ops/reports/frontend-status-smoke-latest.json)
- [图书馆 API 联调清单](./frontend-library-api.md)

## 主题与图标

- [主题系统设计](./theme-system/THEME_SYSTEM.md)
- [新增主题指南](./theme-system/ADDING_A_THEME.md)
- [装饰包契约](./theme-system/DECOR_PACKS.md)
- 皮肤设计：[江南](./theme-system/skins/jiangnan.md)、[墨家](./theme-system/skins/mojia.md)
- [实验装饰资产](./theme-system/experimental-ornaments/README.md)
- [图标设计说明](./icon-design/ICON_BRIEF.md)
- [图标设计记录](./icon-design/notes.md)
- [图标交付目录](./icon-design/deliverables/README.md)与[预览](./icon-design/deliverables/preview/index.html)
- [图标预览生成脚本](./icon-design/build_preview.py)

## 迁移与阅读器导航

- [React 最近任务迁移蓝图](./react-migration-recent-jobs-blueprint.md)
- [React 对话框迁移蓝图](./react-migration-dialogs-blueprint.md)
- [React 旧实现审计](./react-migration-legacy-audit.md)
- [阅读器与首页无刷新导航](./reader-home-navigation/soft-reader-no-refresh.md)

相关后端设计见 [AI Runtime 文档](../ai-runtime/README.md)。

主要代码入口：

- `frontend/src/js/`
- `frontend/src/styles/`
- `frontend/package.json`

桌面端同步：

- 修改 `frontend/src/**` 后，运行 `npm --prefix desktop run sync-frontend`，它会重新构建网页前端并同步到 `desktop/app/frontend`。
- 提交前运行 `npm --prefix desktop run verify-frontend-sync`，它会先同步桌面前端，再跑桌面前端 smoke，避免 Electron 打包继续使用旧页面。
