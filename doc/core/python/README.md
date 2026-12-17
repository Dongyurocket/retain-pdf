# Python 后端文档索引

本目录覆盖 Python 后端架构边界、翻译层契约与依赖单一事实源规范。流水线阶段入口与目录契约见 [backend/scripts/README.md](../../../backend/scripts/README.md)。

## 按任务触发路由

| 触发场景 | 权威文档 | 文体 (Diátaxis) | 状态 |
| :--- | :--- | :--- | :--- |
| 改 Python 模块依赖方向或新增跨层 import | [Python 后端架构边界](./architecture.md) | Reference | Canonical |
| 改翻译工作流、上下文/术语记忆或 LLM 编排 | [翻译层说明](./translation.md) | Reference | Canonical |
| 增删 Python 依赖并同步 Docker/桌面端 requirements | [Python 依赖单一事实来源](./dependency_source_of_truth.md) | How-to / Reference | Canonical |
| 查看静态 import 扫描生成的依赖快照 | [pipeline_dependencies.md](./pipeline_dependencies.md) / [JSON](./pipeline_dependencies.json) | 生成产物 | 自动生成 |

## 核心真源约束

- 依赖唯一真源为仓库根 [pyproject.toml](../../../pyproject.toml)；修改后执行 `python backend/scripts/devtools/sync_python_requirements.py --repo-root .` 同步各目标 requirements 文件，不直接手改生成产物。
- 架构边界由 `python backend/scripts/devtools/check_pipeline_architecture.py` 机械守门。
