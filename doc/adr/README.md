> Status: Canonical | Scope: 架构决策记录（ADR）索引与新增门槛 | Code Truth: `doc/adr/`

# 架构决策记录（ADR）

ADR 只记录同时满足三个条件的架构决定：**难逆转**、**缺上下文会让后来者困惑**、**确实做过真实权衡**。普通需求变更或常规缺陷修复不写 ADR。

## 决策台账

| 编号 | 决策主题 | 状态 |
| :--- | :--- | :--- |
| [0001](./0001-use-document-v1-as-ir.md) | 使用 `document.v1` 作为 OCR 到下游的统一中间表示 | Accepted |
| [0002](./0002-use-typst-for-overlay-rendering.md) | 使用 Typst 作为翻译文字叠加渲染引擎 | Accepted（由 ADR-0005 扩展为双引擎） |
| [0003](./0003-guard-python-boundaries-with-architecture-checks.md) | 用架构检查脚本守住 Python 模块边界 | Accepted |
| [0004](./0004-rendering-layer-boundaries.md) | 渲染层按 `workflow/analysis/source/layout/output` 分层 | Accepted |
| [0005](./0005-dual-render-engines-typst-and-rpr-fit.md) | 双渲染引擎共存（`typst` 默认 + `rpr_fit` 能力探测按需启用） | Accepted |
| [0006](./0006-windows-only-desktop-and-dynamic-port-binding.md) | 桌面端仅发布 Windows 并采用动态 bind 探测端口 | Accepted |
| [0007](./0007-stage-spec-subprocess-boundary-between-rust-and-python.md) | Rust API 与 Python 流水线通过只读 Stage Spec 文件解耦子进程 | Accepted |
| [0008](./0008-credential-redaction-and-allowlisted-credential-ref.md) | 凭证零明文落盘与白名单 `credential_ref` 跨端契约 | Accepted |

## 编写格式

- 命名：`NNNN-short-slug.md`（扫描本目录最大编号递增）。
- 顶部标注 `> Status: Accepted | Proposed | Deprecated | Superseded by ADR-NNNN`。
- 正文只需回答：背景、决策、后果与（仅当有参考价值时）被拒替代方案；不混入操作命令或时点验收流水账。
