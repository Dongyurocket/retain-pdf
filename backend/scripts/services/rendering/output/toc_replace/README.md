# TOC and symbol-table in-place replacement

This renderer replaces normalized `toc_entry` title glyphs and
`symbol_entry` description glyphs in the source PDF. It uses the original PDF
text layer for character positions and baselines, tests planned redactions on a
page copy, draws visible Chinese glyph outlines from the bundled Source Han
Serif SC regular font, and retains a hidden Unicode text layer for search and
copy.

Set `RETAIN_TOC_MODE=replace` in both normalization/translation and rendering
workers to enable in-place TOC replacement. The default remains `reflow`,
preserving the fork's existing `stream_engine` dot-leader cleanup path and
legacy TOC overlay behavior.

Symbol-table replacement is independent of `RETAIN_TOC_MODE` and is enabled by
default. Set `RETAIN_SYMBOL_REPLACE=0` to disable it and use normal overlay
rendering for symbol descriptions. Replacement changes only the description
spans recorded by normalization; symbols, separators, inline formulas, units,
and the gap before a unit remain in the source PDF. Symbol replacement requires
source text-layer geometry. Entries that are unmatched, unsafe, or cannot fit
remain available to normal rendering. A scanned TOC entry with
`toc_entry_text_layer = "none"` uses its OCR title-line boxes and sampled page
background; other text on the line, chapter numbers, dot leaders, and page
labels remain protected.

`plan.py` plans and checks both entry roles. `page_ops.py` performs targeted
redaction and residual checks. `apply.py` overlays accepted replacement text
after the regular page render. TOC results are recorded in
`render_diagnostics["toc_replace"]`; symbol results are recorded separately
in `render_diagnostics["symbol_replace"]`.
