# RetainPDF 文档总导航

用户下载安装与 Docker 本地构建入口见仓库根目录 [README.md](../README.md)；日常开发与提交门禁见 [CONTRIBUTING.md](../CONTRIBUTING.md)。

## 现行权威文档（按任务触发路由）

| 触发场景 | 唯一权威入口 | 文体 (Diátaxis) | 状态 |
| :--- | :--- | :--- | :--- |
| 接入对外 HTTP API、查鉴权/错误码/最新路由 | [API 总入口](./core/api/index.md) | Reference | Canonical |
| 查某类接口的详细请求字段、事件流与重试参数 | [API Wiki](./api/README.md) | Reference | Canonical |
| 查主线开发专题（Rust/Python/OCR/前端/AI/贡献） | [主线文档索引](./core/README.md) | 导航索引 | Canonical |
| 本地启动、动态端口、环境变量与排错 | [本地启动与配置](./core/api/local-dev.md) | How-to | Canonical |
| 改前端设置中心、能力探针、原地重渲染与桌面配置 | [前端专题索引](./core/frontend/README.md) | Reference / 索引 | Canonical |
| 改 AI 问答代理、会话压缩与 AI Runtime | [AI Runtime 设计索引](./core/ai-runtime/README.md) | Explanation / 索引 | Canonical |
| 理解跨层统一领域概念（如 `stage` vs `display_stage`） | [领域词汇表](../GLOSSARY.md) | Reference (Glossary) | Canonical |
| 桌面端同步、打包、动态端口与主进程测试 | [Windows 桌面端手册](../desktop/README.md) | How-to | Canonical |
| 理解不可逆架构决策与权衡理由 | [架构决策记录（ADR）](./adr/README.md) | Explanation (ADR) | Canonical |
| 查外部服务原始资料与专题算法参考 | [外部与专题参考资料](./reference/README.md) | Reference（外部） | 辅助参考 |

## 迭代方案、历史归档与过程记录

以下目录用于存放迭代实施方案、历史追溯与问题复盘；历史文档首行标有 `Status: Archived`，`doc/plans/` 中的待决策或进行中方案首行标有 `Status: Draft` 或 `Status: Active`：

- `doc/plans/`：迭代实施方案与 Phase 验收记录（如 `v5.0–v5.2` 归档记录及后续优化评审稿）。
- [运维与过程记录](./ops/README.md)：历史工程规划台账与自动生成的检查报告。
- `doc/problem/`：历史专项性能/架构调研记录。
