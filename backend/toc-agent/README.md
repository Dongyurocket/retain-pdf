# retainpdf-toc-agent

A standard-library core for translating a book's table-of-contents entries, matching repeated headings, and translating symbol-table descriptions with per-entry validation.

The repository carries two import packages:

- `retainpdf_toc_agent` contains TOC matching, symbol translation, context reasoning, prompts, and validation. Its project dependencies are empty.
- `retainpdf_toc_agent_engine` adapts model requests to `services.translation.llm.providers.deepseek.client.request_chat_content`, caches results, and uses the local `services.document_schema.toc_pages` and `symbol_pages` contracts.

The classic workflow remains the default. Opt in with `translation.options.toc = "agent"`. The stage runs before normal translation, records successful TOC and symbol translations as fixed payload values, and adds translated symbol descriptions to the book's term context. User glossary entries take precedence. A TOC, symbol, or model failure is logged and leaves the corresponding blocks to normal translation.

The repository's `RETAIN_TOC_MODE=reflow` default is preserved. When the TOC agent is enabled, context analysis is separately opt-in through `translation.options.toc_context` (`off`, `rules`, or `model`), or `RETAINPDF_TOC_CONTEXT` when the option is absent. It defaults to `off`. Context analysis uses the repository's `services.document_schema.toc_pages` helpers. Scanned-page OCR is optional and uses the local hashed RapidOCR loader; if its runtime or bundled models are unavailable, scanned pages are skipped gracefully.

Results are cached as `toc-agent.v1.json`, `symbol-agent.v1.json`, and, when context analysis is enabled, `toc-context.v1.json` in the translation output directory. Model calls can be injected with `chat_fn` in tests.

Run the package tests from the repository root without installing an editable package:

```powershell
python -m pytest backend/toc-agent/tests -q
```
