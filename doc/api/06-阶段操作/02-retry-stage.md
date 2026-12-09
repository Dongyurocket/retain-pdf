# retry-stage

## 接口

```http
POST /api/v1/jobs/{job_id}/retry-stage
```

用于用户主动从某个阶段重新执行后续流程。

## 请求示例

```json
{
  "stage": "translation",
  "mode": "from_stage",
  "create_new_job": true,
  "overrides": {
    "translation": {
      "model": "deepseek-v4-flash",
      "workers": 100
    },
    "render": {
      "compile_workers": 8
    }
  }
}
```

## 阶段语义

- `ocr`: 复用 source PDF，重跑 OCR -> translation -> render。
- `translation`: 复用 source PDF + OCR 结果，重跑 translation -> render。
- `render`: 复用 source PDF + OCR 结果 + 翻译结果，只重跑 render。

## 响应示例

```json
{
  "job_id": "new-job-id",
  "source_job_id": "old-job-id",
  "status": "queued",
  "workflow": "book",
  "rerun_from_stage": "translation",
  "reused_artifacts": ["source_pdf", "ocr_result"],
  "rerun_stages": ["translation", "render"]
}
```

前端按响应 `job_id` 进入正常轮询；原地重渲染时它与原 job 相同。

## 参数覆盖与原地重渲染

`create_new_job` 默认 `true`。只有 `stage=render` 可设 `false`，复用原 job、源 PDF 与译文并替换渲染产物；OCR / 翻译重试创建新任务。先读 [stage-actions](./01-stage-actions.md)，queued / running 时不能直接重试。

`overrides` 接收 `ocr`、`translation`、`render`、`runtime` 分组，只发送用户变更字段，与原参数合并后按创建任务的模型校验；未知分组或非法值会被拒绝。前端提交前检查实际使用的引擎能力，保留旧 PDF 至参数校验通过。

[渲染参数](../05-渲染/01-渲染参数.md) 提供原地重渲染示例；翻译模式与 Agent 覆写见 [翻译参数](../04-翻译/01-翻译参数.md)。

## 与 resume 的区别

- `resume` 更偏失败后的恢复。
- `retry-stage` 是用户主动从指定阶段重跑，成功任务也可以用。
