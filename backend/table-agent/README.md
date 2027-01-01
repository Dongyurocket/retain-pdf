# retainpdf-table-agent

A bounded, per-table translation loop with standard-library validation for numeric values, superscripts/subscripts, real translation, and consistency between repeated cells. Incomplete or invalid results keep the source table intact.

The repository carries two import packages:

- `retainpdf_table_agent` is the pure-stdlib core. Its project dependencies are empty. Call `translate_table(model, chat_fn=..., memory=..., context=...)`; the caller supplies the model function.
- `retainpdf_table_agent_engine` adapts calls to `services.translation.llm.providers.deepseek.client.request_chat_content` and provides optional PyMuPDF screenshot helpers. It has no separately installed translation-package dependency.

The book workflow enables the adapter only with `translation.options.tables = "agent"`. The default is `off`. The local stage reads a supplied `table_model` or an HTML `<table>` already present in a normalized table block and writes `tables.v1.json` under the translation output directory. Blocks without usable cell structure, invalid model output, and request errors retain their original table content. The current local schema does not provide the OCR-grid rebuild callback needed by the core's optional `fix_structure` API, so that API remains available to callers that can supply a `StructureSource`.

The core prompt and structure-fixing APIs are in `retainpdf_table_agent/prompts/` and `retainpdf_table_agent/structure.py`. The JSON parser is kept in parity with this repository's `services.translation.llm.shared.response_parsing.extract_json_text`; `tests/test_engine_wiring.py` checks that contract.

Run the package tests from the repository root without installing an editable package:

```powershell
python -m pytest backend/table-agent/tests -q
```
