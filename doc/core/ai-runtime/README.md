# RetainPDF AI Runtime（设计文档索引）

**状态：** 扩展架构草案；B1 会话与 B2 压缩已实现。`v5.0.0` 已接入独立 AI 模型、Full URL 与前端手动压缩。当前 API 契约见 [Reader AI API](../api/reader-ai-chat.md)。
**设计日期：** 2026-07-21；**实现核查：** 2026-12-10（`main` `55afe210d`）
**代码现状：** `backend/ai_service` 为无状态薄循环（`RetrievalAgent` + `ToolRegistry`）  
**产品入口：** 阅读器整本问答 → Rust 代理 `POST /api/v1/ai/ask` → retainpdf-ai `:41100`

## 当前产品契约

首页和阅读器通过 Rust `/api/v1/ai/ask` 调用，支持 `llm_api_key`、`llm_base_url`、`llm_url`、`llm_model` 的逐请求覆盖；Full URL 非空时直接使用，显式 Base URL 可清除继承 Full URL。`force_compress=true` 在回答前准备压缩记忆，仍需非空问题。流式返回可含 `compress`，`done` 携带会话与持久化结果。

独立模型配置在「API 设置」，关闭时复用翻译模型；启用后不继承翻译 Key / Full URL。旧 `fetchReaderAiChat` 已废弃。设计页中的目标对象、`/v1/runs` 和后续 Skill / Orchestrator 均应按草案阅读。

---

## 文档

| 文档 | 内容 |
|------|------|
| **[AI_RUNTIME.md](./AI_RUNTIME.md)** | 目标架构：Transport / Session / Orchestrator / Runtime / Skills / Evidence |
| **[SESSION_AND_MEMORY.md](./SESSION_AND_MEMORY.md)** | 多轮会话协议、上下文压缩、API 与数据形状（B 的详细草案） |
| **[SKILLS.md](./SKILLS.md)** | Skill 包格式、与 Tool 的边界、首个 `literature-qa` 示例 |

---

## 一句话目标

> **AI 服务只做编排；Rust 管数据与权限；工具形状与主流 SDK 同构；Skills / Memory / Multi-agent 可插拔挂上，不必推倒重写。**

---

## 与现状的关系

```
现状（已实现）
  POST /v1/ask → Session/Memory → RetrievalAgent + ToolRegistry
              → answer + citations + conversation_id + memory + persisted

目标（可扩展 runtime）
  POST /v1/runs  → Orchestrator
                    ├─ Session/Memory（窗口 + 摘要 + evidence 包）
                    ├─ Skill(s)（literature-qa / …）
                    ├─ Agent loop(s)（检索 / 分析 / 可选 critic）
                    └─ Evidence（锚点、图、可跳转引用）
```

迁移策略：默认 skill 仍是今天的整本检索问答；新能力以 skill/tool 增加，**不先绑死** LangGraph/Crew 等重框架。

---

## 实施顺序（建议）

1. **文档冻结接口** ✅（C + B 草案）  
2. **Session 贯通（B1）** ✅ auto-create + 前端粘性 + done 回传  
3. **Memory 压缩（B2）** ✅ 窗口 + extractive 摘要 + SSE `compress`  
4. Skill 加载器 + 收口 `literature-qa`  
5. Orchestrator + 第二 agent（可选）  

每步都应可单独合并、可回滚，不阻断现有 `/v1/ask`。
