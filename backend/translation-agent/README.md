# retainpdf-translation-agent

This package contains the opt-in translation agent ported from upstream commit `f358e6061`.

- `retainpdf_translation_agent` is a pure Python standard-library package. It provides page and section translation, checks, review, rewrite, document memory, and resumable orchestration. Model access is injected through a transport; the core does not import `requests`, `services.*`, or other third-party packages.
- `retainpdf_translation_agent_engine` adapts the core to this repository's `backend/scripts/services.translation` workflow. The integration is loaded lazily only when `translation.options.engine` is set to `"agent"`.

The default engine remains `classic`. The opt-in engine writes ordinary local translation page payloads and agent run state under the translation output directory. `translation.options.agent_structure` can select `"page"` or `"section"`; otherwise `RETAIN_AGENT_STRUCTURE=page` selects page mode and the default is section mode. `translation.options.read_first` and `translation.options.review` can disable those agent steps; both default to enabled. Agent request cache lifetime is controlled by `RETAIN_AGENT_REQUEST_CACHE_TTL_DAYS` (default 90; zero disables pruning).

Run the pure-core tests from the repository root without installing an editable package:

```powershell
python -m pytest backend/translation-agent/tests -q
```

The tests use injected fake transports and do not make network requests.
