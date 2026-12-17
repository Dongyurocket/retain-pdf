> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/api/local-dev.md`

# 安装版 RetainPDF v5.0.2 任务频繁失败：根因分析与修复计划

> **文档性质**：故障诊断与修复实施计划。当前仅生成本文档，未修改 `backend/`、`frontend/`、`desktop/` 业务源码，也未改动用户数据。
> **诊断日期**：2026-12-10
> **诊断对象**：Windows 10/11 x64 安装版 RetainPDF 5.0.2（Electron，userData=`C:\Users\yusen\AppData\Roaming\retain-pdf-desktop`）
> **仓库基线**：`main` @ `906c212c4`（`v5.0.3` 发布基线）
> **证据范围**：`desktop-main.log`、`desktop-config.json`、`jobs.db`、`data/jobs` 下 3 个失败任务与 1 个成功对照任务、安装目录 `resources/`、仓库源码、本机 Magpie 网关日志，以及针对同一网关的真实请求复现。
> **脱敏说明**：`paddleToken`、`modelApiKey`、`jobs.db` 的 `request_json.ocr.paddle_token` 等敏感字段一律以 `<redacted>` 表示；本文不引用任何密钥原文。

---

## 0. 结论摘要

**本次 3 个失败任务由 2 个独立缺陷造成，不是 Paddle Token、模型 Key、网络代理、端口或 Typst/Python 依赖问题。**

| 编号 | 失败任务 | 直接原因 | 缺陷性质 |
|---|---|---|---|
| A | `20261210061115-abc231`、`20261210064112-031adb` | 翻译 SSE 流按 ISO-8859-1 解码并调用 `str.splitlines()`，中文 UTF-8 字节 `0x85` 被当作 U+0085 行分隔符，JSON 帧被截断，`json.loads` 抛 `JSONDecodeError`；该异常又被判定为不可重试，最终导出闸门因 6 个和 45 个未解决片段分别阻断两个任务 | 客户端代码 Bug，v5.0.2 与当前仓库 HEAD 均存在 |
| B | `20261209110259-61158c` | 复用的旧 OCR 产物中 `block.bbox` 已缩放到 PDF 点坐标，但 `geometry.bbox` 仍是 1224×1584 像素坐标；v5.0.x 新增页边界校验后直接拒绝该文档，且没有旧产物迁移逻辑 | 向后兼容缺陷，v5.0.2 与 HEAD 均未修复 |

**放大因素**（不是主因，但会提高失败率或把局部失败放大为整任务失败）：

1. “自动并发”在 DeepSeek 类模型上被后端解析为 **1000**，而前端选项上限是 8；本次两个失败任务分别使用 100 和 1000 个翻译 worker。
2. `JSONDecodeError` 被显式排除在可重试错误之外；本次 `retried_attempts=0`，73 个具备 2 次尝试额度的请求中没有一个进入第 2 次。
3. 导出闸门把 6/163 或 45/245 的未解决片段升级为整个任务失败，且错误摘要退化为“任务失败，但暂未识别出明确根因”。

**安装版与仓库状态**：本次涉及的 5 个 Python 文件在安装版 v5.0.2 与仓库 HEAD 之间归一化换行后逐字节一致；`v5.0.2..HEAD` 对这些文件无差异。**仓库当前没有修复这两个问题**。

**立即规避**：关闭“DeepSeek / LLM 流式请求”、把“并发请求数”设为 4、对旧文档执行“重新 OCR”或“彻底重跑”。**代码修复**：重写 SSE 帧读取与重试策略，增加旧产物几何迁移，并收紧自动并发与错误分类。

---

## 1. 调查范围与方法

### 1.1 证据来源

| 证据 | 位置 | 本次用途 |
|---|---|---|
| 桌面主进程日志 | `C:\Users\yusen\AppData\Roaming\retain-pdf-desktop\logs\desktop-main.log` | 版本、启动、端口、后端/OCR 子进程、渲染器告警 |
| 桌面配置 | `C:\Users\yusen\AppData\Roaming\retain-pdf-desktop\desktop-config.json` | 流式开关、并发、网关地址、OCR/翻译模型、私网开关 |
| 任务库 | `...\data\db\jobs.db`（只读 URI） | `jobs.stage`、`jobs.error`、`failure_json`、事件时间线 |
| 失败任务产物 | `...\data\jobs\20261210064112-031adb`、`20261210061115-abc231`、`20261209110259-61158c` | `translation_diagnostics.json`、`translation_review.json`、`logs/events.jsonl`、`logs/translate-only.stdout.log`、`stderr.log`、`ocr/normalized/document.v1.json` |
| 成功对照任务 | `...\data\jobs\20261209110305-911cb5` | 同网关、同 worker 数（较早版本）下的成功样本 |
| 安装目录 | `C:\Users\yusen\AppData\Local\Programs\RetainPDF\resources\` | 对比安装版 Python 脚本与仓库源码 |
| 仓库源码 | `c:\Users\yusen\Downloads\retain-pdf` | 定位代码路径、历史提交、测试缺口 |
| 本机网关 | Magpie `0.1.6066`，`127.0.0.1:3425`；日志 `C:\Users\yusen\AppData\Local\magpie\logs\app.log` | SSE 响应头、上游取消、网关版本 |
| 真实复现 | 使用同一 `baseUrl`、模型、凭证，直接请求 `/v1/chat/completions` | 复现 `JSONDecodeError`，对比三种解析方式与非流式路径 |

### 1.2 方法

1. 以只读 URI 打开 `jobs.db`，查询 `jobs`、`events`、`failure_json`，不对数据库执行写操作。
2. 读取任务目录下的诊断 JSON、stdout/stderr 与 `events.jsonl`，交叉核对时间线、HTTP 尝试次数和未解决片段。
3. 对安装版与仓库文件做归一化换行后的逐字节比较，并对 `v5.0.2`、`v5.0.3`/HEAD 的关键文件做差异检查。
4. 用同一网关复现：24 个并发流式请求分别按“当前写法”“强制 UTF-8”“原始字节按 `\n` 切分”解析；另发 3 个非流式请求验证旁路。
5. 用合成字符串最小化复现“中文 UTF-8 字节 `0x85` → Latin-1 U+0085 → `splitlines()` 截断”的机制。
6. 用成功任务 `911cb5` 与失败任务对照，排除凭证、额度、网关整体不可用等解释。

### 1.3 证据边界

- 复现请求使用相同网关、模型、`baseUrl` 和凭证，但提示词不是任务原始提示词；结论落在“SSE 帧读取逻辑”上，错误签名、错误列号与实际任务完全一致。
- Magpie 日志中的 `499` 表示客户端取消。该记录与“客户端解析失败后立即关闭响应”一致，但不能单独证明网关先出错；根因判断以客户端复现和代码路径为准。
- Magpie `0.1.6066` 的升级与首次翻译失败发生在同一天，属于相关性证据，不作为唯一依据。

### 1.4 脱敏

- 配置中的 `paddleToken=<redacted>`、`modelApiKey=<redacted>`。
- `jobs.db` 的 `request_json.ocr.paddle_token` 字段存在明文值，本文只说明字段存在，不引用值。
- 翻译请求的 `Authorization` 头、`api_key` 字段不写入本文。
- 任务源文件标题、正文不写入本文；只保留任务 ID、页数、片段 ID 和错误文本。

---

## 2. 现象与失败任务统计

### 2.1 总体统计

`jobs.db` 当前共有 **26 条任务记录（含 OCR 子任务）**：23 条 `finished`，3 条 `failed`。3 条失败集中在 2026-12-09 19:02 至 2026-12-10 14:45（本地时间，UTC+8）。

| 任务 | 创建/结束（本地） | 耗时 | 失败阶段 | `failure_code` | 关键结果 |
|---|---|---|---|---|---|
| `20261210064112-031adb` | 2026-12-10 14:41:12 / 14:45:35 | 约 4 分 23 秒 | translation | `python_unhandled_exception` | 319 次 HTTP 尝试，107 成功，212 失败，0 重试；6 个未解决片段，阻断导出 |
| `20261210061115-abc231` | 2026-12-10 14:11:15 / 14:12:45 | 约 1 分 30 秒 | translation | `python_unhandled_exception` | 324 次尝试，20 成功，304 失败，0 重试；45 个未解决片段，阻断导出 |
| `20261209110259-61158c` | 2026-12-09 19:02:59 / 19:03:00 | 约 1 秒 | normalization | `document_schema_validation_failed` | 复用旧 OCR 产物；`geometry.bbox` 越界，翻译阶段入口校验直接失败 |

配置中的关键值与失败条件一致：`deepseekStream=true`（流式开启）、`allowPrivateProviderUrls=false`、`baseUrl=http://127.0.0.1:3425/v1`。当前配置的 `translationOptions.workers=0`，但两个失败任务的 spec 分别为 100 和 1000，说明任务请求层的 worker 值没有完全跟随当前配置；该不一致与 C1 一并修复。凭证字段存在，但本文不展示其值。

**`desktop-main.log` 没有记录这 3 次失败。** 日志共 738 行，`ERROR` 计数为 0，`WARN` 计数为 171；其中可见的 Rust 告警为 4 条 `database is locked`（2 个任务各 2 条），其余主要是 pdf.js 渲染告警。最后写入时间为 14:43:37，晚于 `031adb` 启动、早于其 14:45:35 失败。日志中只有：

```text
[2026-12-10T06:43:37.942Z] [rust_api] ... started job 20261210064112-031adb pid=Some(53440)
```

任务失败原因只存在于 `jobs.db` 和任务产物中。这是可观测性缺口，不是失败原因；后文将其列为 P1 改进项。

日志中另有 4 条非致命告警（2 个任务各重复 1 次，下面各取 1 条）：

```text
WARN rust_api::job_events: failed to append job event for 20261209100146-2c972e: database is locked
WARN rust_api::job_events: failed to append job event for 20261111171917-9c98f3-ocr: database is locked
```

这两组告警对应的任务最终都完成了；告警会造成事件缺失，但不是本次 3 个任务失败的原因。

### 2.2 `20261210064112-031adb`：翻译流式帧截断，6 个片段阻断导出

**时间线（本地时间）**：

1. 14:41:12 任务创建，提交 Paddle OCR，页范围 `1-31`，`no_cache=true`。
2. 14:41:23 Paddle 开始解析；14:43:27 第 31/31 页完成。
3. 14:43:35 进入标准化；14:43:37 标准化完成，进入翻译。
4. 14:45:35 翻译导出闸门报错，任务进入 `failed`。

**任务级错误原文（已脱敏）**：

```text
RuntimeError: translation export gate blocked: unresolved_translation_count=6
preview=p25:p025-b002:batched_plain_fallback_tail_retry_item_exception,
p25:p025-b004:batched_plain_fallback_tail_retry_item_exception,
p25:p025-b006:batched_plain_fallback_tail_retry_item_exception,
p25:p025-b007:batched_plain_fallback_tail_retry_item_exception,
p25:p025-b008:batched_plain_fallback_tail_retry_item_exception,
p25:p025-b010:batched_plain_fallback_tail_retry_item_exception
```

**stdout 中的直接错误**：

```text
book: single_fast batch failed, preserving remaining completed results:
JSONDecodeError: Unterminated string starting at: line 1 column 175 (char 174)

book: batched_fast batch 7/7 tail batched_plain_fallback p025-b008 req#2:
http failed attempt 1/1 after 5.66s:
JSONDecodeError: Unterminated string starting at: line 1 column 175 (char 174)
```

**诊断计数**：

| 指标 | 数值 |
|---|---|
| `total_http_attempts` | 319 |
| `succeeded_attempts` | 107（33.5%） |
| `failed_attempts` | 212 |
| `retried_attempts` | 0 |
| `timeout_attempts` | 0 |
| `http_error_attempts` | 0 |
| `request_exception_attempts` | 212 |
| `unresolved_translation_count` | 6 |
| `dead_letter_count` | 65 |
| `status_summary` | translated 107 / kept_origin 104 / failed 6 |
| `configured_workers` | 100 |
| `p50 / p95` | 4091 ms / 12664 ms |

失败集中在第 25 页的 6 个正文片段。其余片段多数已翻译或按策略保留原文；导出闸门仍以 6 个未解决片段拒绝了整个任务。

### 2.3 `20261210061115-abc231`：同一流式帧截断，45 个片段阻断导出

**时间线（本地时间）**：

1. 14:11:15 任务创建，复用 OCR 产物 `20261210060830-ed9447`，没有重新 OCR。
2. 14:11:15 直接进入翻译。
3. 14:12:45 导出闸门报错，任务进入 `failed`。

**任务级错误原文（已脱敏）**：

```text
RuntimeError: translation export gate blocked: unresolved_translation_count=45
preview=p22:p022-b000:batch_unhandled_exception,
p22:p022-b001:batched_plain_fallback_tail_retry_item_exception,
p22:p022-b007:batched_plain_fallback_tail_retry_item_exception,
p22:p022-b009:batched_plain_fallback_tail_retry_item_exception,
p22:p022-b011:batch_unhandled_exception,
p23:p023-b000:batch_unhandled_exception,
p23:p023-b002:batch_unhandled_exception,
p23:p023-b006:batched_plain_fallback_tail_retry_item_exception
```

**诊断计数**：

| 指标 | 数值 |
|---|---|
| `total_http_attempts` | 324 |
| `succeeded_attempts` | 20（6.2%） |
| `failed_attempts` | 304 |
| `retried_attempts` | 0 |
| `timeout_attempts` | 0 |
| `http_error_attempts` | 0 |
| `request_exception_attempts` | 304 |
| `unresolved_translation_count` | 45 |
| `dead_letter_count` | 95 |
| `status_summary` | translated 141 / kept_origin 75 / failed 45 |
| `configured_workers` | 1000 |
| `p50 / p95` | 2127 ms / 6049 ms |

`batch_unhandled_exception` 与 `batched_plain_fallback_tail_retry_item_exception` 不是两个独立根因。对应片段的 `translation_debug_index.json` 中，`raw_excerpt` 均为同一个 `JSONDecodeError`：

```json
{
  "item_id": "p022-b000",
  "route_path": ["block_level", "batch_runner", "failed"],
  "degradation_reason": "batch_unhandled_exception",
  "raw_excerpt": "Unterminated string starting at: line 1 column 175 (char 174)"
}
```

`batch_unhandled_exception` 只是批量执行器捕获异常后的分类；堆栈上游仍是 SSE 帧解析失败。

### 2.4 `20261209110259-61158c`：旧 OCR 产物几何坐标未迁移，翻译入口 1 秒失败

**时间线（本地时间）**：

1. 19:02:59 任务创建，复用 OCR 产物 `20261111171926-5805ba`，页范围 `1-63`。
2. 19:02:59 进入翻译。
3. 19:03:00 `load_ocr_json` 校验失败，任务进入 `failed`。

**错误原文**：

```text
services.document_schema.validator.DocumentSchemaValidationError:
$.pages[0].blocks[0].geometry.bbox: must stay within page bounds [0, 0, 612.0, 792.0]
```

**旧产物中的实际数据**：

| 字段 | 值 | 说明 |
|---|---|---|
| 页面尺寸 | `612.0 × 792.0` | PDF 点坐标（Letter） |
| Paddle 原始页面尺寸 | `1224 × 1584` | 2 倍像素坐标 |
| `block.bbox` | `[70.0, 72.0, 322.5, 88.5]` | 已按 0.5 缩放到 PDF 点坐标 |
| `geometry.bbox` | `[140.0, 144.0, 645.0, 177.0]` | 仍是原始像素坐标，未缩放 |
| `source.raw_bbox` | `[70.0, 72.0, 322.5, 88.5]` | 已缩放 |
| `lines[0].bbox` | `[70.0, 72.0, 322.5, 88.5]` | 已缩放 |

`geometry.bbox` 的 `x1=645` 超过页宽 612，因此触发页边界校验。即使放宽边界，`geometry.bbox` 与 `block.bbox` 不一致还会触发另一条“must match block.bbox”校验。

### 2.5 成功对照 `20261209110305-911cb5`：同网关、同 worker 数，翻译成功

该任务在 `61158c` 失败 6 秒后创建，使用新的上传（`upload_id=20261111171925-6d5433`，没有 `artifact_job_id`），重新执行 OCR/标准化/翻译。

| 指标 | 数值 |
|---|---|
| `total_http_attempts` | 151 |
| `succeeded_attempts` | 148 |
| `failed_attempts` | 3（均为 timeout，不是 JSON 解码失败） |
| `request_exception_attempts` | 0 |
| `status_summary` | translated 549 / kept_origin 12 / failed 0 |
| `unresolved_translation_count` | 0 |
| `configured_workers` | 100 |

该任务证明：同一时间、同一网关、同一凭证下，翻译流程可以成功。失败与凭证失效、模型整体不可用无关；已确认的条件是旧产物，以及特定文本/响应帧。

### 2.6 已排除项

| 项目 | 证据 | 结论 |
|---|---|---|
| Paddle Token / 模型 Key | OCR 成功；翻译请求返回 200 流；RetainPDF 任务日志无 401/402/429；`http_error_attempts=0` | 不是凭证问题 |
| 网络 / 代理 | 用户环境无 `HTTP_PROXY`/`HTTPS_PROXY`；WinINET `ProxyEnable=0`；`127.0.0.1:3425` 可直连 | 不是代理或 DNS 问题 |
| 端口冲突 | 日志显示 41000/42000/41100 均 `state=free`，Rust API 与 AI 服务正常监听 | 不是端口占用 |
| Typst / rpr_fit | `rpr_fit 0.1.0-aba7be899676 ready`；失败发生在翻译/标准化阶段，未进入渲染 | 不是 Typst 依赖问题 |
| Python 依赖 | OCR、标准化、翻译子进程均能启动；无 import/venv 错误 | 不是 Python 环境缺失 |
| 打包/路径 | `resources/backend/scripts`、`backend/python/python.exe`、`backend/bin/rust_api.exe` 均存在；任务命令成功执行；无 `ModuleNotFoundError`/路径不存在 | 不是打包缺失或路径问题 |
| 任务级并发 | `max running jobs=4`；失败发生在单任务内部的翻译请求层 | 任务级并发不是瓶颈 |
| 磁盘/数据库 | 有两组 `database is locked` 告警，但对应任务完成；失败任务均能正常写入产物 | 不是本次失败主因 |

---

## 3. 根因分析

### 3.1 根因 A（P0）：SSE 流按 ISO-8859-1 解码并用 `splitlines()` 切行，中文 UTF-8 字节 `0x85` 截断 JSON 帧

**结论：`_read_streaming_chat_content` 的读取方式不健壮。网关返回 `Content-Type: text/event-stream` 且不带 `charset` 时，requests 把响应按 ISO-8859-1 解码；`iter_lines()` 内部使用 `str.splitlines()`，中文 UTF-8 字节 `0x85` 被解码成 U+0085（NEL），被当作换行符，JSON 帧在字符串中间被切断。**

#### 3.1.1 代码路径

文件：`backend/scripts/services/translation/llm/providers/deepseek/client.py`

```python
# 281-301
def _read_streaming_chat_content(response: requests.Response) -> tuple[str, dict | None]:
    chunks: list[str] = []
    usage: dict | None = None
    for raw_line in response.iter_lines(decode_unicode=True):
        if raw_line is None:
            continue
        line = raw_line.strip()
        if not line or not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        data = json.loads(payload)       # 截断的 payload 在这里抛 JSONDecodeError
        piece = _extract_stream_delta_text(data)
        if piece:
            chunks.append(piece)
        chunk_usage = data.get("usage")
        if isinstance(chunk_usage, dict):
            usage = chunk_usage
    return "".join(chunks), usage
```

调用点在 `client.py:419-426`：流式开关为真时读取 SSE；非流式时走 `response.json()`。

#### 3.1.2 触发条件

真实请求的响应头：

```text
Content-Type: text/event-stream
```

没有 `charset`。按 HTTP 对 `text/*` 的默认规则，requests 将 `response.encoding` 设为 `ISO-8859-1`。本次 60 个流式请求全部得到：

```text
Content-Type: text/event-stream
r.encoding = ISO-8859-1
```

#### 3.1.3 截断机制

`requests.iter_lines(decode_unicode=True)` 先用 `response.encoding` 解码，再调用 `str.splitlines()`。Python 的 `str.splitlines()` 把以下字符都当作行边界：`\n`、`\r`、`\v`、`\f`、`\x1c`、`\x1d`、`\x1e`、`\x85`、`\u2028`、`\u2029`。

中文“配”的 UTF-8 编码是 `E9 85 8D`。按 ISO-8859-1 解码后变成 `é`、`\x85`、`\x8d`；其中 `\x85` 被 `splitlines()` 当作换行符。最小复现：

```python
s = '{"choices":[{"delta":{"content":"配置"}}]}'
b = s.encode("utf-8")
lat = b.decode("iso-8859-1")
# '{"choices":[{"delta":{"content":"é\x85\x8dç½®"}}]}'
print([repr(x) for x in lat.splitlines()])
# ['{"choices":[{"delta":{"content":"é', '\x8dç½®"}}]}']
json.loads(lat.splitlines()[0])
# JSONDecodeError: Unterminated string starting at: line 1 column 33 (char 32)
```

这与任务日志中的 `line 1 column 33 (char 32)` 完全一致。

#### 3.1.4 为什么错误列号总是 175

实际 SSE 帧的 JSON 前缀固定：

```text
{"id":"...","model":"group/deepseekegg","object":"chat.completion.chunk",
 "created":...,"choices":[{"index":0,"delta":{"reasoning_content":"...
```

`reasoning_content` 的**值的起始引号**位于第 174 个字符（0-based），因此 `json.JSONDecodeError` 报 `line 1 column 175 (char 174)`；在紧凑的内容增量帧中，`content` 值的起始引号位于第 32 个字符，报 `line 1 column 33 (char 32)`。错误列号指向“未闭合字符串的起点”，不是截断位置。本次日志中最常见的是 175 与 33 两种列号，分别对应 `reasoning_content` 与 `content` 增量帧；其他列号取决于帧前缀和截断位置。

#### 3.1.5 为什么不重试

`client.py:444` 捕获 `JSONDecodeError` 后，会走 `_is_retryable_http_error()`：

```python
# client.py:239-244
def is_transport_error(exc: Exception) -> bool:
    return transport.is_transport_error(exc)

def _is_retryable_http_error(exc: Exception) -> bool:
    return is_transport_error(exc)
```

`transport.py:215-217` 明确把 `JSONDecodeError` 排除：

```python
def is_transport_error(exc: Exception) -> bool:
    if isinstance(exc, (ValueError, KeyError, json.JSONDecodeError)):
        return False
```

结果是：请求只尝试 1 次就失败，批量执行器再将请求转成 `batch_unhandled_exception`，尾重试和最终恢复又复用同一个读取器，仍然失败。

stdout 统计也直接证明没有发生重试：

| 日志中的尝试 | 次数 |
|---|---|
| `http attempt 1/1` | 240 |
| `http attempt 1/2` | 73 |
| `http attempt 2/2` | 0 |

`translation_diagnostics.json` 中 `retried_attempts=0`、`max_http_attempt=1`，与此一致。

#### 3.1.6 为什么最终整个任务失败

`backend/scripts/services/translation/entrypoints/translate_only_pipeline.py:230-238`：

```python
blocking_untranslated = blocking_untranslated_items(result.get("translated_pages_map", {}))
if blocking_untranslated:
    preview = ", ".join(...)
    raise RuntimeError(
        f"translation export gate blocked: unresolved_translation_count={len(blocking_untranslated)} preview={preview}"
    )
```

`031adb` 有 6 个、`abc231` 有 45 个正文片段未解决。导出闸门直接抛错，不生成最终 PDF，用户看到的是“任务失败”，而不是“大部分页面已翻译、少量片段失败”。

#### 3.1.7 为什么时好时坏

触发取决于两个条件：

1. 响应头是否带 `charset`；
2. 文本中是否出现 UTF-8 字节 `0x85`（如“配”等常用汉字）。

本次对同一网关做 24 个并发请求，按三种方式解析：

| 解析方式 | 出现坏帧的响应数 |
|---|---|
| 当前写法：`iter_lines(decode_unicode=True)`，`r.encoding=ISO-8859-1` | 23 / 24 |
| 强制 `r.encoding="utf-8"` 后再 `iter_lines(decode_unicode=True)` | 0 / 24 |
| 原始字节按 `b"\n"` 切行，再按 UTF-8 解码 | 0 / 24 |

另外 3 个非流式请求全部成功：

```text
nonstream status=200 chars=280/287/280
```

成功对照任务 `911cb5` 的 151 次请求中 `request_exception_attempts=0`；失败任务则是 212/304 次请求异常。这解释了“同一网关、相近时间，有时成功、有时大面积失败”。

#### 3.1.8 与安装版、仓库版本的关系

| 文件 | 安装版 v5.0.2 | 仓库 HEAD | 结论 |
|---|---|---|---|
| `client.py` | `iter_lines(decode_unicode=True)` | 相同 | 未修复 |
| `transport.py` | `JSONDecodeError` 不可重试 | 相同 | 未修复 |
| `translate_only_pipeline.py` | 导出闸门 | 相同 | 未修复 |

- 该读取方式至少可追溯到提交 `53d4952c7`，`v4.3.10` 与 `v5.0.2` 都存在，不是 v5.0.2 新引入。
- `v5.0.2..HEAD` 对这些文件没有差异；安装版文件与 HEAD 归一化换行后逐字节一致。
- 仓库中没有针对 `iter_lines`/SSE 编码的测试；`backend/scripts/devtools/tests` 下无匹配项。

#### 3.1.9 网关责任边界

Magpie `0.1.6066`（`127.0.0.1:3425`）返回的 `text/event-stream` 不带 `charset`，是本次高概率触发的条件。Magpie 日志中可见多条 499 记录：

```text
gateway: python-requests's call to group/deepseekegg on workbuddy failed:
499 after 2.238s: the agent canceled the request (and 125 times more like it since the last line)
```

`499` 是客户端取消，与“客户端解析失败后立即关闭响应”一致，不能反推网关先出错。**客户端必须兼容没有 `charset` 的 SSE 响应；修复不需要等待网关升级。** 可另行向网关维护方反馈 `charset=utf-8`，但不作为本计划的依赖。

---

### 3.2 根因 B（P0）：旧 OCR 产物的 `geometry.bbox` 未缩放到 PDF 点坐标，v5.0.x 校验器直接拒绝

**结论：`20261111171926-5805ba` 的 `document.v1.json` 生成于几何缩放/页边界校验提交 `e2d2813b5`（2026-12-08）之前。该产物的 `block.bbox`、`lines`、`source.raw_bbox` 已缩放，但 `geometry.bbox` 仍是 1224×1584 像素坐标。v5.0.x 的翻译入口重新校验时，页边界检查失败；代码没有旧产物迁移逻辑，所以“重新翻译”必然复现。**

#### 3.2.1 旧产物的数据不一致

`20261209110259-61158c` 的源产物：

```text
...\data\jobs\20261111171926-5805ba\ocr\normalized\document.v1.json
```

第 1 页第 1 个片段：

| 字段 | 值 |
|---|---|
| `page.width × page.height` | `612.0 × 792.0` |
| 原始 Paddle 页面 | `1224 × 1584` |
| `block.bbox` | `[70.0, 72.0, 322.5, 88.5]` |
| `geometry.bbox` | `[140.0, 144.0, 645.0, 177.0]` |
| `source.raw_bbox` | `[70.0, 72.0, 322.5, 88.5]` |
| `lines[0].bbox` | `[70.0, 72.0, 322.5, 88.5]` |

原始 Paddle 结果为：

```json
{
  "block_bbox": [140, 144, 645, 177],
  "block_content": "NASA Document Number 20205000636",
  "block_label": "header"
}
```

按 `612/1224 = 0.5` 缩放后应为 `[70, 72, 322.5, 88.5]`。`block.bbox` 已经是这个值，`geometry.bbox` 却保留了原始值。

#### 3.2.2 代码历史

提交 `e2d2813b5`（2026-12-08，`feat(pipeline): Phase 3A OCR geometry/U+FFFD recovery, self-correction/script guards, and render perf`）同时做了两件事：

1. 在 `backend/scripts/services/ocr_provider/paddle_normalize.py:115-123` 增加 `geometry["bbox"] = scale_bbox(...)`；
2. 在 `backend/scripts/services/document_schema/validator.py:284-292` 增加页边界校验。

产物创建于 2026-11-11，早于该提交，因此只执行了旧的缩放逻辑：`block.bbox` 被缩放，`geometry.bbox` 未缩放。

#### 3.2.3 校验路径

`backend/scripts/services/translation/core/ocr/json_extractor.py:43` 在翻译入口调用：

```python
validate_document_payload(data)
```

`validator.py:284-292`：

```python
x0, y0, x1, y1 = (float(value) for value in geometry_bbox)
if x0 < -tolerance or y0 < -tolerance or x1 > page_width + tolerance or y1 > page_height + tolerance:
    _fail(
        f"{path}.geometry.bbox",
        f"must stay within page bounds [0, 0, {page_width}, {page_height}]",
    )
```

`validator.py:320-323` 还会检查：

```python
if any(abs(float(left) - float(right)) > 1e-6 for left, right in zip(block["bbox"], geometry_bbox)):
    _fail(f"{path}.geometry.bbox", "must match block.bbox in the canonical PDF-point coordinate space")
```

因此即使只放宽页边界，`geometry.bbox` 与 `block.bbox` 不一致仍会失败。正确修复应迁移旧产物；放宽校验会保留不一致的 `geometry.bbox`。

#### 3.2.4 为什么旧报告显示 `valid: true`

`20261111171926-5805ba\ocr\normalized\document.v1.report.json` 中：

```json
"validation": {"valid": true, "schema": "normalized_document_v1", "schema_version": "1.1", "page_count": 63, "block_count": 811}
```

该报告由当时的校验器生成；旧校验器没有页边界检查。用 v5.0.x 的校验器重新读取同一文件，才会失败。报告是历史快照，不能作为当前可用的证据。

#### 3.2.5 复现与影响

- `61158c` 在 1 秒内失败，没有发起任何翻译请求；失败点是 `load_ocr_json`。
- 同一时段的新上传任务 `911cb5` 重新 OCR/标准化后成功，说明“重新 OCR”可以绕过旧产物。
- 只点“重新翻译”会继续读取旧 `document.v1.json`，因此必然再次失败；这是用户感知“重试也没用”的原因。

#### 3.2.6 与安装版、仓库版本的关系

| 文件 | 安装版 v5.0.2 | 仓库 HEAD | 结论 |
|---|---|---|---|
| `validator.py` | 有页边界/一致性校验 | 相同 | 未修复兼容性 |
| `paddle_normalize.py` | 有 `geometry.bbox` 缩放 | 相同 | 只对重新标准化生效 |
| `json_extractor.py` | 翻译入口直接校验 | 相同 | 没有迁移/修复分支 |

在本次检查的翻译入口与 `document_schema` 路径中，`v5.0.2` 与 HEAD 都没有旧产物迁移代码；`normalize_pipeline.py` 只在标准化阶段运行，重新翻译不会触发。问题在于：新校验器读取旧产物时没有兼容路径。当前 `paddle_normalize.py` 已包含 `geometry.bbox` 缩放，重新标准化可以生成一致几何；本次未对 `5805ba` 重新执行标准化，因此兼容路径仍需迁移代码补齐。

---

### 3.3 放大因素与独立问题

| 编号 | 问题 | 证据 | 影响 | 与主因关系 |
|---|---|---|---|---|
| C1 | “自动并发”被解析为 1000 | `backend/rust_api/src/models/input/resolved.rs:8-9,44-55`：`DEFAULT_DEEPSEEK_TRANSLATION_WORKERS=1000`；前端 `model-constants.ts:66-72` 的选项上限为 8；`abc231` 的 spec `workers=1000`，`031adb` 为 100 | 单任务按 100/1000 的配置向本地网关发起高并发请求，放大失败面并制造 499 风暴 | 放大器，不是帧截断的原因 |
| C2 | `JSONDecodeError` 不可重试 | `transport.py:215-217`；`request_counts.retried_attempts=0`；`http attempt 2/2` 为 0 | 一次坏帧就丢弃片段，尾重试/恢复也复用同一读取器 | 根因 A 的共因，降低成功率 |
| C3 | 导出闸门按“全有或全无”处理 | `translate_only_pipeline.py:230-238`；6/163 与 45/245 均阻断整任务 | 6/163 或 45/245 的待处理片段未解决，仍不生成 PDF | 产品策略，放大用户感知的“失败” |
| C4 | 错误分类退化为通用异常 | `failure_json.failure_code=python_unhandled_exception`；`summary=任务失败，但暂未识别出明确根因`；`job_failure.rs` 没有“导出闸门/未解决片段”规则 | 用户和日志无法直接看到 6 个与 45 个片段，以及流式解析根因 | 可观测性缺陷 |
| C5 | 本地网关与私网开关不一致 | `desktop-config.json`：`baseUrl=http://127.0.0.1:3425/v1`、`allowPrivateProviderUrls=false`；`provider_probe.rs:94-139` 拒绝 loopback | 只影响 Rust 侧“检测连接”/余额探测，不影响 Python 翻译任务；会造成“检测失败”的误判 | 独立配置问题，不是本次任务失败主因 |
| C6 | SQLite 事件写入偶发锁 | `desktop-main.log` 两处 `database is locked` | 事件缺失，排障时间线不完整 | 独立可靠性问题，不是失败主因 |
| C7 | `jobs.db` 明文保存 OCR Token | `request_json.ocr.paddle_token` 字段存在明文值（本次不引用） | 诊断包/数据库泄露会扩大凭证暴露面 | 安全问题，不是失败原因 |
| C8 | UI 把流式标为“推荐开启” | `RuntimeOptionsPanel.tsx:51-54`：`description="长段落翻译更稳定，推荐开启。"` | 默认开启且文案推荐开启，会持续触发根因 A | 文案与默认值问题，修复前应改为提示风险 |

---

## 4. 解决方案

### 4.1 立即可用的临时规避与配置修复

**目标：在不改源码的前提下，先让当前机器上的翻译任务可以完成。** 推荐顺序：先关流式，再降并发；旧文档单独重新 OCR。

#### 4.1.1 关闭流式请求（优先级最高）

1. 打开“设置”。
2. 进入“运行与存储”。
3. 关闭“DeepSeek / LLM 流式请求”。
4. 点击“保存并重启本地后端服务”。
5. 在失败任务详情点击“重新翻译”。

若该任务的 OCR 产物已被清理，改用“彻底重跑”。

**说明**：关闭后走 `client.py:423-426` 的非流式 `response.json()` 路径，不经过 `iter_lines`。本次小样本实测非流式 3/3 成功；流式 24 个请求中 23 个出现坏帧。

**注意**：关闭流式后，长页面可能更慢或更容易触达 120 秒超时；先观察 `translation_diagnostics.json` 的 `timeout_attempts` 与 p95。若超时升高，保持并发 4，不要调高。

#### 4.1.2 把并发请求数设为 4

1. 打开“设置”。
2. 进入“API 设置”。
3. 找到“任务选项”中的“并发请求数”。
4. 选择“推荐并发（4）”。
5. 保存设置。

**说明**：“自动并发（默认）”对应 `workers=0`，后端在 DeepSeek 类模型上会解析为 1000；这与前端选项上限 8 不一致。`abc231` 的 spec 就是 `workers=1000`，`031adb` 为 100。设为 4 可降低网关压力和 499 数量，但不能修复帧截断本身。

#### 4.1.3 对旧文档执行“重新 OCR”或“彻底重跑”

1. 打开 `20261209110259-61158c` 对应文档的任务详情。
2. 点击“重新 OCR”。
3. 等待 OCR 与标准化完成。
4. 再点击“重新翻译”。

若“重新 OCR”入口不可用，点击“彻底重跑”。

**说明**：这会生成新的 `document.v1.json`，其中的 `geometry.bbox` 会按 PDF 点坐标缩放。只点“重新翻译”会复用旧产物，必然再次触发 `DocumentSchemaValidationError`。

**注意**：重新 OCR 会重新调用 Paddle，消耗额度并增加等待时间；本次 OCR 本身是成功的，失败只在标准化产物兼容性。

#### 4.1.4 本地/私网端点开关（仅解决“检测连接”误报）

1. 打开“设置”。
2. 进入“运行与存储”。
3. 打开“允许连接本地或局域网私网端点”。
4. 点击“保存并重启本地后端服务”。

**说明**：该开关只影响 Rust 侧 `provider_probe` 对 `127.0.0.1` 的探测，不影响 Python 翻译流水线的实际请求。默认保持关闭；若“检测连接”报 loopback/private blocked，用户可手动开启；若只用翻译任务，不开启也不影响任务执行。代码层只修改提示文案与错误说明，不改变默认值。

**警告**：仅在确认 `baseUrl` 是本机或可信局域网地址时开启；开启后探测接口可以访问私网地址，扩大 SSRF 面。

#### 4.1.5 规避后的验证

1. 打开失败任务的 `artifacts\translation_diagnostics.json`。
2. 检查 `unresolved_translation_count` 是否为 0。
3. 检查 `request_exception_attempts` 是否下降。
4. 检查是否生成最终 PDF，并抽查此前失败页（第 25 页、第 22-24 页）。
5. 检查 `desktop-main.log` 是否仍有新的 499/异常。

**说明**：`translated/page-027..031-deepseek.json` 为 `[]` 是正常的：这些页面的 `policy.translate=false`（参考文献/页眉），没有可翻译片段；不要将该文件当作“空翻译失败”。

#### 4.1.6 不要做的事

- 不要手工修改 `jobs.db` 或 `document.v1.json`。手工改几何字段可能破坏渲染坐标，且没有审计记录。
- 不要关闭 `validator` 或放宽 `document.v1` 契约来“绕过”根因 B；这会掩盖真实几何错误。
- 不要因为失败而更换 Paddle Token 或模型 Key。本次 OCR 成功、翻译请求返回 200，日志没有 401/402/429。
- 不要在修复前继续使用“自动并发”。
- 不要把本机 `127.0.0.1:3425` 网关暴露到公网，或把带私网地址的配置分享给其他人员。

---

### 4.2 代码修复与发版计划

**目标：在不依赖网关升级的前提下，修复 SSE 读取与旧产物兼容性；同时降低并发放大和错误分类问题。**

#### 4.2.1 修复项总览

| 编号 | 优先级 | 目标版本 | 主要改动文件 | 验收要点 |
|---|---|---|---|---|
| P0-1 | P0 | v5.0.4 | `client.py`、`transport.py`、翻译测试 | 真实网关 60 个流式请求 0 个 `JSONDecodeError`；`031adb` 重跑 0 未解决 |
| P0-2 | P0 | v5.0.4 | `json_extractor.py`、新增 `legacy_geometry.py`、文档测试 | 旧产物 `5805ba` 通过校验；`61158c` 不重新 OCR 也能翻译成功 |
| P1-1 | P1 | v5.0.4 | `resolved.rs`、前端并发选项/提示 | 本地/私网 `workers=0` 自动解析为 4；不再出现 1000 |
| P1-2 | P1 | v5.0.4 | `translate_only_pipeline.py`、`job_failure.rs`、Rust 日志 | UI 显示“翻译未完成：N 个片段”，主日志有 ERROR，不再显示“未识别根因” |
| P2-1 | P2 | v5.0.4（只重试失败片段 + 配置位）/ v5.1.0（完整部分导出 UI） | 导出闸门、任务详情 UI | 默认严格闸门 + 只重试失败片段；`allow_partial_export` 默认 `false` |
| P2-2 | P1（安全） | v5.0.4 或独立 | `jobs.db` 写入、配置存储、诊断包导出 | 不再明文保存 `paddle_token`；导出自动脱敏 |

#### 4.2.2 P0-1：重写 SSE 帧读取与重试策略

**改动文件**

- `backend/scripts/services/translation/llm/providers/deepseek/client.py`
- `backend/scripts/services/translation/llm/providers/deepseek/transport.py`
- 新增 `backend/scripts/devtools/tests/translation/test_deepseek_stream_reader.py`

**方案设计**

1. 新增按原始字节读取的 SSE 迭代器，不再使用 `iter_lines(decode_unicode=True)`：

```python
def _iter_sse_data(response: requests.Response) -> Iterator[bytes]:
    buffer = b""
    for chunk in response.iter_content(chunk_size=8192):
        if not chunk:
            continue
        buffer += chunk
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            line = line.rstrip(b"\r")
            if line.startswith(b"data:"):
                payload = line[5:].strip()
                if payload:
                    yield payload
    tail = buffer.strip()
    if tail.startswith(b"data:"):
        yield tail[5:].strip()
```

2. 解析时显式 UTF-8 解码：

```python
for payload in _iter_sse_data(response):
    if payload == b"[DONE]":
        break
    data = json.loads(payload.decode("utf-8"))
```

3. 增加缓冲上限（例如 8 MiB），超过上限抛专用异常，避免恶意/异常长行导致内存膨胀。
4. 保留对 `:` 开头 keepalive、空行、`\r\n`、`[DONE]` 的兼容。
5. 新增异常类型：

```python
class StreamFrameDecodeError(RuntimeError):
    def __init__(self, message: str, *, content_type: str, line_length: int,
                 prefix: str, suffix: str):
        ...
```

异常消息只放长度、前后缀（截断到 80 字符）和 `Content-Type`，不放完整响应，不放凭证。

6. 重试策略：

- 可重试：`StreamFrameDecodeError`、`requests.ChunkedEncodingError`、`requests.ConnectionError`、`requests.Timeout`。
- 不可重试：401/403/402、明确的配额耗尽、内容级 JSON 解析失败（模型最终输出格式错误）。
- 流式帧错误时丢弃当前 `requests.Session`，避免复用被截断的连接。
- `max_attempts` 默认 2，流式帧错误允许 3 次，指数退避并带抖动；仍受 `accumulated_rate_limit_wait` 上限约束。

7. `transport.is_transport_error` 增加 `StreamFrameDecodeError` 分支；`should_drop_session_after_error` 对帧错误返回真。
8. 诊断字段：`stream_decode_errors`、`last_stream_error`（`content_type`、`line_length`、`attempt`），写入 `translation_diagnostics.json`，便于后续排障。

**测试**

1. `test_stream_reader_chinese_nel_byte`：SSE 体包含“配”（`E9 85 8D`），`Content-Type: text/event-stream` 无 charset；断言完整解析，不抛异常。
2. `test_stream_reader_chunk_boundary`：把多字节字符和 `data:` 行拆分到不同 chunk；断言缓冲正确。
3. `test_stream_reader_crlf_keepalive_done`：覆盖 `\r\n`、`: keepalive`、空行、`[DONE]`。
4. `test_stream_reader_u2028_in_string`：JSON 字符串内含 U+2028，断言不被 `splitlines()` 截断。
5. `test_stream_reader_retry_then_success`：第一次返回截断帧，第二次返回完整帧；断言 2 次尝试后成功。
6. `test_stream_reader_no_retry_on_401`：401 快速失败，不消耗重试。
7. `test_stream_reader_usage_chunk`：最后一个 usage chunk 正常记录。

**验收标准**

- 使用本机网关，60 个并发流式请求（并发度 30）0 个 `JSONDecodeError`；同一提示词下流式内容与非流式内容一致。
- `031adb` 从翻译阶段重跑：`unresolved_translation_count=0`，生成 PDF，第 25 页中文正常。
- `abc231` 从翻译阶段重跑：`unresolved_translation_count=0`。
- p95 延迟相对修复前成功流式请求不增加超过 10%；流式内容与非流式内容一致。
- 错误消息不包含 API Key、Token 或完整响应正文。

**回滚开关**

新增环境变量 `RETAIN_TRANSLATION_SSE_READER=raw|legacy`，默认 `raw`；出问题时可在 v5.0.4 内切回旧读取器，便于灰度。

#### 4.2.3 P0-2：旧 OCR 产物几何迁移

**改动文件**

- `backend/scripts/services/translation/core/ocr/json_extractor.py`
- 新增 `backend/scripts/services/document_schema/legacy_geometry.py`
- `backend/scripts/devtools/tests/document_schema/test_legacy_geometry_migration.py`

**方案设计**

1. 新增 `repair_legacy_geometry(data: dict) -> tuple[dict, dict]`：

- 遍历每个页面，读取 `page.width`/`page.height`。
- 若 `block.bbox` 在页内，而 `geometry.bbox` 越界或与 `block.bbox` 不一致：
  - 将 `geometry.bbox` 设为 `block.bbox`；
  - 对越界的 `lines`/`spans`/`segments`，按 `block.bbox` 与旧 `geometry.bbox` 的比例缩放，再 clamp 到页内；
  - 在 `block.metadata.schema_migrations` 追加 `"legacy_geometry_bbox_v1"`；
  - 记录修复前后的值到迁移报告。
- 若 `block.bbox` 本身越界，不猜测，直接保留并让校验失败，错误信息同时打印两个 bbox。
- 迁移必须幂等：重复调用不改变已修复数据。

2. 新增 `load_ocr_json_with_migration_report()`，保留现有 `load_ocr_json()` 作为无报告包装，避免改动所有调用方；翻译入口改用带报告的版本。处理顺序为“先校验、失败后仅对几何错误迁移、再校验”：

```python
try:
    validate_document_payload(data)
except DocumentSchemaValidationError as exc:
    if not is_geometry_bounds_error(exc):
        raise
    data, report = repair_legacy_geometry(data)
    validate_document_payload(data)
    print(f"legacy geometry migrated: {report}", flush=True)
```

3. 迁移报告由 `translate_only_pipeline` 在拿到 `job_dirs` 后写入 `artifacts/document_geometry_migration.json`；`load_ocr_json` 只返回迁移报告，不在纯读取函数里猜 artifacts 路径。报告包含任务 ID、页数、修复片段数、修复前后 bbox 样例，不写入正文。
4. 增加 `metadata.normalizer_version`（新产物写入）；后续可用版本号决定是否直接重新标准化，而不是每次靠异常触发。
5. 不修改 `validator` 的边界规则；校验器继续保持严格，迁移在入口显式完成。

**测试**

1. 旧产物 fixture：`block.bbox=[70,72,322.5,88.5]`、`geometry.bbox=[140,144,645,177]`、页面 612×792；断言迁移后 `geometry.bbox` 与 `block.bbox` 一致，校验通过。
2. 嵌套 `lines`/`spans` 越界：断言按比例缩放并 clamp。
3. `block.bbox` 也越界：断言不被静默修复，仍抛错，错误含两个 bbox。
4. 幂等：连续迁移两次，结果相同。
5. 回归：正常的新产物不被改写，`metadata.schema_migrations` 不出现。

**验收标准**

- `20261209110259-61158c` 不重新 OCR，直接从翻译阶段重跑成功；63 页全部通过校验。
- 第 1 页页眉位置与原文一致，无偏移；抽查第 2、10、63 页。
- `document_geometry_migration.json` 记录修复片段数；无正文/凭证。
- 新任务 `911cb5` 的产物不出现迁移记录，行为不变。

#### 4.2.4 P1-1：修正自动并发，避免本地网关被 1000 worker 冲击

**改动文件**

- `backend/rust_api/src/models/input/resolved.rs`
- `frontend/src/js/config/model-constants.ts`（选项/提示）
- `frontend/src/pages/home/features/credentials/TaskOptionsPanel.tsx`（提示）
- Rust 单元测试与前端测试

**方案设计**

1. 在 `resolved_workers()` 中识别 `base_url`：

- `127.0.0.1`、`localhost`、私网段（10/8、172.16/12、192.168/16、IPv6 loopback/ULA）→ `DEFAULT_LOCAL_TRANSLATION_WORKERS = 4`。
- 公网 DeepSeek → 维持现值（本次不改），避免吞吐回退。
- 显式 `workers>0` 仍优先，但本地地址超过 32 时在 UI 给出提示。

2. 前端“自动并发（默认）”的说明改为“本地/私网端点自动使用 4；公网 DeepSeek 使用服务端默认值”。
3. 增加后端测试：`127.0.0.1`→4，`localhost`→4，`10.0.0.5`→4，`api.deepseek.com`→1000，显式 `workers=8`→8。

**验收标准**

- 本地网关下 `workers=0` 的 spec 显示 `workers=4`，不再出现 1000。
- 60 并发探测不再出现 499 风暴；p95 稳定。
- 公网 DeepSeek 现有吞吐不回退（若保留 1000，需有基准测试）。

#### 4.2.5 P1-2：错误分类与主日志可观测性

**改动文件**

- `backend/scripts/services/translation/entrypoints/translate_only_pipeline.py`
- `backend/scripts/foundation/shared/structured_errors.py`
- `backend/rust_api/src/job_failure.rs`
- Rust 任务终态日志路径（`job_runner`/`job_failure`）

**方案设计**

1. Python 侧新增专用异常：

```python
class TranslationUnresolvedItemsError(RuntimeError):
    failure_code = "translation_unresolved_items"
    def __init__(self, items: list[dict]):
        ...
```

抛出时携带 `unresolved_count`、`items`（item_id/page/reason）、`root_cause`（取首个 `raw_excerpt`，脱敏），不再只拼一个字符串。
2. Rust `job_failure.rs` 增加规则：

- 命中 `translation_unresolved_items` → `summary="翻译未完成：N 个片段未解决"`，`retryable=true`，`suggestion="可只重试失败片段，或关闭流式/降低并发后重跑"`。
- `root_cause` 保留首个片段原因（如 `JSONDecodeError: ...`），不再落到 `python_unhandled_exception`。
3. 任务进入 `failed` 时，Rust 以 `ERROR` 级别写一条主日志：

```text
ERROR job terminal failure job_id=... stage=translation code=translation_unresolved_items count=6
```

不写 Token、Key、完整正文。
4. 前端任务详情展示 `unresolved_count` 和前 5 个片段 ID，提供“只重试失败片段”入口（与 P2-1 联动）。

**验收标准**

- `031adb` 重跑失败时（人为制造）UI 显示“翻译未完成：6 个片段未解决”，不再显示“未识别出明确根因”。
- `desktop-main.log` 出现 1 条 ERROR，含 job_id/stage/code/count。
- `jobs.failure_json.failure_code=translation_unresolved_items`，`root_cause` 指向真实流式错误。
- 不泄露凭证。

#### 4.2.6 P2-1：导出闸门与“部分导出”（默认策略已定）

**现状**：`blocking_untranslated_items` 把 `failed`/`kept_origin` 中不允许保留的片段视为阻塞；6/163 或 45/245 就拒绝整任务。严格闸门保证质量，但当前错误分类和重试不足，用户只看到“失败”。

**默认策略（按第 6 节推进）**：

1. **默认保持严格闸门**，优先增加“只重试失败片段”：用 P0-1 的新读取器重跑 `unresolved_items`，成功后继续导出；不改变质量策略。
2. **可选部分导出**：新增 `translation.allow_partial_export`（默认 `false`）。只有用户显式开启时，才允许已翻译页面正常渲染、失败片段保留原文，并在 PDF 加“部分内容未翻译”标记，同时生成 `translation_partial_export.json`。v5.0.4 先落配置位并在配置说明中标注风险；完整 UI 入口可在 v5.1.0 提供。
3. 无论哪种方案，导出闸门错误必须包含片段 ID、页码、原因和“下一步动作”，不能只给一个总数。

**验收标准**

- 6/163 场景下，用户可以在任务详情看到 6 个片段并一键重试；重试成功后生成完整 PDF。
- 若开启部分导出，PDF 有可见标记，诊断 JSON 列出未翻译片段；默认 `false`。
- 不改变现有严格模式的默认行为。

#### 4.2.7 P2-2：凭证与诊断包脱敏

**现状**：`desktop-config.json` 保存 `paddleToken`；`jobs.db.request_json.ocr.paddle_token` 保存明文；`modelApiKey` 也在配置中。本文不引用值。

**方案设计**

1. 新任务只保存 `credential_ref`（如 `env:`/OS keychain 引用），不把 Token 写入 `request_json`；旧记录在迁移时脱敏。
2. Electron 使用 `safeStorage` 加密配置中的 Token；至少避免明文落盘。
3. “导出诊断包”默认移除 `Authorization`、`paddle_token`、`api_key`、`modelApiKey` 字段，只保留长度/是否存在。
4. 增加测试：诊断包 JSON 不含敏感字段值；DB 新记录不含明文 Token。

**验收标准**

- 新建任务的 `jobs.request_json` 不含 `paddle_token` 明文。
- 诊断包可安全分享；仍保留 `base_url`、模型名、错误码等排障必需字段。
- 旧记录有迁移/脱敏脚本，执行前备份。

---

### 4.3 发布顺序、灰度与回滚

**发布顺序**

1. `fix/installed-v502-translation-failures` 分支。
2. 提交 1：P0-1 SSE 读取器 + 测试 + `RETAIN_TRANSLATION_SSE_READER` 开关。
3. 提交 2：P0-2 旧产物迁移 + 测试 + 迁移报告。
4. 提交 3：P1-1 并发、P1-2 错误分类/日志。
5. 提交 4：CHANGELOG、发布说明、诊断包脱敏（可与 P2-2 合并）。
6. 版本号建议 `v5.0.4`（补丁级，向后兼容）；P2-1 的“只重试失败片段”进入 v5.0.4；`allow_partial_export` 先落配置位并保持默认 `false`，完整 UI 入口可在 v5.1.0 提供。

**灰度**

1. 在本机用 60 个流式请求（并发度 30）验证 P0-1。
2. 重跑 `031adb`、`abc231`、`61158c` 三个真实任务。
3. 回归 `911cb5` 成功路径。
4. 观察 24 小时：`desktop-main.log` 的 ERROR、`translation_diagnostics.json` 的 `stream_decode_errors`、499 数量、p95。
5. 无异常后发布 Windows 安装包；只发布 Windows，不新增 macOS/Linux 目标。

**回滚**

- P0-1：设置 `RETAIN_TRANSLATION_SSE_READER=legacy`，重启后端；无需降级安装包。
- P0-2：迁移只改内存/写 sidecar，不覆盖原文件；回滚时停止迁移即可，原 `document.v1.json` 保持可读。
- P1-1：显式 `workers` 仍可覆盖自动值；回滚只改回默认值。
- P1-2：错误分类只影响展示，不影响任务执行；可单独回滚。

---

## 5. 验收标准

| 编号 | 场景 | 通过标准 | 证据 |
|---|---|---|---|
| AC-1 | 合成 SSE：中文 `配`、无 charset、多字节跨 chunk | 解析完整，无 `JSONDecodeError` | 新增单测 |
| AC-2 | 真实网关 60 个流式请求（并发度 30） | 0 个坏帧；流式内容与非流式一致 | 复现脚本输出 |
| AC-3 | `20261210064112-031adb` 重跑 | `unresolved_translation_count=0`；PDF 生成；第 25 页中文正常 | 新任务 diagnostics + PDF |
| AC-4 | `20261210061115-abc231` 重跑 | `unresolved_translation_count=0`；PDF 生成 | 新任务 diagnostics + PDF |
| AC-5 | `20261209110259-61158c` 从翻译阶段重跑 | 不重新 OCR 也通过校验；63 页几何正确；PDF 生成 | 迁移报告 + 页面抽查 |
| AC-6 | `20261209110305-911cb5` 回归 | 仍然成功，`unresolved=0`，无新增迁移记录 | 新任务 diagnostics |
| AC-7 | 失败可观测 | 主日志 1 条 ERROR；DB `failure_code=translation_unresolved_items`；UI 显示片段数与原因 | `desktop-main.log` + `failure_json` |
| AC-8 | 安全 | 诊断包/日志/DB 新记录不含 Token/Key 明文 | 脱敏检查脚本/人工抽查 |
| AC-9 | 性能 | 流式 p95 相对修复前成功路径不增加 10% 以上；无 499 风暴 | 60 个请求探测 |
| AC-10 | 回归测试 | 翻译、文档 schema、桌面主进程测试全部通过 | 测试命令输出 |

**建议执行的测试命令**（实施阶段）：

```powershell
# Python 翻译/文档 schema 测试
python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/translation
python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/document_schema

# 桌面主进程
cd desktop
npm test

# 前端类型与单测
npm --prefix frontend run typecheck
npm --prefix frontend test
```

---

## 6. 风险与默认执行决策

**默认按本节决策推进，除非用户另有指令。** 以下决策已经收敛，不再作为待确认项阻塞 Batch 1–4；如果用户在某批开始前明确覆盖，由该批在 handoff 中记录变更、影响和重新验收范围。

### 6.1 默认执行决策

| 决策项 | 默认决策 | 说明 |
|---|---|---|
| 导出闸门 | 保持严格闸门；优先补充“只重试失败片段”；`allow_partial_export` 作为可选配置，默认 `false` | 严格闸门仍是默认导出策略；部分导出只对显式开启的用户生效，PDF 必须带未翻译标记，任务详情列出未翻译片段。 |
| 本地/私网自动并发 | `workers=0` 在本地/私网端点统一解析为 `4`；公网 DeepSeek 维持现值 | 前端“并发请求数”上限为 8；后端自动值改为 4，低于该上限；显式 `workers>0` 仍优先。 |
| `allowPrivateProviderUrls` | 默认保持 `false` | 不扩大私网 SSRF 面；仅优化“检测连接”提示，说明本机端点需要用户手动开启，不改变默认值。 |
| 旧 OCR 产物迁移 | 读取时按需迁移，幂等，写 sidecar 报告；不做全库一次性覆盖写回 | 保留原 `document.v1.json`；迁移只在 `load_ocr_json` 遇到几何校验失败时触发，sidecar 报告写入任务 `artifacts/`。 |

### 6.2 风险与应对

| 项目 | 说明 | 应对 |
|---|---|---|
| SSE 读取器重写 | 分块边界、`\r\n`、keepalive、`[DONE]`、超长行都可能引入新问题 | 新增 7 类单测；保留 `legacy` 开关；灰度 24 小时。 |
| 旧产物迁移 | 错误的几何修复会掩盖真实损坏 | 只在 `block.bbox` 有效且 `geometry.bbox` 越界/不一致时修复；两个都越界则失败并打印两个 bbox；sidecar 报告可审计。 |
| 自动并发调整 | 本地/私网默认 4 后，吞吐可能下降 | 监控 p95、timeout、499；如明显回退，再评估 8，但默认仍为 4；不回到 1000。 |
| 部分导出 | 可能让用户误以为全文已翻译 | 默认 `false`；显式开启时 PDF 加可见标记，任务详情列出未翻译片段。 |
| 私网端点默认关闭 | 本机网关的“检测连接”可能误报 loopback blocked | 保持默认 `false`；只优化提示文案与错误说明，不自动放开私网。 |
| 网关响应头变化 | 未来可能带 charset，也可能再变 | 客户端按原始字节解析，不依赖 charset；同时向网关维护方反馈。 |
| Token 明文 | 旧 DB/配置已有明文 | Batch 4 执行 P2-2 迁移与脱敏；旧记录先备份再处理。 |
| 版本选择 | v5.0.2 已发布，修复应进 v5.0.4 还是热修 | 默认 v5.0.4 补丁版；若需紧急热修，至少包含 P0-1/P0-2。 |

**覆盖方式**：用户要求改变上述默认决策时，在对应 Batch 开始前给出明确指令；该 Batch 的 handoff 必须记录“决策变更、受影响文件、重新执行的验收项”。未收到覆盖指令时，按默认决策推进。

---

## 7. 附录

### 7.1 证据索引

| 证据 | 路径/命令 |
|---|---|
| 主日志 | `C:\Users\yusen\AppData\Roaming\retain-pdf-desktop\logs\desktop-main.log` |
| 配置 | `C:\Users\yusen\AppData\Roaming\retain-pdf-desktop\desktop-config.json` |
| 任务库 | `C:\Users\yusen\AppData\Roaming\retain-pdf-desktop\data\db\jobs.db` |
| `031adb` 诊断 | `...\data\jobs\20261210064112-031adb\artifacts\translation_diagnostics.json` |
| `031adb` stdout | `...\data\jobs\20261210064112-031adb\logs\translate-only.stdout.log` |
| `abc231` 诊断 | `...\data\jobs\20261210061115-abc231\artifacts\translation_diagnostics.json` |
| `61158c` 错误 | `...\data\jobs\20261209110259-61158c\logs\translate-only.stderr.log` |
| 旧产物 | `...\data\jobs\20261111171926-5805ba\ocr\normalized\document.v1.json` |
| 旧产物报告 | `...\data\jobs\20261111171926-5805ba\ocr\normalized\document.v1.report.json` |
| 成功对照 | `...\data\jobs\20261209110305-911cb5\artifacts\translation_diagnostics.json` |
| 网关日志 | `C:\Users\yusen\AppData\Local\magpie\logs\app.log` |
| 安装版脚本 | `C:\Users\yusen\AppData\Local\Programs\RetainPDF\resources\backend\scripts\...` |
| 仓库脚本 | `c:\Users\yusen\Downloads\retain-pdf\backend\scripts\...` |

### 7.2 最小复现代码（无网络、无凭证）

```python
import json

s = '{"choices":[{"delta":{"content":"配置"}}]}'
raw = s.encode("utf-8")
latin1 = raw.decode("iso-8859-1")
print(repr(latin1))
# '{"choices":[{"delta":{"content":"é\x85\x8dç½®"}}]}'

parts = latin1.splitlines()
print([repr(x) for x in parts])
# ['{"choices":[{"delta":{"content":"é', '\x8dç½®"}}]}']

json.loads(parts[0])
# JSONDecodeError: Unterminated string starting at: line 1 column 33 (char 32)
```

### 7.3 安装版与仓库对比

| 文件 | 安装版 v5.0.2 | 仓库 HEAD | 判断 |
|---|---|---|---|
| `.../llm/providers/deepseek/client.py` | 与 HEAD 一致（归一化换行后逐字节相同） | 同左 | 未修复 |
| `.../llm/providers/deepseek/transport.py` | 与 HEAD 一致 | 同左 | 未修复 |
| `.../document_schema/validator.py` | 与 HEAD 一致 | 同左 | 未修复兼容性 |
| `.../ocr_provider/paddle_normalize.py` | 与 HEAD 一致 | 同左 | 只对重新标准化生效 |
| `.../translation/entrypoints/translate_only_pipeline.py` | 与 HEAD 一致 | 同左 | 导出闸门未改 |
| `backend/rust_api/src/models/input/resolved.rs` | 安装版为 v5.0.2 构建，无法逐行比对二进制 | 源码为 HEAD | 通过任务 spec 确认 100/1000 worker 行为 |

### 7.4 关键结论一句话

**先关流式、降并发、旧文档重新 OCR，可以立即恢复本机翻译；真正修复需要重写 SSE 帧读取（P0-1）并为旧 OCR 产物增加几何迁移（P0-2），同时修正自动并发与错误分类，最后用 v5.0.4 发布验证。**

---

## 8. DSH 分批执行路线与派单清单

### 8.0 执行进度跟踪

| Batch | 派单 ID | 状态 | 审核结论 | 备注 |
|---|---|---|---|---|
| Batch 1（P0-1 SSE 读取与重试） | `retainpdf-b1-sse-reader-20261210` | 已完成（未合并） | 通过 | 7 文件；15 新增单测 + 705 翻译测试通过；网关 60/60 零坏帧（分支 `fix/b1-sse-reader`） |
| Batch 2（P0-2 旧 OCR 产物几何迁移） | `retainpdf-b2-legacy-geometry-20261210` | 已完成（未合并） | 通过 | 6 文件；10 新增 + 179 schema + 690 翻译测试通过；旧产物 811 块只读迁移 SHA256 一致（分支 `fix/b2-legacy-geometry`） |
| Batch 3（P1-1 自动并发 + P1-2 错误分类/主日志） | `retainpdf-b3-workers-errors-20261210` | 已完成（未合并） | 通过 | 10 文件；Python 18 passed、Rust 447 passed、前端 typecheck + 870 passed（分支 `fix/b3-workers-errors`） |
| Batch 4（P2-1/P2-2 + 发布前回归/实机验收） | `retainpdf-b4-credentials-release-20261210` / `retainpdf-b4-fix-mock-20261210` | 已合并 `main` 并发布 `v5.0.5` | 通过 | 13 文件 + `execution.py` 回归修复（`c6c745ef4`）；Python 1509 passed、Rust 455 passed、前端 870 passed、桌面端 40 passed |

### 8.1 派单总则

**默认按第 6 节决策推进；每批一个 DSH 子代理、一个分支、一个 worktree、一次合并。**

| Batch | 主题 | 建议分支 | 前置依赖 | 合并顺序 |
|---|---|---|---|---|
| Batch 1 | P0-1 SSE 读取与重试 | `fix/b1-sse-reader` | 无 | 第 1 |
| Batch 2 | P0-2 旧 OCR 产物几何迁移 | `fix/b2-legacy-geometry` | Batch 1 的 Python 测试环境；功能上可并行开发 | 第 2 |
| Batch 3 | P1-1 自动并发 + P1-2 错误分类/主日志 | `fix/b3-workers-errors` | Batch 1 的异常类型/诊断字段；Batch 2 合并后 | 第 3 |
| Batch 4 | P2-1 默认导出策略 + P2-2 凭证脱敏 + 发布前回归/实机验收 | `fix/b4-credentials-release` | Batch 1–3 全部合并 | 第 4 |

**执行规则**

1. 每批从最新 `main` 开独立分支；Batch 2/3/4 开工前先 rebase 到前一批合并后的分支。
2. 每批只允许改动本节列出的文件；`git diff --name-only` 必须完全落在允许范围内。需要越界时停止并请求确认，不得顺手重构。
3. 每批交付：变更文件清单、`git diff --stat`、测试命令与原始输出、行为验收结果、未解决风险。
4. 同一文件被多个 Batch 修改时，严格按 Batch 顺序串行合并；后一批先 rebase，解决冲突后再跑本批测试。重点共享文件为 `backend/scripts/services/translation/entrypoints/translate_only_pipeline.py`。
5. 每批结束前执行 `git status --short`，不得留下未跟踪的临时脚本、测试输出、日志或凭证。
6. 禁止在仓库内写入 `paddleToken`、`modelApiKey`、`paddle_token`、`Authorization` 原文；测试 fixture 使用假值，例如 `<redacted>` 或 `test-secret`。
7. 禁止修改安装目录 `C:\Users\yusen\AppData\Local\Programs\RetainPDF\resources\`、用户数据 `...\retain-pdf-desktop\data\`、`desktop-config.json` 和 `jobs.db`；实机验收只读检查，写入由正常应用流程完成。
8. 禁止整体格式化未改动文件、升级依赖版本、修改 `requests` 版本、修改 `allowPrivateProviderUrls` 默认值、修改严格导出闸门默认值。`cargo fmt --check` 若在基线上已有差异，只记录并修复本批改动文件，不批量格式化。

### 8.2 Batch 1：P0-1 SSE 读取与重试

**目标**：用原始字节解析 SSE，消除 ISO-8859-1/U+0085 截断；把流式帧解码错误纳入有限重试；补充诊断计数和真实网关探针。

**前置依赖**：无。基于 `main` @ `906c212c4` 或更新提交。

**允许改动文件（精确路径）**

- `backend/scripts/services/translation/llm/shared/stream_errors.py`（新增，定义 `StreamFrameDecodeError`，避免 `client.py` 与 `transport.py` 循环导入）
- `backend/scripts/services/translation/llm/providers/deepseek/client.py`
- `backend/scripts/services/translation/llm/providers/deepseek/transport.py`
- `backend/scripts/services/translation/artifacts/models.py`（新增 `stream_decode_errors` 诊断字段/计数）
- `backend/scripts/services/translation/artifacts/aggregator.py`（汇总 `stream_decode_errors`/`last_stream_error`）
- `backend/scripts/devtools/sse_gateway_probe.py`（新增，真实网关验证工具；只输出统计，不输出 key/正文）
- `backend/scripts/devtools/tests/translation/test_deepseek_stream_reader.py`（新增）

**禁止触碰**

- `translate_only_pipeline.py` 的导出闸门、`document_schema/`、`validator.py`、`paddle_normalize.py`
- 任何 Rust、前端、桌面端文件；`jobs.db`、`desktop-config.json`、安装目录
- `requests` 依赖版本、网关地址、`trustEnvProxy`、`allowPrivateProviderUrls`
- 测试 fixture 中的真实凭证

**实施要点**

1. `_iter_sse_data()` 用 `response.iter_content()` 按 `b"\n"` 切分，`rstrip(b"\r")`，只把 `data:` 行按 UTF-8 解码；不调用 `str.splitlines()`。
2. 保留 `[DONE]`、`: keepalive`、空行、CRLF、跨 chunk 多字节字符处理；缓冲区设上限。
3. `StreamFrameDecodeError` 携带 `content_type`、`line_length`、前后缀（各截断 80 字符），不携带完整正文。
4. `transport.is_transport_error` 对 `StreamFrameDecodeError` 返回真；帧错误丢弃当前 Session；401/403/402/配额耗尽仍快速失败；流式帧错误允许最多 3 次尝试。
5. `sse_gateway_probe.py` 从 `%APPDATA%\retain-pdf-desktop\desktop-config.json` 读取 `baseUrl`/`model`/`modelApiKey`，只用于内存请求；输出 `bad_frames`、`requests`、`content_type_counts`、`stream_vs_nonstream_equal`，不打印 key、提示词或正文。

**测试/构建验证命令（PowerShell 可直接运行）**

```powershell
Set-Location 'c:\Users\yusen\Downloads\retain-pdf'
python -m pip install -e backend/packages/retainpdf-core
python -m pip install -e backend/packages/retainpdf-devtools --no-build-isolation
python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/translation/test_deepseek_stream_reader.py
python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/translation
python backend/scripts/devtools/sse_gateway_probe.py --requests 60 --concurrency 30 --compare-nonstream 3
```

**行为级验收**

| 验收项 | 通过标准 | 对应第 5 节 |
|---|---|---|
| 合成 SSE | 中文 `配`、无 charset、多字节跨 chunk 均完整解析；无 `JSONDecodeError` | AC-1 |
| 真实网关 | 60 个请求 0 个坏帧；3 个提示词的流式与非流式内容一致 | AC-2 |
| 重试策略 | 截断帧可重试，第二次成功后任务继续；401 不重试 | AC-1/AC-9 |
| 性能 | p95 相对修复前成功路径不增加 10% 以上；不再因解析错误产生重复 499 | AC-9 |
| 范围 | `git diff --name-only` 仅包含上述允许文件；无凭证/正文泄漏 | AC-8 预验收 |

**交付物**：代码提交、测试输出、探针 JSON 摘要、变更文件清单。完整任务重跑（`031adb`/`abc231`）放在 Batch 4，不在本批伪造实机结果。

### 8.3 Batch 2：P0-2 旧 OCR 产物几何迁移

**目标**：在读取旧 `document.v1.json` 时按需修复 `geometry.bbox`，保持幂等，写 sidecar 迁移报告；不覆盖原文件。

**前置依赖**：Batch 1 的 Python 测试环境；功能上独立，可在独立 worktree 并行开发，但合并排在 Batch 1 后。

**允许改动文件（精确路径）**

- `backend/scripts/services/document_schema/legacy_geometry.py`（新增，`repair_legacy_geometry()`）
- `backend/scripts/services/translation/core/ocr/json_extractor.py`（新增带迁移报告的加载入口，保留旧函数）
- `backend/scripts/services/translation/workflow/execution_plan.py`（把迁移报告带入执行计划）
- `backend/scripts/services/translation/workflow/execution.py`（把迁移报告放入翻译结果）
- `backend/scripts/services/translation/entrypoints/translate_only_pipeline.py`（写 `artifacts/document_geometry_migration.json`）
- `backend/scripts/devtools/tests/document_schema/test_legacy_geometry_migration.py`（新增）

**禁止触碰**

- `backend/scripts/services/document_schema/validator.py`（不放宽校验）
- `backend/scripts/services/ocr_provider/paddle_normalize.py`（不改缩放逻辑）
- `document.v1.schema.json`、任何 schema 版本号
- Rust、前端、桌面端、`jobs.db`、安装目录
- 原 `document.v1.json` 的写回；只能读、在内存修复、写 sidecar

**实施要点**

1. 仅在 `block.bbox` 在页内、`geometry.bbox` 越界或与 `block.bbox` 不一致时修复；两个都越界则保持失败并打印两个 bbox。
2. 迁移后 `geometry.bbox` 等于 `block.bbox`；越界的 `lines`/`spans`/`segments` 按比例缩放并 clamp；写入 `metadata.schema_migrations=["legacy_geometry_bbox_v1"]`。
3. 迁移幂等；`repair_legacy_geometry()` 重复调用结果一致。
4. `load_ocr_json_with_migration_report()` 返回 `(data, report)`；旧 `load_ocr_json()` 保持兼容。
5. sidecar 报告字段至少包含：`pages_scanned`、`blocks_repaired`、`migrations`、`source_json_path`；不写正文。

**测试/构建验证命令（PowerShell 可直接运行）**

```powershell
Set-Location 'c:\Users\yusen\Downloads\retain-pdf'
python -m pip install -e backend/packages/retainpdf-core
python -m pip install -e backend/packages/retainpdf-devtools --no-build-isolation
python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/document_schema/test_legacy_geometry_migration.py
python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/document_schema
```

**旧产物只读验证（不写原文件）**

```powershell
Set-Location 'c:\Users\yusen\Downloads\retain-pdf'
$old = 'C:\Users\yusen\AppData\Roaming\retain-pdf-desktop\data\jobs\20261111171926-5805ba\ocr\normalized\document.v1.json'
$before = (Get-FileHash $old -Algorithm SHA256).Hash
@'
import json, sys
from pathlib import Path
sys.path.insert(0, r"c:\Users\yusen\Downloads\retain-pdf\backend\scripts")
from services.document_schema.legacy_geometry import repair_legacy_geometry
p = Path(r"C:\Users\yusen\AppData\Roaming\retain-pdf-desktop\data\jobs\20261111171926-5805ba\ocr\normalized\document.v1.json")
data = json.loads(p.read_text(encoding="utf-8"))
fixed, report = repair_legacy_geometry(data)
b = fixed["pages"][0]["blocks"][0]
print({"blocks_repaired": report.get("blocks_repaired"), "block_bbox": b["bbox"], "geometry_bbox": b["geometry"]["bbox"]})
assert b["geometry"]["bbox"] == b["bbox"]
assert report.get("blocks_repaired", 0) >= 1
'@ | Set-Content -Encoding utf8 "$env:TEMP\check_legacy_geometry.py"
python "$env:TEMP\check_legacy_geometry.py"
$after = (Get-FileHash $old -Algorithm SHA256).Hash
if ($before -ne $after) { throw 'legacy document.v1.json was modified' }
```

**行为级验收**

| 验收项 | 通过标准 | 对应第 5 节 |
|---|---|---|
| 旧产物 fixture | `block.bbox` 与 `geometry.bbox` 修复后一致；校验通过 | AC-5 |
| 真实旧产物 | `5805ba` 第 1 页 `geometry.bbox` 变为 `[70,72,322.5,88.5]`；`blocks_repaired`≥1 | AC-5 |
| 原文件不变 | 迁移前后 SHA256 相同；只写 sidecar | AC-5/AC-8 |
| 异常路径 | `block.bbox` 也越界时不静默修复，仍抛错并含两个 bbox | AC-5 |
| 幂等 | 连续两次迁移结果一致 | AC-5 |
| 完整任务 | `61158c` 不重新 OCR 的端到端重跑放在 Batch 4 | AC-5 待 Batch 4 |

**交付物**：代码提交、单测输出、旧产物只读验证输出、sidecar 报告样例（脱敏）、变更文件清单。

### 8.4 Batch 3：P1-1 自动并发 + P1-2 错误分类/主日志

**目标**：本地/私网 `workers=0` 默认解析为 4；把“未解决片段”从 `python_unhandled_exception` 提升为专用失败码；任务终态写一条可检索的 ERROR 主日志；前端提示与文案同步。

**前置依赖**：Batch 1 的 `StreamFrameDecodeError` 与诊断字段；Batch 2 合并后；Rust 测试环境可用。

**允许改动文件（精确路径）**

- `backend/rust_api/src/models/input/resolved.rs`（本地/私网自动 4）
- `backend/rust_api/src/models/input.rs`（`resolved_workers` 单元测试）
- `backend/rust_api/src/job_failure.rs`（`translation_unresolved_items` 分类、摘要、建议）
- `backend/rust_api/src/job_runner/process_runner/completion_pipeline.rs`（终态 ERROR 日志）
- `backend/scripts/services/translation/entrypoints/translate_only_pipeline.py`（抛出带 items/root_cause 的专用异常）
- `backend/scripts/foundation/shared/structured_errors.py`（失败码/类别/建议映射）
- `backend/scripts/devtools/tests/translation/test_translation_unresolved_items.py`（新增）
- `frontend/src/js/config/model-constants.ts`（自动并发的说明/选项）
- `frontend/src/pages/home/features/credentials/TaskOptionsPanel.tsx`（并发提示）
- `frontend/src/pages/home/features/settings/RuntimeOptionsPanel.tsx`（只改私网端点提示文案，默认值不变）

**禁止触碰**

- `allowPrivateProviderUrls` 默认值（必须保持 `false`）
- 导出闸门默认值、`allow_partial_export`、P2-1 行为（留给 Batch 4）
- `document_schema/`、`validator.py`、`paddle_normalize.py`
- `jobs.db`、`desktop-config.json`、安装目录
- 任何凭证字段或日志中的敏感原文

**实施要点**

1. `resolved_workers()`：`127.0.0.1`、`localhost`、10/8、172.16/12、192.168/16、IPv6 loopback/ULA 返回 4；公网 DeepSeek 维持现值；显式 `workers>0` 优先。
2. Python 侧定义 `TranslationUnresolvedItemsError`，携带 `failure_code="translation_unresolved_items"`、`unresolved_count`、`items`（item_id/page/reason）、`root_cause`（首个 `raw_excerpt`，脱敏）。
3. `job_failure.rs` 输出 `summary="翻译未完成：N 个片段未解决"`、`retryable=true`、建议“只重试失败片段 / 关闭流式 / 降低并发”。
4. `completion_pipeline.rs` 在任务进入 failed 后 `tracing::error!` 输出 `job_id`、`stage`、`code`、`count`；不写 Token/Key/正文。
5. 前端只改提示与选项说明，不改变 `allowPrivateProviderUrls` 默认值；不改导出默认行为。

**测试/构建验证命令（PowerShell 可直接运行）**

```powershell
Set-Location 'c:\Users\yusen\Downloads\retain-pdf'
python -m pip install -e backend/packages/retainpdf-core
python -m pip install -e backend/packages/retainpdf-devtools --no-build-isolation
python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/translation/test_translation_unresolved_items.py
Set-Location 'c:\Users\yusen\Downloads\retain-pdf\backend\rust_api'
cargo fmt --check
cargo test
Set-Location 'c:\Users\yusen\Downloads\retain-pdf\frontend'
npm run typecheck
npm test
```

**行为级验收**

| 验收项 | 通过标准 | 对应第 5 节 |
|---|---|---|
| 本地自动并发 | `127.0.0.1`/私网 `workers=0` 解析为 4；`api.deepseek.com` 维持现值；显式 8 仍为 8 | 第 6 节决策 / AC-10 |
| 错误分类 | 触发未解决片段时 `failure_code=translation_unresolved_items`，`root_cause` 指向真实流式错误 | AC-7 |
| 主日志 | 实机失败任务出现 1 条 `ERROR job terminal failure ...`；本批先以单测/夹具验证格式 | AC-7（实机在 Batch 4） |
| 前端提示 | “自动并发”说明为本地/私网 4；私网端点默认仍关闭 | 第 6 节决策 |
| 范围与默认值 | 未改 `allowPrivateProviderUrls=false`、未改严格闸门、未实现部分导出 | 第 6 节决策 |

**交付物**：代码提交、Rust/Python/前端测试输出、`cargo fmt --check` 输出、失败分类样例、变更文件清单。

### 8.5 Batch 4：P2-1 默认导出策略 + P2-2 凭证脱敏 + 发布前回归/实机验收

**目标**：按第 6 节实施默认导出策略（严格闸门 + 自动只重试失败片段；`allow_partial_export` 可选默认 `false`）；完成 `jobs.db`/诊断包凭证脱敏；跑全量回归、Windows 构建与本机实机验收。

**前置依赖**：Batch 1–3 全部合并；全量测试环境、Windows 构建环境可用。

**允许改动文件（精确路径）**

P2-1：

- `backend/scripts/services/translation/entrypoints/translate_only_pipeline.py`（导出闸门前只重试 `unresolved_items`；读取 `allow_partial_export`，默认 false）
- `backend/scripts/services/translation/artifacts/status.py`（可选部分导出的阻塞语义；默认不改变严格闸门）
- `backend/scripts/devtools/tests/translation/test_translation_partial_export_gate.py`（新增）

P2-2：

- `backend/rust_api/src/db/job_writes.rs`（持久化 `request_json` 前脱敏/改用 `credential_ref`）
- `backend/rust_api/src/db/rows.rs`（兼容旧行缺失 Token 字段；不改变运行期契约）
- `backend/rust_api/src/models/input/ocr.rs`（如需 `credential_ref`/兼容字段，仅做最小新增）
- `backend/rust_api/src/models/public_contract.rs`（公开请求负载脱敏）
- `backend/rust_api/src/worker_command/stage_specs.rs`（OCR/翻译统一使用 `credential_ref`，重试时可从配置/环境解析）
- `backend/rust_api/src/worker_command.rs`（命令负载测试更新）
- `backend/rust_api/src/api_tests/jobs_retry/retry_stage.rs`（从 DB 重试/续跑回归）
- `desktop/src/main/desktop-config.js`（使用 `safeStorage` 或等价机制；至少不明文写入 Token）
- `desktop/src/main/desktop-config.test.mjs`（凭证存储/读取测试）

发布元数据：

- `CHANGELOG.md`
- `desktop/package.json`（版本号）

**禁止触碰**

- `allowPrivateProviderUrls` 默认值（保持 `false`）
- `allow_partial_export` 默认值（保持 `false`）；不得默认绕过严格闸门
- `validator.py`、`paddle_normalize.py`、`document.v1.schema.json`
- 安装目录、用户 `data/`、`jobs.db`、`desktop-config.json`（实机只读检查）
- macOS/Linux 打包目标
- 凭证原文、完整正文、诊断包中的敏感字段值

**实施要点**

1. 严格闸门保持默认；导出前对 `blocking_untranslated_items` 执行一次“只重试失败片段”，成功则继续导出；仍失败才按原闸门报错。
2. `allow_partial_export` 只从显式配置读取，默认 false；开启时 PDF 加可见标记，写 `translation_partial_export.json` 列出未翻译片段；完整任务详情 UI 入口可在 v5.1.0 补齐。
3. `job_writes.rs` 持久化前移除 `request_json.ocr.paddle_token` 等明文；运行期命令仍通过环境/`credential_ref` 传递，不把密钥写入 DB。
4. 脱敏后，重试/续跑必须从 `credential_ref` 或当前桌面配置重新解析 Token；新增“从 DB 重试”的回归测试，不能因脱敏导致重试永不成功。
5. `desktop-config.js` 使用 Electron `safeStorage` 加密 Token；旧明文配置首次读取后迁移，迁移失败时提示用户重新输入，不静默降级。
6. 发布前完成全量测试、Windows 构建、本机安装与真实任务重跑；不通过则禁止发版。

**测试/构建验证命令（PowerShell 可直接运行）**

```powershell
Set-Location 'c:\Users\yusen\Downloads\retain-pdf'
python -m pip install -e backend/packages/retainpdf-core
python -m pip install -e backend/packages/retainpdf-devtools --no-build-isolation
python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/translation/test_translation_partial_export_gate.py
python backend/python-tests/run_python_tests.py
Set-Location 'c:\Users\yusen\Downloads\retain-pdf\backend\rust_api'
cargo fmt --check
cargo test
Set-Location 'c:\Users\yusen\Downloads\retain-pdf\frontend'
npm run typecheck
npm test
npm run build
Set-Location 'c:\Users\yusen\Downloads\retain-pdf\desktop'
npm test
npm run verify-frontend-sync
npm run dist:win32-installer
```

**实机验收步骤**

1. 安装 `desktop/win` 下最新 NSIS 安装包。
2. 重跑 `20261210064112-031adb`、`20261210061115-abc231`、`20261209110259-61158c`，并回归 `20261209110305-911cb5`。
3. 记录新任务 ID，替换下面命令中的 `NEW_*` 占位符。
4. 采集诊断与日志证据。

**实机证据采集命令（PowerShell）**

```powershell
$root = "$env:APPDATA\retain-pdf-desktop\data\jobs"
$jobs = @("NEW_031ADB", "NEW_ABC231", "NEW_61158C", "NEW_911CB5")
foreach ($job in $jobs) {
  $p = Join-Path $root "$job\artifacts\translation_diagnostics.json"
  if (Test-Path $p) {
    $d = Get-Content $p -Raw | ConvertFrom-Json
    [pscustomobject]@{
      Job = $job
      Unresolved = $d.unresolved_translation_count
      RequestExceptions = $d.request_counts.request_exception_attempts
      Workers = $d.configured_workers
    }
  } else {
    [pscustomobject]@{ Job = $job; Unresolved = "missing diagnostics"; RequestExceptions = ""; Workers = "" }
  }
}
Get-ChildItem (Join-Path $root "*\rendered\*.pdf") -ErrorAction SilentlyContinue |
  Sort-Object LastWriteTime -Descending |
  Select-Object -First 4 FullName, Length, LastWriteTime
Select-String -Path "$env:APPDATA\retain-pdf-desktop\logs\desktop-main.log" -Pattern "job terminal failure" |
  Select-Object -Last 4
```

**凭证与默认值检查命令（只输出布尔/计数，不输出值）**

```powershell
$cfg = Get-Content "$env:APPDATA\retain-pdf-desktop\desktop-config.json" -Raw | ConvertFrom-Json
[pscustomobject]@{
  allowPrivateProviderUrls = $cfg.desktopRuntimeConfig.allowPrivateProviderUrls
  stream = $cfg.desktopRuntimeConfig.deepseekStream
}
@'
import json, sqlite3, sys
p = r"C:\Users\yusen\AppData\Roaming\retain-pdf-desktop\data\db\jobs.db"
con = sqlite3.connect("file:" + p.replace("\\", "/") + "?mode=ro", uri=True)
con.row_factory = sqlite3.Row
for job in sys.argv[1:]:
    row = con.execute("select request_json from jobs where job_id=?", (job,)).fetchone()
    if row is None:
        print(job, "missing")
        continue
    req = json.loads(row["request_json"] or "{}")
    token = ((req.get("ocr") or {}).get("paddle_token") or "").strip()
    print(job, "has_nonempty_paddle_token=", bool(token))
'@ | Set-Content -Encoding utf8 "$env:TEMP\check_token_redaction.py"
python "$env:TEMP\check_token_redaction.py" NEW_031ADB NEW_ABC231
```

**行为级验收**

| 验收项 | 通过标准 | 对应第 5 节 |
|---|---|---|
| 任务重跑 | `031adb`、`abc231` 新任务 `unresolved_translation_count=0`，生成 PDF | AC-3、AC-4 |
| 旧文档 | `61158c` 不重新 OCR 也能通过校验并生成 PDF；第 1 页页眉无偏移 | AC-5 |
| 成功回归 | `911cb5` 仍然成功，`unresolved=0`，无新增迁移记录 | AC-6 |
| 可观测 | 主日志出现 `job terminal failure`；DB `failure_code=translation_unresolved_items`（失败场景） | AC-7 |
| 凭证 | 新任务 `request_json` 无明文 `paddle_token`；诊断包不含 Token/Key；从 DB 重试/续跑仍可用 | AC-8 |
| 默认策略 | `allowPrivateProviderUrls=false`；`allow_partial_export=false`；本地自动并发=4 | 第 6 节决策 |
| 构建 | Windows NSIS 安装包构建成功，安装后启动正常 | AC-10 |
| 全量回归 | Python、Rust、前端、桌面测试全部通过 | AC-10 |

**交付物**：代码提交、全量测试输出、Windows 安装包路径、实机重跑证据、AC 勾选表、发布说明、未解决风险。未通过任一项则停在 Batch 4，不发布。

### 8.6 依赖与合并矩阵

| Batch | 功能依赖 | 文件冲突风险 | 合并前必须通过 |
|---|---|---|---|
| Batch 1 | 无 | 低；不碰 `translate_only_pipeline.py` | Batch 1 测试 + 真实探针 |
| Batch 2 | 可与 Batch 1 并行开发 | 中；`translate_only_pipeline.py` 与 Batch 3/4 共享 | Batch 2 测试 + 旧产物只读验证；rebase 到 B1 |
| Batch 3 | Batch 1 异常类型/诊断；Batch 2 已合并 | 高；`translate_only_pipeline.py` 与 B2/B4 共享 | Batch 3 测试；rebase 到 B1+B2 |
| Batch 4 | B1–B3 全部 | 高；`translate_only_pipeline.py` 与 B2/B3 共享 | 全量回归 + 实机验收；rebase 到 B1–B3 |

**冲突处理**：`translate_only_pipeline.py` 由 Batch 2、3、4 顺序修改；后一批先 rebase，冲突解决只保留“前批已合并行为 + 本批新增行为”，不得回退前批测试。若冲突无法在 30 分钟内解决，停止并交回上一批责任人。

### 8.7 DSH 派单模板

```text
Batch: <B1/B2/B3/B4>
Repo: c:\Users\yusen\Downloads\retain-pdf
Base: main @ <commit>
Branch: <fix/bN-...>
Worktree: 独立 worktree，禁止与其它 Batch 共用工作区

目标:
<复制本节对应 Batch 的目标>

允许改动文件:
<逐条复制 8.x 的精确路径>

禁止触碰:
<逐条复制 8.x 的禁止项；特别注明不得改 allowPrivateProviderUrls 默认值/严格闸门/用户数据/安装目录>

验证命令:
<复制 8.x 的 PowerShell 命令>

行为验收:
<复制 8.x 表格，标注对应 AC>

交付:
1. git diff --name-only
2. git diff --stat
3. 测试命令与原始输出
4. 行为验收结果
5. 未解决风险/需要用户决策的事项

规则:
- 只改允许文件；越界先停止并询问。
- 不写入密钥/正文/用户数据。
- 完成后不要自行合并；等待上一批合并后再 rebase。
```

### 8.8 批次完成判据

1. 本批测试全部通过，且真实网关/实机证据符合行为验收表。
2. `git diff --name-only` 全部落在允许范围；`git status --short` 无临时文件。
3. 没有新增敏感字段、没有修改安装目录/用户数据/默认安全策略。
4. handoff 已记录变更文件、测试输出、AC 勾选和未解决风险。
5. 上一批已合并；本批已 rebase 并通过本批测试。
