> Status: Canonical | Scope: Python 依赖单一事实源维护与同步规范 | Code Truth: `pyproject.toml`

# Python 依赖单一事实来源

仓库的 Python 依赖唯一真源是根目录 [pyproject.toml](../../../pyproject.toml)。本文只定义维护规则与同步步骤；具体依赖清单与版本锁直接查看 `pyproject.toml`，不在文档中重复手抄。

## 真源分区（`pyproject.toml`）

- 运行时依赖：`[project].dependencies`
- 测试依赖：`[project.optional-dependencies].test`
- Python 版本约束：`[project].requires-python`
- 非 Python 外部二进制依赖：`[tool.retain_pdf].external-binaries`

## 生成产物（禁止手改）

下列文件由同步脚本从 `pyproject.toml` 自动生成：

- [docker/requirements-app.txt](../../../docker/requirements-app.txt)
- [docker/requirements-test.txt](../../../docker/requirements-test.txt)
- [desktop/requirements-desktop-windows.txt](../../../desktop/requirements-desktop-windows.txt)（Windows 桌面端发布消费）
- [desktop/requirements-desktop-posix.txt](../../../desktop/requirements-desktop-posix.txt)（仅容器与历史脚本兼容）
- [desktop/requirements-desktop-macos.txt](../../../desktop/requirements-desktop-macos.txt)（仅历史脚本兼容；本仓库不发布 macOS 桌面客户端）

## 修改与校验步骤

1. 在 [pyproject.toml](../../../pyproject.toml) 中增删或调整依赖版本。
2. 在仓库根目录执行同步脚本，重生成全部 requirements 文件：

```bash
python backend/scripts/devtools/sync_python_requirements.py --repo-root .
```

3. 提交前执行漂移检查，确认退出码为 `0`：

```bash
python backend/scripts/devtools/sync_python_requirements.py --repo-root . --check
```

4. 如需同步刷新静态 import 扫描快照（`doc/core/python/pipeline_dependencies.*`），执行：

```bash
python backend/scripts/devtools/extract_pipeline_requirements.py \
  --repo-root . \
  --json-out doc/core/python/pipeline_dependencies.json \
  --markdown-out doc/core/python/pipeline_dependencies.md \
  --runtime-req-out doc/core/python/pipeline_runtime_requirements.in \
  --test-req-out doc/core/python/pipeline_test_requirements.in
```
