# Rust API 实现与边界索引

本目录覆盖 Rust 后端的实现契约、事件与失败协议、Artifact 四层边界和 `job_runner` 运行态分层。

- **接入或查询对外 HTTP API（路由、参数、响应）** → [RetainPDF 后端 API 总入口](../api/index.md) 与 [API Wiki](../../api/README.md)
- **查 Rust crate 源码目录、架构门禁与 Stage Spec** → [backend/rust_api/README.md](../../../backend/rust_api/README.md)

## 现行权威文档（按任务触发路由）

| 触发场景 | 权威文档 | 文体 (Diátaxis) |
| :--- | :--- | :--- |
| 查后端侧基础响应约定与列表/状态读法 | [01-基础契约.md](./01-%E5%9F%BA%E7%A1%80%E5%A5%91%E7%BA%A6.md) | Reference |
| 改任务详情投影、时间线与事件流聚合 | [02-任务详情与事件.md](./02-%E4%BB%BB%E5%8A%A1%E8%AF%A6%E6%83%85%E4%B8%8E%E4%BA%8B%E4%BB%B6.md) | Reference |
| 改产物清单、下载入口与排错边界 | [03-产物与下载.md](./03-%E4%BA%A7%E7%89%A9%E4%B8%8E%E4%B8%8B%E8%BD%BD.md) | Reference |
| 查团队协作规范、分层落点与权限边界 | [04-协作与边界.md](./04-%E5%8D%8F%E4%BD%9C%E4%B8%8E%E8%BE%B9%E7%95%8C.md) | Reference |
| 守住 `provider raw -> normalized -> published -> download` 四层边界 | [10-Rust 侧 Artifact Boundary.md](./10-Rust%20%E4%BE%A7%20Artifact%20Boundary.md) | Reference |
| 改 Python 事件发射、Rust canonicalize 与失败协议 | [11-阶段事件与失败协议.md](./11-%E9%98%B6%E6%AE%B5%E4%BA%8B%E4%BB%B6%E4%B8%8E%E5%A4%B1%E8%B4%A5%E5%8D%8F%E8%AE%AE.md) | Reference |
| 改 `job_runner` 流程编排与子进程执行拆分 | [12-job_runner 边界.md](./12-job_runner%20%E8%BE%B9%E7%95%8C.md) | Reference |

> 历史兼容说明：原同目录下的 9 篇旧拆篇（`01-响应包装.md`～`09-协同开发约定.md`）已归档至 `archive/` 并标注 `Status: Archived`，仅供历史追溯，不作现行契约读取。
