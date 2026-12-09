# source_cleanup 策略

`render.source_cleanup_strategy` 控制渲染前如何处理原 PDF 里的原文，默认 `pikepdf_text_strip`。

| 值 | 当前语义 |
| --- | --- |
| `pikepdf_text_strip` | 先做 content-stream text-op 删除，再由 Typst 翻译块背景做视觉覆盖。公式区域作为保护区保留。 |
| `typst_fill` | 不做物理删除，只用 Typst 背景块覆盖原文。 |
| `bbox_text_strip`、`legacy`、`redact_restore_formulas` | 兼容别名，当前行为等同 `pikepdf_text_strip`。 |

五个值均通过 Rust API 校验，并随 stage spec 传入 worker。该参数与 `render.engine`、`render.render_mode`、`render.toc_mode`、`render.symbol_replace` 分别配置。

## 前端与诊断

设置中心「渲染与排版」提供 `pikepdf_text_strip` 与 `typst_fill` 两个选择。配置归一化与 API 仍接受三个兼容别名，供旧配置和历史任务回放。

已有译文可通过 `retry-stage` 的 `overrides.render.source_cleanup_strategy` 原地重渲染，比较不同清理效果，无需重跑翻译。翻译阶段的源预热和最终渲染必须采用相同策略，才能复用缓存 manifest。

物理删除失败后的 Typst 遮盖兜底记录在 `GET /api/v1/jobs/{job_id}/diagnostics` 的可选 `render_diagnostics` 中，例如 `typst_cover_fallback_pages` 和 `typst_cover_fallback_items`；这些记录本身不代表任务失败。

参见 [渲染参数](./01-渲染参数.md) 和 [权威渲染契约](../../../backend/rust_api/RENDER_OPTIONS_CONTRACT.md)。
