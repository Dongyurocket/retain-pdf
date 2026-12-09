# 前端对接说明:图书馆数据层 API

> 当前契约按 `v5.0.0` / `main` `55afe210d` 核查；图书馆数据层最初引入于 `9b22e26`。
>
> 现有 `/api/v1/library/books` 接口**原样保留**,图书馆页面可以按节奏迁移,不迁移也不会坏。
> 所有新接口和现有接口一样走 `X-API-Key` 认证；普通 JSON 响应使用 `{code, message, data}` 包装，文件与 SSE 流除外。

## 核心概念(前端需要理解的唯一模型变化)

- **document = 一篇 PDF 的稳定身份**(按文件内容 sha256 去重):同一篇 PDF 不管上传几次、
  翻译几次,都是同一个 `document_id`。job 变成了文档名下的"处理记录"。
- **锚点**:收藏和搜索命中都带 `(document_id, job_id, page_idx, block_id)` 四元组,
  `job_id + page + block` 就是阅读器现有的定位坐标,可以直接跳转到原位。

## 接口清单

### 1. 文档列表 / 详情 / 编辑

```
GET  /api/v1/documents?limit=50&offset=0&reading_status=reading&tag=化学&collection_id=xxx
GET  /api/v1/documents?job_id=xxx          ← 任意 job_id(含历史 run)直查所属文档,勿再扫列表反查 active_job_id
     → data.documents[]: { document_id, title, source_filename, page_count, bytes,
                           active_job_id, reading_status, tags[], added_at,
                           last_opened_at, updated_at, authors_json, year, doi }

GET  /api/v1/documents/:document_id

PATCH /api/v1/documents/:document_id
     body: { title?, reading_status?, tags? }
```

- `reading_status` 只接受 `unread | reading | done`,其他值返回 400;
- `tags` 是**整体替换**语义(传 `[]` 即清空);
- `active_job_id` 是该文档当前生效的处理 run——**打开阅读器就用它**;
- 列表按 `added_at` 倒序,`limit` 上限 500。

### 2. 收藏

```
POST /api/v1/favorites
     body: {
       page_idx, block_id, quote_text,                      ← 必填
       document_id?, job_id?,                               ← 二选一至少给一个
       char_start?, char_end?, kind?,
       translated_quote_text?, note?
     }
     → data: FavoriteRecord(含生成的 favorite_id、解析出的 document_id 和实际锚定的 job_id)

GET  /api/v1/favorites?document_id=xxx
     → data.favorites[](按页码排序;不传参数 = 全部收藏,按时间倒序)

PATCH /api/v1/favorites/:favorite_id
     body: { note }                          ← 原子更新笔记,favorite_id 不变
DELETE /api/v1/favorites/:favorite_id
```

- **只给 `job_id`(含历史 run)时后端自动解析所属文档并锚定该 run 的块空间**——
  阅读器里收藏直接传当前 job_id 即可,打开历史 job 也能正确入库;
- 只给 `document_id` 时锚定其 `active_job_id`；source-only 文档尚无 job 时也可保存，job 锚点为空，文档与页码可用于定位。
- `quote_text` 是引文快照,必填(选中的原文文本);`translated_quote_text` 建议一起传——
  锚点将来失效时快照保证内容不丢;
- `page_idx` 为零基页码；无法匹配 block 时可传空 `block_id`，保留页码与选区快照。
- `PATCH` 只更新 `note`；传空字符串清空备注，保留引文、锚点与收藏 ID。首页和阅读器均已接入创建 / 查询 / 编辑 / 删除闭环，本地批注独立保存。
- `kind`: `sentence | data | figure`,默认 `sentence`;
- `char_start / char_end` 是块内选区(可选,不传表示整块)。

### 3. 全文检索(中英文都可)

```
GET /api/v1/search?q=光学光谱&limit=20
    → data.hits[]: { document_id, job_id, page_idx, block_id,
                     source_snippet, translated_snippet }
```

- snippet 里命中词用 `[` `]` 包裹,前端可替换成高亮标签;
- 任意长度的 `q` 都能查(≥3 字符走 FTS5 全文索引,更短自动回退模糊匹配);
- `limit` 上限 100。

### 4. AI 问答(agentic 检索,带可跳转引用)

> 前端只访问 Rust API 这一个入口:`/api/v1/ai/ask` 是到 retainpdf-ai 服务的
> 反向代理,认证仍是同一个 X-API-Key,无需任何新配置。

```
POST /api/v1/ai/ask
     body: { question: string, document_id?: string, job_id?: string, stream?: boolean,
             conversation_id?: string,             ← 多轮对话,见第 6 节
             llm_api_key?: string, llm_base_url?: string, llm_url?: string, llm_model?: string,
             force_compress?: boolean }
```

- `job_id`(含历史 run)可替代 `document_id`:服务端解析所属文档后限定检索范围;
- `llm_*` 按请求覆盖服务端启动配置；`llm_url` 为 Full URL，非空时直接使用；显式传 Base URL 且 Full URL 为空时，清除该请求继承的服务端 Full URL。缺少有效 Key 返回 400。
- 设置中心支持独立 AI 模型，关闭时复用翻译配置；启用后独立 Key / Full URL 不继承翻译值。
- `force_compress=true` 在本轮回答前尝试压缩会话历史，仍需非空问题；首页与阅读器均有「压缩历史记忆」入口。详见 [Reader AI API](../api/reader-ai-chat.md)。
- 旧 `/jobs/{job_id}/reader/ai/chat` 保留兼容，前端 `fetchReaderAiChat` 已废弃且无生产消费者。

**非流式**(`stream` 缺省 false):等待完整回答(agent 多轮检索,通常 10-30 秒)
```json
{ "code": 0, "data": {
    "answer": "…回答文本,事实句带 [n] 引用标注…",
    "citations": [ { "ref": 1, "document_id": "…", "job_id": "…",
                     "page_idx": 3, "block_id": "p004-b0002", "snippet": "…" } ],
    "tool_trace": [ { "round": 1, "tool": "search_fulltext", "arguments": {…} } ],
    "rounds": 4
} }
```

**流式**(`stream: true`):SSE(`text/event-stream`),每行 `data: {json}`,事件类型:

| type | 字段 | 说明 |
|---|---|---|
| `tool` | round, tool, arguments | agent 每次调用工具时实时推送——渲染成"正在检索:xxx"的过程提示 |
| `answer_delta` | text | 最终回答的逐 token 增量,边到边渲染 |
| `compress` | policy, window_turns, dropped_turns, summary_chars, kept_evidence | 产生历史摘要时返回的压缩信息 |
| `done` | answer, citations, tool_trace, rounds, conversation_id, memory, persisted | 最终结果；`persisted=false` 表示历史回写失败 |
| `error` | message | 失败 |

前端渲染要点:
- 回答文本里的 `[n]` 对应 `citations[].ref`,渲染成可点击引用;点击用
  `job_id + page_idx + block_id` 跳阅读器——**与收藏跳转是同一套锚点逻辑**;
- `document_id` 传入时限定单文档问答(阅读器内的"问这篇文档"),不传则全库检索;
- 过程事件建议展示 `tool` 的语义化文案:`search_fulltext`→"全文检索"、
  `read_blocks`→"阅读原文上下文"、`list_documents`→"浏览图书馆"、
  `search_favorites`→"查找收藏";
- AI 服务未启动时反代返回 502,提示"AI 服务未运行"。


### 5. 资产(收藏截图等图片附件)

```
POST /api/v1/assets                    ← multipart,字段名 file(png/jpeg/webp,≤20MB)
     → data: { asset_id, mime, bytes, created_at }
GET  /api/v1/assets/:asset_id          ← 文件本体;内容寻址,响应带 immutable 缓存头,可放心 <img src>
```

- `asset_id` = 文件 sha256:同一张图重复上传自动归并,拿到相同 id;
- **图片收藏流程**:canvas 导出 PNG → POST assets 拿 asset_id → POST favorites 时带
  `asset_id`(建议 `kind: "figure"`)和 `rect_json`(剪裁矩形几何原样存,换设备可还原);
- favorites 记录现在返回 `asset_id` / `rect_json` 字段,空串 = 纯文字收藏。

### 6. AI 问答会话(历史存储 + 多轮对话)

```
POST   /api/v1/ai/conversations                      body: { title?, document_id? }
GET    /api/v1/ai/conversations?limit=50&offset=0    → data.conversations[](含 message_count,按更新倒序)
GET    /api/v1/ai/conversations/:id                  → 会话字段 + messages[](seq 正序)
DELETE /api/v1/ai/conversations/:id                  级联删消息
POST   /api/v1/ai/conversations/:id/messages         body: { role, content, citations_json?, tool_trace_json?, model? }
```

- **前端接多轮对话只需一步**:先建会话拿 `conversation_id`,之后每次 `/api/v1/ai/ask`
  带上它——服务端自动注入既往轮次做上下文、回答完成后自动把 user/assistant 两条
  写进历史(**前端不需要调 messages 接口**,那是 AI 服务回写用的);
- 消息里的 `citations_json` 是锚点快照数组(结构同 ask 返回的 citations),渲染历史
  时同样可点击跳转;
- **软锚点语义**:问答引用不阻止 job 删除(与收藏的 409 保护不同),job 删除后跳转
  失效但 snippet 文字仍在——渲染时跳转失败请优雅降级为仅展示文字;
- 服务端自动创建会话时，标题取首问并截断为 48 字符；前端主动创建时可自定 `title`。

### 7. 分类(合集):建文件夹给 PDF 分组

> `collections`/`collection_documents` 表随图书馆数据层一起建好,一直没接
> 路由;现在补上。v1 只做扁平文件夹(不支持嵌套,`parent_id` 传了也接受,
> 但前端目前不需要用)。

```
POST   /api/v1/collections                body: { name, parent_id? }
GET    /api/v1/collections                → data.collections[](按 sort_order 排序,含 document_count)
PATCH  /api/v1/collections/:id             body: { name?, sort_order? }
DELETE /api/v1/collections/:id             ← 只删文件夹本身,文档不受影响

POST   /api/v1/collections/:id/documents              body: { document_ids: [...] }
DELETE /api/v1/collections/:id/documents/:document_id
```

- 加入不存在的 `document_id` 返回 404;重复加入同一文档幂等(不报错、不重复计数);
- 查看某个文件夹里有哪些文档:`GET /api/v1/documents?collection_id=xxx`(见第 1 节),
  拿到的每条记录里的 `active_job_id` 就是该文档当前可打开的处理记录;
- 如果前端仍在用旧世界的 `/api/v1/library/books` 渲染卡片(而不是 `/api/v1/documents`
  投影),把上一步拿到的 `active_job_id` 集合拼进新加的 `job_ids` 参数
  (逗号分隔,见下方对 `/api/v1/library/books` 的说明),就能拿到与首页图书馆
  卡片同构的数据,不用另外做一套"文件夹详情卡片"渲染。

### `/api/v1/library/books` 新增可选参数:`job_ids`

```
GET /api/v1/library/books?job_ids=job-a,job-b,job-c
```

- 逗号分隔的 job_id 白名单,只返回命中的记录,形状与不传该参数时完全一致;
- 不传就是现状(分页 `limit`/`offset`),这是纯增量参数,不影响任何现有调用方;
- 传了 `job_ids` 时不做分页截断——语义是"精确给我这几个 job",不是"翻到第几页"。

## 两个必须处理的边界

1. **删除保护**:删除书籍(`DELETE /api/v1/library/books/:job_id`)时,如果该 job 被收藏
   引用,后端返回 **409**,message 里有引用数量——前端要把这个错误呈现为
   "该文档有 N 条收藏,请先删除收藏",而不是通用报错。
2. **重复上传**:同一 PDF 再次上传不会产生新文档(documents 列表数量不变),
   前端不要假设"上传成功 = 列表多一条"。

## 建议的迁移路径(不强制)

1. **第一步只做增量**:阅读器里加"选中 → 收藏"和收藏侧栏(纯新增,不动现有页面)。
   收藏跳转:用锚点里的 `job_id + page_idx + block_id` 复用现有阅读器定位。
2. **第二步**再把图书馆主页从 `/api/v1/library/books` 投影切到 `/api/v1/documents`,
   拿到标签 / 阅读状态 / 合集能力。

## 附:字段速查

| 字段 | 说明 |
|---|---|
| `document_id` | 文件内容 sha256(hex),稳定不变 |
| `active_job_id` | 当前生效的处理 run,阅读器入口 |
| `job_id`(收藏/命中里) | 锚点所在的块空间版本 |
| `block_id` | `document.v1.json` 的块 ID,如 `p001-b0002` |
| `page_idx` | 0 起始页码 |
| `reading_status` | `unread` / `reading` / `done` |
| `kind`(收藏) | `sentence` / `data` / `figure` |
