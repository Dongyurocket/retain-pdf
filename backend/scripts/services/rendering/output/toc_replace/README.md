# TOC in-place replacement

This optional renderer replaces only normalized `toc_entry` title glyphs. It
uses the original PDF text layer for character positions and baselines, tests
the planned redactions on a page copy, draws visible Chinese glyph outlines
from the bundled Source Han Serif SC regular font, and retains a hidden Unicode
text layer for search and copy.

Set `RETAIN_TOC_MODE=replace` in both normalization/translation and rendering
workers to enable the split-entry workflow. The default is `reflow`, preserving
the fork's existing `stream_engine` dot-leader cleanup path and legacy TOC
overlay behavior. Entries that are scanned, unmatched, unsafe, or cannot fit
remain available to normal rendering. A scanned entry with
`toc_entry_text_layer = "none"` uses its OCR title-line boxes and sampled page
background; other text on the line, chapter numbers, dot leaders, and page
labels remain protected.

`plan.py` plans and checks title replacements. `page_ops.py` performs the
targeted redaction and residual checks. `apply.py` overlays the accepted title
text after the regular page render and returns diagnostics for
`render_diagnostics["toc_replace"]`.

The package deliberately has no symbol-table implementation. Batch 3C-2 can
extend the shared planning and page-operation seams with `symbol_entry`.
