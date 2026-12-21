> Status: Archived (Batch 0–4 code implementation complete; available local verification passed. Fruncillo production-sample acceptance remains pending because source job artifacts are unavailable.) | Canonical: `doc/core/python/README.md`

# RetainPDF 翻译质量审查与修复计划（定稿）

> **文档性质**：基于六轮本机任务记录、源码审阅及 2026-12-20 分批实施的计划与执行记录。历史观测值见第 2 节，实施顺序与状态见第 6 节，验收条件见第 7 节。
> **更新日期**：2026-12-20
> **审查样本**：`2026_Fruncillo_A_spherical_multipole_expansion_of_acoustic_analogy_for_propeller_noise.pdf`（J. Fluid Mech. 2026, 1047, A56, 51 页）
> **本地证据目录**：`C:\Users\yusen\AppData\Roaming\retain-pdf-desktop\data\jobs\`（最新留存任务 `20261218235721-c3991f`；历史 5 轮任务基线已记录于第 2 节，后续已被本地清理）
> **影响范围**：`backend/scripts/services/document_schema/`、`backend/scripts/services/translation/`、`backend/scripts/services/rendering/`、`backend/scripts/services/ocr_provider/`、设置默认值与「彻底重跑」链路（`frontend/src/`、`backend/rust_api/src/services/jobs/facade/command/`、`backend/rust_api/src/job_runner/ocr_flow/`、共享配置 `backend/config/paddle_optional_payload.json` 及相关测试）

---

## 1. 定稿结论摘要

1. **联合配置对照**：Fruncillo 样本中，VL-1.8 三项跨页开关联合关闭后，空块、内页标题误标和正文漏译明显减少。两种配置下 `aside_text`、`header`、`formula_number` 的标签分布也有差异。各开关贡献、标签变化发生在哪一步以及模型对个别截译的影响仍待验证。
2. **新上传实测已大幅改善（`20261218235721-c3991f`，`false/false/false`）**：空块 `18 → 0`、`doc_title` `21 → 1`、内页 `front_matter_prose` 误丢 `24 → 0`、左侧竖排 DOI 与页眉自动恢复为 `aside_text` / `header`、公式编号 `0/63 → 61/63`、`<7.5 pt` 缩字块 `7 → 0`、相邻两轮 HTTP 总请求 `214 → 122`（`-43%`）、`direct_typst` 首次成功率 `69.1% → 93.3%`。请求量和首次成功率需结合第 2 节的分母解读。
3. **代码仍需收口的 3 类前置重点**（吸收 Codex 审阅结论）：
   - **默认值与重跑（D5–D7）**：先统一前端、Rust、Python 的模型级缺省行为，保留历史快照语义，再接入两种重跑入口。
   - **防御边界（P0-A / P0-B / P0-C）**：修复 `relations.py:48` `order=0 → -1` 缺陷并限首页判定；P0-B 改为**三级成对恢复**避免重复正文；P0-C 改为**多信号联合条件**并严格落盘 `policy.translate=false`，防误杀中文竖排正文。
   - **质量复核**：逐条复核 26 条粒度错配告警，追踪 p21 疑似截译。对 40 处图引用验证点击位置和目标，定位 p33、p39 文本残留。空流补偿限于现有重试预算。

> **证据分层说明**：以下明确区分 **【已实测】**（本机任务产物与渲染图核验）、**【已源码核实】**（仓库源码/测试静态确认，含 Codex 独立复核）与 **【待补验证】**（尚未跑单开关拆解、线上 `optionalPayload` 抓包或多文档回归集）。

---

## 2. 六轮任务实测基线对照【已实测】

前 5 轮任务参数均记录为 `PaddleOCR-VL-1.8`（`restructure_pages=true`、`relevel_titles=true`、`merge_tables=true`、`layout_split_formula=true`、`language="ch"`）；第 6 轮为新建上传，记录的三项跨页开关均为 `false`。全部 6 轮均使用 `opencode-go/deepseek-v4.1-flash`（`http://127.0.0.1:3425/v1`、`mode="sci"`、`math_mode="direct_typst"`、`repair_profile="fast"`、`workers=8`、`tables="off"`、未启用术语表）。

| 任务 ID | 完成时间 | 记录的跨页开关 (`r/t/m`) | 渲染引擎 | `translated` / `kept_origin` | HTTP（成功/失败） | `direct_typst` 成功率 | 空块 | `doc_title` | 内页 `fm_prose` 误丢 | 公式号配对 | `<7.5 pt` 缩字 | `review` 报错 | 链接 `moved`/`unresolved` |
| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |
| `20261218222609-d2162a` | 06:35 | `true/true/true` | `rpr_fit` | 324 / 172 | 233（227 / 6） | 74.26% | 18 | 21 | 24（12 页） | 0/63 | —（`min=4.8pt`） | 3 | — |
| `20261218223906-02ac82` | 06:41 | `true/true/true` | `typst` | 327 / 169 | 4（4 / 0） | — | 18 | 21 | 24（12 页） | 0/63 | — | 7 | — |
| `20261218224345-365e00` | 06:51 | `true/true/true` | `typst` | 329 / 167 | 213（213 / 0） | 73.74% | 18 | 21 | 24（12 页） | 0/63 | — | 7 | — |
| `20261218231649-a16910` | 07:24 | `true/true/true` | `typst` | 336 / 160 | 234（213 / 21） | 72.31% | 18 | 21 | 24（12 页） | 0/63 | 7（`min=4.49pt`） | 7 | 211 / 36 |
| `20261218234316-b1d84a` | 07:50 | `true/true/true`¹ | `typst` | 319 / 177 | 214（214 / 0） | 69.06% | 18 | 21 | 24（12 页） | 0/63 | 7（`min=4.49pt`） | 3 | 211 / 36 |
| **`20261218235721-c3991f`** | **08:06** | **`false/false/false`**² | **`typst`** | **248 / 100** | **122（122 / 0）** | **93.26%** | **0** | **1** | **0** | **61/63** | **0** | **26**³ | **283 / 40**⁴ |

> ¹ 历史记录显示，`07:42:58` 已保存三项为 `false`，派生任务 `b1d84a` 仍沿用旧快照的 `true/true/true`。该轮在 `workers=8` 下未记录空流失败，仍出现空块与误标。表中开关来自任务记录，云端收包待验证。
> ² `c3991f` 中 `p3[0]` 竖排 DOI 恢复为 `aside_text`、`p3[1]` 页眉恢复为 `header`，`DOI_in_body_hits=0`、`DOI_in_continuation_units=0`、`journal` 误译/混排归零，表 2/表 4 题注恢复正常；另观察到 `p33`、`p39` 底层文本层残留与 `p1` CC 版权声明未译（视觉均无重叠）。注：目视 `b0_p21.png` 可见 1 处轻微译文残缺（`"可得如下表"`）及 `(3.6)` 下方 `"者的和。"` 与下段略近。
> ³ 26 条均记录为 `unit>src` 粒度错配候选，真实截断数量待同粒度复核，见 P1-B。
> ⁴ **40/40 处**均为 `ﬁgure N`（35）/ `ﬁgures N`（5）对应 JFM 目标名 `fN`（40），属于“链接重定位未解决”（并非原链接丢失），详见 P2-D。

### 2.1 基线冻结与统计口径（Batch 0）

- 在隔离目录建立脱敏回放包和清单。记录样本版本、文件摘要、引擎、模型、有效参数、页码映射、OCR 原始块、标准化块、翻译单元及成员对应关系、质量报告、链接与渲染结果。缺失项注明来源和补采方式。历史五轮仅存统计，复现任务单独编号。
- 对比 `b1d84a` 与 `c3991f` 时，`translated + kept_origin` 分别为 496 和 348。另列实际翻译单元数、缓存命中数、HTTP 成功/失败及重试次数。请求数下降约 43% 是两轮总数差异。首次成功率按首次即通过校验的单元数除以实际首次尝试的 `direct_typst` 单元数，排除缓存命中，列出分子、分母。历史缺项标注未知，保留原报表百分比。
- `fm_prose`（历史称 `front_matter_prose`）为审计指标。按源 PDF 页号、区域和文本片段确认内页正文，核对 `front_matter_text`、metadata 角色、`policy.translate=false` 及跳过原因，按源段去重，另列页数。对 24 段历史记录建立区域清单，无法定位的项目标为未核验。
---

## 3. 实施决策（D1–D10）

以下决策用于实施与验收，批次顺序以第 6 节为准。

| 编号 | 决策结论 | 定稿口径（直接作为实施与验收依据） | 状态 |
| --- | --- | --- | --- |
| **D1 实施顺序** | 先冻结基线，再分批实施 | 联合对照已记录。单项实验和云端收包验证可选，两个后端的本地请求契约测试必做。 | 已定稿 |
| **D2 重复页眉** | **默认保留原文** | 高置信度重复页眉、页脚默认保留原文与原始版式，跳过翻译及连续段合并。正文标题和具有独立语义的页首内容继续按原策略处理。 | 已定稿 |
| **D3 竖排 DOI 水印** | **跳过翻译，原样保留** | 高置信度页边版权及 DOI 水印保留源 PDF 内容、方向和链接，禁止参与翻译、连续段合并及源文字剥离。低置信度候选仅记录诊断。 | 已定稿 |
| **D4 表格内容** | **主线保持 `tables="off"`** | 本轮以 `tables="off"` 为正式回归基线，表题、图题及可译注释纳入主线验收。表格内容翻译作为独立可选实验。 | 已定稿 |
| **D5 VL-1.8 默认值** | 新任务三项缺省均为 `false` | 分别解析 `restructure_pages`、`relevel_titles`、`merge_tables`，显式布尔值优先。其他模型沿用各自默认值。 | 已定稿 |
| **D6 彻底重跑语义** | **默认采用当前已保存设置 + 保留原快照入口** | 彻底重跑默认采用当前已保存的 OCR、翻译和渲染设置，并提供按原任务参数重跑的入口。两种方式均强制绕过相关缓存，保留原任务来源与页码范围，展示实际生效参数摘要。 | 已定稿 |
| **D7 历史快照** | 按历史策略解析缺项 | 显式值优先，缺项按可验证的历史版本补齐。版本未知时展示推断值及依据。新任务固化最终生效的非敏感参数及默认值策略版本。 | 已定稿 |
| **D8 跨页恢复** | 样本先行，高置信度成对提交 | 缺少可回放异常证据时先交付检测、诊断及合成测试，自动切分待验证。 | 已定稿 |
| **D9 截断复核** | 同粒度重判并保留真实异常 | 逐条核对原 26 条，误报、真实截断、证据不足分别计数。 | 已定稿 |
| **D10 空流处理** | 现有预算内最多补偿一次 | 先记录空流与补偿效果，自适应并发留待多任务数据评估。 | 已定稿 |

---

## 4. 目标处理顺序与策略边界

```mermaid
flowchart LR
    PDF["源 PDF 与有效配置 D5–D7"] --> OCR["OCR 原始结果"]
    OCR --> CLASS["单页分类 P0-A"]
    CLASS --> GEO["统一 PDF 坐标与源页码"]
    GEO --> META["文档级页眉、水印识别 P1-A / P0-C"]
    META --> REC["空块与跨页恢复 P0-B"]
    REC --> NUM["公式号配对与策略校正 P2-C"]
    NUM --> POLICY["写入最终 policy.translate"]
    POLICY --> ITEMS["提取翻译成员"]
    ITEMS --> CONT["连续段合并"]
    CONT --> TRANS["翻译与空流补偿 P2-A"]
    TRANS --> REV["单元与成员复核 P1-B"]
    REV --> CLEAN["源文字清理与双引擎渲染 P2-B"]
    CLEAN --> LINK["输出复核与链接重定位 P2-D"]
```

源物理页身份须在单页分类前可用，跨页统计须在取得文档上下文后执行。当前 [Paddle 归一化](../../backend/scripts/services/ocr_provider/paddle_normalize.py#L248) 在行重建后恢复文本，随后处理目录和符号表。实施时核对这些步骤及公式补号的实际调用顺序，对受影响块重新校验角色和策略，检查最终落盘、提取、合并及源文字清理结果，防止后续重建覆盖跳过标记。

---

## 5. 根因核验与修订后修复设计

### P0-A：`relations.py` 未限制首页且存在 `order=0 → -1` 缺陷【已源码核实 + 已实测】

- **源码锚点**：
  - [relations.py](../../backend/scripts/services/document_schema/provider_adapters/paddle/relations.py#L41)、[relations.py](../../backend/scripts/services/document_schema/provider_adapters/paddle/relations.py#L77)、[relations.py](../../backend/scripts/services/document_schema/provider_adapters/paddle/relations.py#L129)
  - 调用方与测试：[page_reader.py](../../backend/scripts/services/document_schema/provider_adapters/paddle/page_reader.py#L16)、[test_paddle_metadata_and_captions.py](../../backend/scripts/devtools/tests/document_schema/test_paddle_metadata_and_captions.py#L26)
- **关键修正（吸收 Codex P0-01）**：
  - `relations.py:48` 中 `int(block.get("__rp_order__", -1) or -1)` 会把合法 `order=0` 转为 `-1`，导致每页首块绕过 `0 <= order` 判定；同时当 `_body_flow_start_order()` 返回 `-1` 时前置规则不触发，因此“标题前所有 text 必被标记”的说法过强。
  - `test_paddle_metadata_and_captions.py` 大量使用单参数调用，不可新增必填位置参数；且 `relations.py:174-175` 仅计数 ASCII 单词，不可用于判断中文长段。
- **修复设计**：
  1. 保持 `classify_page_blocks(parsing_res_list, *, page_index=0)` 对历史单参数调用兼容。生产路径由 `page_reader.py` 显式传入从零计的源 PDF 物理页索引，保留范围内页序及 OCR 分块局部页序映射。仅确认源索引为 0 才启用回溯。生产路径映射未知时显式传入未知状态，跳过回溯并记录诊断。覆盖从第 5 页开始、非连续范围及第二个 OCR 分块首面。
  2. 修复 `order=0` 取值 Bug（仅在缺失/`None` 时回退 `-1`），补首块回归测试。
  3. 前置区域回溯推断限制在真实首页；候选标题前若已出现可信正文（兼容中英文长度判断）、公式序列或图表正文结构，即终止回溯；保留独立 metadata cue 识别与双语封面测试。

### P0-B：空块与跨页倒并必须采用三级成对恢复（禁止单边回填）【已实测 + 已源码核实】

- **源码锚点**：
  - [pdf_text_recovery.py](../../backend/scripts/services/document_schema/pdf_text_recovery.py#L99)（仅修 `\ufffd`，不处理空块）
  - [column_signals.py](../../backend/scripts/services/document_schema/provider_adapters/paddle/column_signals.py#L91)（已有 `text_missing_but_bbox_present`、`peer_block_absorbed_text` 信号框架）
  - [json_extractor.py](../../backend/scripts/services/translation/core/ocr/json_extractor.py#L605)、[orchestrator.py](../../backend/scripts/services/translation/services/continuation/orchestrator.py#L41)
- **核心风险（吸收 Codex P0-02 / P0-03）**：若 p2 已吸收为 `A+B` 而 p3 为空，**仅回填 p3** 会造成 `B` 重复翻译且 p2 缩字不变；同时既有 `_replace_block_text()` 会将行重构为纯 `type='text'` 片段，直接用于含复杂公式的倒并块会破坏数学结构。
- **三级修复设计**：

| 场景 | 判定条件 | 处理方式 |
| --- | --- | --- |
| 独立空块 | 有可信文本层，邻近块未吸收该段内容 | 单块回填 |
| 高置信跨页倒并 | 前块尾部与后块文本层高置信匹配，分界明确（密度 `2.5x` 仅作候选触发，不单独授权切分） | **同时修复两块，成对原子提交** |
| 低置信异常 | 扫描件、公式密集、文字层损坏、多栏歧义、边界不明 | 保留原始证据，记录未恢复告警 |

**匹配与放行规则（D8）**：将前块 OCR 文本记为 S，前后页目标区域的可信文本层分别记为 A、B。统一空白、断行连字符及连字，保留原始字符与公式边界映射。仅在阅读顺序相邻、栏位对应、坐标有效且无受保护块干扰时生成跨页候选。记录 A 与 S 前缀、B 与 S 后缀的有序匹配覆盖率（匹配字符数 / 各自有效字符数）、切点、次优候选和拒绝原因。

首版自动切分要求 A、B 均非空，归一化后完整匹配且恰好覆盖 S，切点唯一并位于可安全拆分的片段边界。多解、短语重复导致归属不明、数学结构跨界或任一侧投影校验失败时，两块均保留原状。独立回填前排查相邻块及同栏已有内容，存在部分吸收疑点时进入诊断。放宽匹配条件须先用标注样本验证。

- **投影与几何约束**：须在坐标转为 PDF points 后执行，同步维护 `text`、`content.text`、`lines`、`segments`、`line_texts`、`content.line_texts`、`bbox`/`geometry.bbox`、`text_flow`、`policy.translate`、恢复来源与数学片段（优先保留 OCR 可信公式，由文本层辅助定界）；明确哪些修复块仍允许进入 `continuation`（避免 `provider_body_repair_applied` 一刀切跳过边界审核）；保证幂等（重复归一化不二次切分）。

### P0-C：竖排 DOI 水印须用多信号联合条件 + 显式 `policy.translate=false`【已实测 + 已源码核实】

- **源码锚点**：
  - [block_labels.py](../../backend/scripts/services/document_schema/provider_adapters/paddle/block_labels.py#L10)（`aside_text` 实际映射为 `sub_type="metadata"`，不存在 `sub_type="aside_text"` 角色）
  - [contract_v1.py](../../backend/scripts/services/document_schema/contract_v1.py#L135)、[json_extractor.py](../../backend/scripts/services/translation/core/ocr/json_extractor.py#L578)
  - [rules.py](../../backend/scripts/services/translation/services/continuation/rules.py#L222)、[test_continuation_body_only.py](../../backend/scripts/devtools/tests/translation/test_continuation_body_only.py#L77)
- **关键修正（吸收 Codex P0-04 / P1-01）**：
  - 禁止用“窄高几何框 `OR` 版权词”——会误杀中文竖排正文、装订页边信息、旋转表注与窄栏说明；独立的 `IEEE` / `AIAA` / `Elsevier` 机构名亦不作强跳过依据。
  - `json_extractor.py:580-585` 优先读取显式 `policy.translate`，只追加 `skip_translation` 标签未必生效；同时 `continuation` 历史测试要求无完整角色标注的旧数据仍可合并。
- **修复设计**（沉淀在 `document_schema` 公共层，兼顾 Paddle 与 MinerU）：
  1. 联合条件：`页边几何候选 AND (明确 DOI/版权上下文 OR 高置信跨页重复水印模式) AND 排除正文/图表题注/公式/正常竖排版心`。
  2. 复用既有 `metadata` 等已支持角色（不新增未映射的 `sub_type="aside_text"`），**显式写入 `policy.translate=false`、`translate_reason`**，保留原始 `provenance.raw_label`，禁止进入译文覆盖与源文字剥离。
  3. 在 `continuation` 的 `eligible()` 中显式拒绝 `policy_translate is False`（保留缺省历史数据的合并兼容性），并验证移除页边干扰后前后块不发生错误跨越合并。

### P1-C & D5：「彻底重跑」8 项浅合并契约 + VL-1.8 默认值 6 环节统一【已实测 + 已源码核实】

- **源码锚点**：
  - 重跑入口：[StatusCardMain.tsx](../../frontend/src/pages/home/features/status/StatusCardMain.tsx#L109)、[StatusCardEmbedded.tsx](../../frontend/src/pages/home/features/status/StatusCardEmbedded.tsx#L320)、[controller.ts](../../frontend/src/js/features/job-runtime/controller.ts#L311)
  - 既有参考实现：[StageRetryTools.tsx](../../frontend/src/pages/home/features/status/StageRetryTools.tsx#L47)
  - 后端浅合并：[stage_retry_request.rs](../../backend/rust_api/src/services/jobs/facade/command/stage_retry_request.rs#L20)、[stage_retry_overrides.rs](../../backend/rust_api/src/services/jobs/facade/command/stage_retry_overrides.rs#L111)
  - 默认值矛盾：[dialog-sync.ts](../../frontend/src/js/features/credentials/dialog-sync.ts#L16)（VL-1.8 未保存项置 `false`） vs [OcrProviderPanels.tsx](../../frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx#L174)（硬编码 `defaultChecked=true`） vs [providers.ts](../../frontend/src/js/config/providers.ts#L164) vs [paddle_api.py](../../backend/scripts/services/ocr_provider/paddle_api.py#L174)
- **请求构造与现有测试**：[共享 JSON](../../backend/config/paddle_optional_payload.json)、[Rust 构造器及测试](../../backend/rust_api/src/job_runner/ocr_flow/paddle_payload.rs#L55)、[Python 测试](../../backend/scripts/devtools/tests/document_schema/test_paddle_api_retry.py#L85)。两端现有 VL-1.8 缺省测试均断言三项为真，Batch 1A 同步更新。

#### Batch 1A：模型级默认值与历史快照

| 模型 | 新任务缺省 | 显式值 |
| --- | --- | --- |
| PaddleOCR-VL-1.8 | 三项分别默认 `false` | 逐项保留 `true` 和 `false` |
| PaddleOCR-VL-1.5 / 1.6 | 继承现有共享配置 | 逐项保留 |
| PP-StructureV3 | 沿用独立构造路径 | 遵循现有支持范围 |

保留共享 JSON 中旧模型的基线。Rust 和 Python 在加载共享配置后应用模型默认值，最后覆盖显式选项。用同一组输入对比两端最终 camelCase 字段，覆盖全缺省、部分缺省、全开、全关和混合值。前端覆盖初开、模型往返切换、保存、重启、缺失配置及最终请求，区分界面推导的默认值与用户选择。

按当前设置重跑采用已保存配置。按原快照重跑优先使用已固化的生效值，其次采用快照显式值，缺项按可核实的创建版本或策略版本补齐。对确认属于本次变更前的 VL-1.8，缺项恢复为 `true`。无法确定版本时采用对应模型现行缺省，提交前逐项标明推断及依据，记录实际值。验收同一旧任务在两种模式下的最终请求，并验证新版任务跨版本重跑仍复现已固化值。

#### Batch 1B：完整参数构造与双入口
  1. **不把全局 `overrides` 改为递归深合并**（避免影响重翻/渲染/第三方调用方）；改为建立专门的完整重跑参数构造器，满足 8 项契约：
     - **页码范围**：默认继承原任务 `page_ranges`（防局部任务扩为全书）；
     - **OCR Provider**：切换 Provider 时按目标白名单重建，不残留旧 Provider 字段；
     - **`options` 嵌套对象**：浅合并会整块替换，须提交完整归一化客户端配置并明确缺省语义；
     - **术语表**：同步处理 `glossary_id`、`glossary_entries`、`glossary_inline_entries` 与 count，明确区分继承/关闭/替换；
     - **认证凭据**：复用新建任务解析策略，防空字符串覆写旧值或跨端点误复用，展示/日志脱敏；
     - **可选参数**：`url`、`reasoning_effort`、采样参数等显式序列化恢复默认值；
     - **强制缓存绕过**：复用 [stage_retry.rs](../../backend/rust_api/src/services/jobs/facade/command/stage_retry.rs#L121) 已有的合并后强制设置。测试覆盖 `ocr.no_cache=false`、替换整个 `translation.options`、显式 `bypass_cache=false` 后，两种彻底重跑仍强制两项为真，同时检查普通阶段重试。
     - **幂等键**：复用 [请求指纹](../../frontend/src/js/api/idempotency.ts#L62) 与 [成功后清键](../../frontend/src/js/api/http.ts#L114)。同一请求进行中双击只创建一个派生任务，网络中断后相同请求复用键，配置变化生成新键，成功后主动再次提交允许创建新任务。检查两种模式切换及两张卡并发点击。
  2. **双入口与可观测性**：`StatusCardMain` 与 `StatusCardEmbedded` 均默认提供“按当前设置重跑”并保留“按原任务快照重跑”入口，详情/确认处展示实发关键参数摘要（`paddle_model`、`restructure_pages`、`relevel_titles`、`merge_tables`、`workers`、`glossary`）。
  3. **请求验收**：通过本地 HTTP 测试服务走 [jobs-actions.ts](../../frontend/src/js/api/jobs-actions.ts#L173) 真实请求分支，核对请求体、幂等键、派生任务生效快照和最终 OCR payload。前端 Mock 仅覆盖交互。摘要注明参数来源、历史推断与最终生效值，凭据脱敏。
  4. **嵌套 `paddle_model` 残留清理**：顶层有效值优先，仅历史嵌套值时按兼容迁移，生成规范配置时移除冗余嵌套字段（并独立核实 `ocr.language="ch"` 映射影响）。

### P2-C（Batch 2A）：公式号配对【已实测 + 已源码核实】

- **源码锚点**：[formula_numbers.py](../../backend/scripts/services/document_schema/formula_numbers.py#L63)、[test_formula_numbers.py](../../backend/scripts/devtools/tests/document_schema/test_formula_numbers.py#L42)
- **统计待核**：记录为 63 个展示公式、61 个 `layout_block` 配对、1 个 `no_candidate`，另 1 个状态未知。先按页号和块 ID 建立 63 行清单，记录是否应编号、人工编号、自动编号、来源及结果。将正确配对、误配、无编号且未配、无候选、歧义、其他跳过逐项互斥归类并核对合计。正确配对率分母为人工确认应编号数，误配率分母为实际配对数，另报误配绝对数。保留布局、LaTeX `\tag`、PDF 文本层和 OCR 四源链路。
- **修复设计（吸收 Codex P1-02）**：在既有配对器中补充普通短 `text` 编号候选，复用几何代价与歧义判断，**仅对唯一成功配对的候选**修改语义角色与 `policy.translate=false`（禁止全局把 `(1)`、`(A2)` 预标为公式号）。验收分母为**人工确认的有编号展示公式数**，而非硬定 `63/63`。

### P1-B（后置于 P2-C）：`truncated_translation` 单元/成员粒度对齐【已实测 + 已源码核实】

- **源码锚点**：[quality.py](../../backend/scripts/services/translation/llm/validation/quality.py#L226)、[test_translation_quality_checks.py](../../backend/scripts/devtools/tests/translation/test_translation_quality_checks.py#L141)
- **复核起点**：原 26 条均有整单元源文与单成员译文长度错配迹象，例如 `p002-b005` 为 2708 对 89。逐条保存单元 ID、成员 ID、两侧有效长度、复核结果和证据，检查 p21 疑似残句是否涉及其中。粒度错配可与真实截断同时发生。
- **校验路径**：[unit_source_text](../../backend/scripts/services/translation/llm/validation/english_residue.py#L30) 优先取单元源文。[结果校验](../../backend/scripts/services/translation/llm/result_validator.py#L23) 与 [最终处理](../../backend/scripts/services/translation/services/finalization/untranslated.py#L14) 共用检查函数，调用方须明确当前粒度，并分别验证在线重试和离线报告。
  1. **单元级**：拆分前比较整单元源文与完整译文。两侧分别剥离 Typst、占位符、行内及展示公式、纯编号后比较自然语言，独立保留公式完整性检查。完整译文缺失或剥离后为空时检查是否漏译。
  2. **成员级**：对齐成员源文和对应译文。连续段语序重排允许成员长度变化，单成员长度异常仅作诊断，结合整单元及拆分前后内容守恒判断漏段。
  3. **输出级**：对照翻译结果、最终 PDF 可见文字和区域截图，区分模型截断、拆分丢失与渲染裁切。逐项追踪 p21 “可得如下表”及式 (3.6) 附近内容。
- **回归**：覆盖完整翻译、真实大段截断、成员间重分配、公式密集、空成员及渲染裁切。保留既有真实截断测试，记录误报、真实异常、证据不足三类数量，合计 26。

### P1-A：重复页眉兜底、表题核查与语境化术语表【已实测 + 已源码核实】

- **现状更新**：`c3991f` 关闭跨页开关后，页眉已恢复为 `header` 并零误译；表 2/表 4 题注已恢复正常。未挂术语表时观察到多种译法（`观测点` 15 / `观测者` 14 / `观察者` 25；`迎角` 8 / `攻角` 9 / `入射角` 5；`转子平面` 8 / `旋转平面` 7 / `旋翼平面` 6；`球贝塞尔`/`球 Bessel`；p33 正文留 1 处 `Propeller B`）以及 p21 末行疑似截译（`"可得如下表"`）。
- **修复设计（吸收 Codex P1-04）**：
  1. 重复页眉兜底规则主要处理被误标为普通 `text` 的块（结合页边位置、短文本、跨页重复率与奇偶页规律，防误伤首见章节标题与重复表头）。
  2. 表题/图注完整性检查聚焦**表/图号、对象 A/B、单位与工况参数、未闭合结构、大段英文残留**，不以“缺主谓结构”作为硬门禁。
  3. 提供气动声学示例术语表（默认不挂载，独立于通用规则，按需启用）：`multipole` 类采用词组优先匹配，`observer`/`incidence`/`rotor plane`/`degree`/`order` 按语境标注推荐与例外，对照挂载前后输出，检查无关语境和未挂载任务。

### P2-B：底层英文文本残留诊断（优先复用既有集合）【已实测 + 已源码核实】

- **源码锚点**：[page_gate.py](../../backend/scripts/services/rendering/source_cleanup/planning/page_gate.py#L48)、[planner.py](../../backend/scripts/services/rendering/source_cleanup/planning/planner.py#L86)、[document.py](../../backend/scripts/services/rendering/source_cleanup/pdf/document.py#L139)、[test_bbox_text_strip_document.py](../../backend/scripts/devtools/tests/rendering/test_bbox_text_strip_document.py#L251)
- **关键修正（吸收 Codex P1-05）**：仓库已记录 `skipped_complex_page_indices` 等 **5 个跳过集合**，先将其与具体原因（公式保护、内容流阈值、视觉背景、Form XObject）输出到诊断报告（明确 0 基/1 基页码），再对 `c3991f` 中 **p33、p39**（视觉干净但底层可抽取英文）建立逐块定位表，确认根因后再决定是否调整块级剥离逻辑。

### P2-A：完整空流专门异常与受控补偿【已实测 + 已源码核实】

- **源码锚点**：[client.py](../../backend/scripts/services/translation/llm/providers/deepseek/client.py#L554)、[transport.py](../../backend/scripts/services/translation/llm/providers/deepseek/transport.py#L216)
- **关键修正（吸收 Codex P2-01）**：`transport.py:221-222` 对普通 `ValueError` 直接不可重试；同时第 5/6 轮同为 `workers=8` 却均零空流失败，说明并发 8 仅具波动性、因果未坐实（`workers=3–4` 仅作临时排障建议）。修复方案：为“完整结束但无内容”定义专门异常类，在既有 HTTP 重试预算内最多补 1 次退避/受控非流式回退（同步修改 HTTP `stream` 与 body 字段），再次空流按预算终止本次补偿，记录原始原因，记录空流/补偿/成功/终败计数，认证失败、损坏帧、部分输出及业务校验失败分别按原分类处理。自适应降并发移至后续评估，依据多任务空流率、补偿成功率、吞吐及并发分布决定。

### P2-D：`link_relocation` 连字 `NFKC` 与受限 `f\d+`【已实测 + 已源码核实】

- **源码锚点**：[link_relocation.py](../../backend/scripts/services/rendering/document/link_relocation.py#L48)、[link_relocation.py](../../backend/scripts/services/rendering/document/link_relocation.py#L278)、[test_translated_link_relocation.py](../../backend/scripts/devtools/tests/rendering/test_translated_link_relocation.py#L73)
- **关键修正（吸收 Codex P2-02）**：`c3991f` 中 **40/40 处** `unresolved` 全为 `ﬁgure N`（35）/ `ﬁgures N`（5）配 `destination=fN`（40）。修复须在 `:285` 邻近编号补全**之前**对锚点执行 `NFKC` 归一化；`f\d+` 兜底须校验目标编号与锚点编号一致（严格区分 `f1` 与 `f10`、同段多次引用、跨页引用、图表公式文献互不误配）；若对译文全文归一化则须维护字符→原始 bbox 映射。

---

### 实施状态更新（2026-12-20）

Batch 0–4 的代码工作已按序实施。真实 Fruncillo 原始 OCR、六轮逐块映射和最终 PDF 不在当前工作副本，故这些实样门禁仍待验证。合成空块回放不等同于真实倒并复现。

- Batch 0 已保存六轮统计与回放用例清单。缺少原始 PDF、原始 OCR、完整任务报表及 HTTP 分母，逐样本追溯待补。
- Batch 1A–1C、Batch 2A–2B、Batch 3A–3B 和 Batch 4 的代码已落地。
- 验证记录：Python 全量 1549 passed、2 skipped；Rust 476 passed；前端 871 passed；定向前端 21 passed；类型检查、构建、视觉检查、桌面前端同步核验和两项架构检查通过。Typst 0.14.2 和 rpr_fit 分别在隔离环境对两页合成 PDF 成功渲染并重新读取译文。
- 两项 Python 跳过项分别需要原始源清理样本及 Windows 不支持的 SIGALRM。历史 `direct_typst` 分母和 24 段区域核验仍待 Fruncillo 实样。未修改任何用户 AppData 或密钥文件。

## 6. 修订后分批实施计划（Batch 0→4）

| 批次 | 状态/目标 | 主要范围 | 验收门禁 |
| --- | --- | --- | --- |
| **Batch 0** | 已完成统计冻结与合成回放清单；真实样本待补 | 第 2.1 节清单、统计定义、脱敏回放样本 | 核对可用产物、缺失项及复现路径，准备第 7.1 节异常用例 |
| **Batch 1A** | 已完成模型默认值与历史快照契约 | 设置面板、配置同步、Rust `paddle_payload.rs`、Python `paddle_api.py`、任务快照及两端测试 | 六环节一致，旧模型、显式值、旧版缺项、未知版本和新版快照通过请求对照 |
| **Batch 1B** | 已完成双入口重跑与请求契约 | 两张状态卡、controller、jobs-actions、Rust stage_retry 链路 | 八项契约、两种模式、参数摘要及四种幂等场景通过本地 HTTP 验证 |
| **Batch 1C** | 已完成首页、页边水印及重复页眉规则 | 页码映射、relations、公共策略及 continuation | 既有元数据和连续段测试通过，补首块、局部范围、分块、双语封面、竖排正文、重复表头及策略落盘测试 |
| **Batch 2A** | 已完成安全公式号配对与残留诊断输出 | formula_numbers、source_cleanup | 63 项状态核平，既有配对测试通过，定位 p33/p39 并列出五类跳过集合与逐块原因 |
| **Batch 2B** | 检测、独立回填及成对候选诊断已完成；真实倒并自动切分待实样验证 | pdf_text_recovery、column_signals、归一化及投影 | 第 7.1 节矩阵通过，真实异常回放无重复、无丢失、幂等，复验 2A 配对结果。证据缺失则自动切分保持待验 |
| **Batch 3A** | 已完成同粒度单元复核和截断检测 | 单元校验、成员拆分、最终报告和输出核查 | 26 条逐项重判，真实截断仍报警，核实 p21 |
| **Batch 3B** | 已完成链接归一化、题注诊断和示例术语表 | link_relocation、题注检查、术语表资源 | 40 处位置与目标逐项正确，题注与术语表挂载对照通过 |
| **Batch 4** | 已完成空流补偿及诊断计数；样本相关文字剥离修复待诊断后决定 | DeepSeek client、transport、source_cleanup、端到端回归 | 重试预算、受保护文字及多文档双引擎回归通过 |

> **ID 对照提醒**：`block_reader.py` 的标准化 `block_id` 为 4 位序号（如 `p002-b0005`），`json_extractor.py` 的翻译 `item_id` 为 3 位序号（如 `p002-b005`），跨阶段脚本与验收报告须显式映射，避免误读。

---

## 7. 回归样本、最终验收门禁与命令

### 7.1 多文档回归样本（避免只过 Fruncillo）

**Batch 2B 异常回放矩阵**：Batch 0 先准备合成用例，并寻找可回放的真实异常或另行复现。健康样本用于检查误修。对每例比对源区域、恢复前后文本、数学片段、策略、最终译文及二次归一化结果。

| 输入 | 预期结果 |
| --- | --- |
| 前页 A+B，后页空 | 原子恢复为 A、B，各出现一次 |
| 前页 A，后页独立空块 | 仅回填后页 B |
| 边界重复短语，多种切点 | 放弃切分并记录歧义 |
| 跨页含行内公式 | 保留数学结构和数量，切点穿过公式时拒绝 |
| 双栏相似正文 | 禁止跨栏吸收 |
| 文本层顺序混乱 | 保留原块并记录诊断 |
| 扫描件无文本层 | 跳过回填并标记原因 |
| 重复归一化或第二块校验失败 | 重跑幂等，失败时两块均维持提交前状态 |

**多文档矩阵**：逐样本记录版本、引擎、预期、实测、失败原因及未覆盖项。

| 样本类型 | 主要防范风险 |
| --- | --- |
| 普通英文单栏论文 | 健康文档被过度修复 |
| 英文双栏论文 | 跨栏吸收、左右栏公式号误配 |
| 中文学位论文（多页封面/双语摘要/目录） | `front_matter_text` 与重复页眉误判 |
| 中文竖排正文 / 窄栏边注 | 几何水印规则误杀 |
| 公式密集论文 | LaTeX、上下标、编号与源 PDF 公式损坏 |
| 扫描 PDF（无文本层） | 错误回填或虚假清零 |
| MinerU 标准化样本 | 公共后处理导致其他 Provider 回退 |
| 局部 `page_ranges` 任务与旧任务快照 | 首页误判、重跑扩范围、字段兼容 |
| `typst` 与 `rpr_fit` 双引擎 | 同中间表示下的排版与文本层差异 |

### 7.2 Fruncillo 最终验收门禁（区分原始 OCR 与恢复后结果）

- **原始 OCR 与恢复结果分离统计**：记录原始空块与误标数作为上游质量指标；标准化后具有可信文本层的目标正文区域零静默空块。
- **正文完整性**：此前 24 段误丢区域及 p3/p8/p35/p45 全译出，无漏段、无重复段、无跨页错位。
- **前置页与水印/页眉**：内页正文误标前置 `metadata` `== 0`；高置信度 DOI 水印及重复页眉进入翻译或 `continuation` `== 0`（保留原始方向与可读性）。
- **公式与截断校验**：63 项分类合计一致，应编号公式全部正确配对，零误配、零损坏。26 条复核结果可追溯，确认的粒度误报归零，保留真实异常并通过既有截断测试。证据不足项单列待验。
- **字号与排版**：目标正文无异常 `<7.5 pt` 缩字（排除脚注/页眉天然小字号）；检查 p21 `(3.6)` 行距与末句完整性。
- **文本层与链接**：p33、p39 已译正文区域无底层重复英文且受保护原文无误删；40 处 `ﬁgure(s) N` 逐项验证点击区域与跳转目标无误配。
- **重跑与空流**：两张状态卡分别验证当前设置、原快照、缺项推断、显式布尔值、缓存绕过及四种幂等场景。完整空流在预算内最多补偿一次，预算耗尽时零补偿，损坏帧、部分输出和认证失败验证原有分类。

### 7.3 回归检查命令（后续实施阶段执行）

```powershell
# Python 定向测试与架构检查（基线先跑一次记录既有失败）
python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/document_schema
python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/translation
python backend/python-tests/run_python_tests.py backend/scripts/devtools/tests/rendering
python backend/scripts/devtools/check_pipeline_architecture.py
python backend/python-tests/run_python_tests.py

# 前端与桌面端（涉及 frontend/src/** 时必跑）
npm --prefix frontend run typecheck
npm --prefix frontend run test
npm --prefix frontend run build
npm --prefix frontend run visual:check
npm --prefix desktop run sync-frontend
npm --prefix desktop run verify-frontend-sync

# Rust API（涉及 backend/rust_api/src/** 时，须在 PowerShell 执行）
cargo test --manifest-path backend/rust_api/Cargo.toml
python backend/rust_api/scripts/check_architecture.py
```

---

## 8. 仍待补验证项

1. 可选归因实验固定 `merge_tables=false`，对 `restructure_pages` 与 `relevel_titles` 做 2×2 对照。若需评估三项交互，做完整 8 组。保持文档、模型和其他参数一致，单独记录客户端构造、实际发出与可取得的云端收包证据；
2. 核实 24 段历史区域、18 个空块的可回放证据、63 个公式中的未解释状态、26 条告警及 p21 疑似截译。逐块确认 p33、p39 残留与各跳过集合的关系；
3. `ocr.options.paddle_model="PaddleOCR-VL-1.6"` 历史嵌套残留的准确写入来源及 `ocr.language="ch"` 对 VL-1.8 实际请求的影响；
4. 7.1 所列多文档回归集及 `rpr_fit` 在 `false/false/false` 下的对照渲染效果。
