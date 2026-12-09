/** Canonical UI defaults; persisted overrides may also use the API's snake_case. */
export const RENDER_DEFAULTS = {
  engine: "typst", renderMode: "auto", sourceCleanupStrategy: "pikepdf_text_strip",
  typstFontFamily: "Source Han Serif SC", fontUnifyMode: "role_min",
  bodyFontSizeFactor: 0.95, bodyLeadingFactor: 1.08, pdfCompressDpi: 0,
  compileWorkers: 0, tocMode: "reflow", symbolReplace: true, rprFontWeight: 300,
  innerBboxShrinkX: 0, innerBboxShrinkY: 0, innerBboxDenseShrinkX: 0, innerBboxDenseShrinkY: 0,
};

export const RENDER_FIELD_ALIASES = {
  engine: "engine", renderMode: "render_mode", sourceCleanupStrategy: "source_cleanup_strategy",
  typstFontFamily: "typst_font_family", fontUnifyMode: "font_unify_mode",
  bodyFontSizeFactor: "body_font_size_factor", bodyLeadingFactor: "body_leading_factor",
  pdfCompressDpi: "pdf_compress_dpi", compileWorkers: "compile_workers",
  tocMode: "toc_mode", symbolReplace: "symbol_replace", rprFontWeight: "rpr_font_weight",
  innerBboxShrinkX: "inner_bbox_shrink_x", innerBboxShrinkY: "inner_bbox_shrink_y",
  innerBboxDenseShrinkX: "inner_bbox_dense_shrink_x", innerBboxDenseShrinkY: "inner_bbox_dense_shrink_y",
};

const CHOICES = {
  engine: ["typst", "rpr_fit"], renderMode: ["auto", "overlay", "typst", "typst_visual", "dual"],
  sourceCleanupStrategy: ["pikepdf_text_strip", "typst_fill", "bbox_text_strip", "legacy", "redact_restore_formulas"], fontUnifyMode: ["role_min", "off"],
  tocMode: ["reflow", "replace"], rprFontWeight: [300, 400],
};

export function normalizeRenderConfig(value: unknown = {}, withDefaults = false): Record<string, any> {
  const source = value && typeof value === "object" && !Array.isArray(value) ? value : {};
  const result: Record<string, any> = withDefaults ? { ...RENDER_DEFAULTS } : {};
  const filename = source["translatedPdfName"] ?? source["translated_pdf_name"];
  if (typeof filename === "string") result.translatedPdfName = filename;
  for (const [key, alias] of Object.entries(RENDER_FIELD_ALIASES)) {
    let raw = source[key] ?? source[alias];
    if (raw === undefined || raw === null || raw === "") continue;
    if (key === "engine" && raw === "rpr") raw = "rpr_fit";
    if (key in CHOICES) {
      if (CHOICES[key].includes(raw)) result[key] = raw;
    } else if (key === "symbolReplace") {
      if (typeof raw === "boolean") result[key] = raw;
    } else if (key === "typstFontFamily") {
      if (typeof raw === "string" && raw.trim()) result[key] = raw.trim();
    } else {
      const number = Number(raw);
      const positive = key === "bodyFontSizeFactor" || key === "bodyLeadingFactor";
      if (Number.isFinite(number) && (positive ? number > 0 : number >= 0)) {
        result[key] = key === "compileWorkers" || key === "pdfCompressDpi" ? Math.floor(number) : number;
      }
    }
  }
  return result;
}

export const TRANSLATION_OPTIONS_DEFAULTS = {
  engine: "classic", agent_structure: "section", read_first: true, review: true,
  tables: "off", toc: "off", toc_context: "off", repair_profile: "fast",
};

export function normalizeTranslationOptions(value: unknown = {}): Record<string, unknown> {
  const source = value && typeof value === "object" && !Array.isArray(value) ? value : {};
  // Preserve provider extensions and forward-compatible options.
  const result = { ...source };
  const choices = {
    engine: ["classic", "agent"], agent_structure: ["section", "page"],
    tables: ["off", "agent"], toc: ["off", "agent"], toc_context: ["off", "rules", "model"],
    repair_profile: ["fast", "quality"],
  };
  for (const [key, allowed] of Object.entries(choices)) {
    if (key in result && !allowed.includes(result[key])) delete result[key];
  }
  for (const key of ["read_first", "review"]) {
    if (key in result && typeof result[key] !== "boolean"
      && !(key === "review" && ["off", "split", "rewrite", "tickets"].includes(result[key]))) delete result[key];
  }
  return result;
}
