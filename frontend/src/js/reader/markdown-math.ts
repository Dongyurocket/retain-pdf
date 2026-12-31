// Markdown 公式：在 marked 之前抽出 $...$ / $$...$$，渲染后再用 MathJax 转 SVG。
// 若不保护，marked 会把 a_b 当成强调，公式整段被拆坏。

export type MarkdownMathSlot = {
  token: string;
  tex: string;
  display: boolean;
};

export type ExtractMarkdownMathResult = {
  text: string;
  slots: MarkdownMathSlot[];
};

type MathJaxEngine = {
  convert(tex: string, display: boolean): string;
};

const TOKEN_PREFIX = "\uE000RP_MATH_";
const TOKEN_SUFFIX = "\uE001";
const CODE_TOKEN_PREFIX = "\uE000RP_CODE_";
const CODE_TOKEN_SUFFIX = "\uE001";

let enginePromise: Promise<MathJaxEngine> | null = null;

function escapeHtml(value: string): string {
  return `${value}`
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function makeToken(index: number): string {
  return `${TOKEN_PREFIX}${index}${TOKEN_SUFFIX}`;
}

function makeCodeToken(index: number): string {
  return `${CODE_TOKEN_PREFIX}${index}${CODE_TOKEN_SUFFIX}`;
}

function isEscapedAt(text: string, index: number): boolean {
  let backslashes = 0;
  for (let pos = index - 1; pos >= 0 && text[pos] === "\\"; pos -= 1) {
    backslashes += 1;
  }
  return backslashes % 2 === 1;
}

/**
 * 先保护围栏代码块（``` / ~~~）与行内代码（`...`），避免代码中的 $x$ / $$...$$ 被误抽为公式。
 */
function protectMarkdownCode(source: string): { text: string; codeSlots: Array<{ token: string; raw: string }> } {
  const codeSlots: Array<{ token: string; raw: string }> = [];
  const pushCode = (raw: string): string => {
    const token = makeCodeToken(codeSlots.length);
    codeSlots.push({ token, raw });
    return token;
  };

  let out = "";
  let i = 0;
  const len = source.length;

  while (i < len) {
    const atLineStart = i === 0 || source[i - 1] === "\n";
    if (atLineStart) {
      const fenceMatch = source.slice(i).match(/^[ \t]{0,3}(`{3,}|~{3,})[^\n]*/);
      if (fenceMatch) {
        const fenceChars = fenceMatch[1];
        const fenceChar = fenceChars[0];
        const fenceLen = fenceChars.length;
        const closeRe = new RegExp(`\\n[ \\t]{0,3}${fenceChar}{${fenceLen},}[ \\t]*(?=\\r?\\n|$)`);
        const rest = source.slice(i + fenceMatch[0].length);
        const closeMatch = closeRe.exec(rest);
        const endIndex = closeMatch
          ? i + fenceMatch[0].length + closeMatch.index + closeMatch[0].length
          : len;
        out += pushCode(source.slice(i, endIndex));
        i = endIndex;
        continue;
      }
    }

    if (source[i] === "`" && !isEscapedAt(source, i)) {
      let tickEnd = i;
      while (tickEnd < len && source[tickEnd] === "`") {
        tickEnd += 1;
      }
      const tickCount = tickEnd - i;
      const closingNeedle = "`".repeat(tickCount);
      let searchPos = tickEnd;
      let matchPos = -1;
      while (searchPos < len) {
        const idx = source.indexOf(closingNeedle, searchPos);
        if (idx === -1) break;
        const beforeIsTick = idx > 0 && source[idx - 1] === "`";
        const afterIsTick = idx + tickCount < len && source[idx + tickCount] === "`";
        if (!beforeIsTick && !afterIsTick) {
          matchPos = idx;
          break;
        }
        searchPos = idx + 1;
      }
      if (matchPos !== -1) {
        const endIndex = matchPos + tickCount;
        out += pushCode(source.slice(i, endIndex));
        i = endIndex;
        continue;
      }
      out += source.slice(i, tickEnd);
      i = tickEnd;
      continue;
    }

    out += source[i];
    i += 1;
  }

  return { text: out, codeSlots };
}

function restoreMarkdownCode(text: string, codeSlots: Array<{ token: string; raw: string }>): string {
  let out = text;
  for (let i = codeSlots.length - 1; i >= 0; i -= 1) {
    out = out.split(codeSlots[i].token).join(codeSlots[i].raw);
  }
  return out;
}

/**
 * 抽出 LaTeX 片段并换成占位符，避免 marked 破坏下标/命令。
 * 1) 先保护围栏代码块与行内代码；
 * 2) 单遍扫描提取 $$...$$、\[...\]、\(...\) 与行内 $...$；
 *    - 防止 $5 and $7 等金额被误判为公式（闭合 $ 后不可紧跟数字；非 OCR 两侧留空时闭合 $ 前不可为空白）；
 *    - 支持相邻行内公式 $a$$b$；
 * 3) 还原被保护的代码块/行内代码。
 */
export function extractMarkdownMath(source: string): ExtractMarkdownMathResult {
  const slots: MarkdownMathSlot[] = [];
  const rawSource = `${source ?? ""}`;
  const { text: protectedText, codeSlots } = protectMarkdownCode(rawSource);

  const push = (rawTex: string, display: boolean): string => {
    const tex = `${rawTex ?? ""}`.trim();
    if (!tex) {
      return display ? `$$${rawTex}$$` : `$${rawTex}$`;
    }
    const token = makeToken(slots.length);
    slots.push({ token, tex, display });
    return token;
  };

  let out = "";
  let i = 0;
  const len = protectedText.length;

  while (i < len) {
    const ch = protectedText[i];

    // 转义序列与 \[...\] / \(...\)
    if (ch === "\\" && i + 1 < len) {
      const next = protectedText[i + 1];
      if (next === "[" && !isEscapedAt(protectedText, i)) {
        let end = i + 2;
        let found = -1;
        while (end < len - 1) {
          if (protectedText[end] === "\\" && protectedText[end + 1] === "]" && !isEscapedAt(protectedText, end)) {
            found = end;
            break;
          }
          end += 1;
        }
        if (found !== -1) {
          const inner = protectedText.slice(i + 2, found);
          out += inner.trim() ? push(inner, true) : protectedText.slice(i, found + 2);
          i = found + 2;
          continue;
        }
      } else if (next === "(" && !isEscapedAt(protectedText, i)) {
        let end = i + 2;
        let found = -1;
        while (end < len - 1) {
          if (protectedText[end] === "\\" && protectedText[end + 1] === ")" && !isEscapedAt(protectedText, end)) {
            found = end;
            break;
          }
          end += 1;
        }
        if (found !== -1) {
          const inner = protectedText.slice(i + 2, found);
          out += inner.trim() ? push(inner, false) : protectedText.slice(i, found + 2);
          i = found + 2;
          continue;
        }
      } else if (next === "$" || next === "\\") {
        out += protectedText.slice(i, i + 2);
        i += 2;
        continue;
      }
    }

    // 块级 $$...$$
    if (ch === "$" && protectedText[i + 1] === "$" && !isEscapedAt(protectedText, i)) {
      let end = i + 2;
      let found = -1;
      while (end < len - 1) {
        if (protectedText[end] === "$" && protectedText[end + 1] === "$" && !isEscapedAt(protectedText, end)) {
          found = end;
          break;
        }
        end += 1;
      }
      if (found !== -1) {
        const inner = protectedText.slice(i + 2, found);
        out += inner.trim() ? push(inner, true) : protectedText.slice(i, found + 2);
        i = found + 2;
        continue;
      }
      out += "$$";
      i += 2;
      continue;
    }

    // 行内 $...$（单行；允许相邻 $a$$b$；过滤 $5 and $7 金额误匹配）
    if (ch === "$" && protectedText[i + 1] !== "$" && !isEscapedAt(protectedText, i)) {
      const openHasSpace = i + 1 < len && /[ \t]/.test(protectedText[i + 1]);
      let end = i + 1;
      let found = -1;
      while (end < len) {
        const c = protectedText[end];
        if (c === "\n" || c === "\r") {
          break;
        }
        if (c === "\\" && end + 1 < len) {
          end += 2;
          continue;
        }
        if (c === "$") {
          const nextAfterClose = end + 1 < len ? protectedText[end + 1] : "";
          const prevBeforeClose = protectedText[end - 1];
          // 闭合 $ 后紧跟数字属于金额（如 $5 and $7），不是公式结束
          if (/[0-9]/.test(nextAfterClose)) {
            break;
          }
          // 若起始 $ 后无空格，则闭合 $ 前也不可为空格（防 "$5 or $x$" 误吞金额；保留 OCR 两侧留空 "$ x $"）
          const closeHasSpace = /[ \t]/.test(prevBeforeClose);
          if (closeHasSpace && !openHasSpace) {
            break;
          }
          const candidate = protectedText.slice(i + 1, end);
          if (candidate.trim()) {
            found = end;
          }
          break;
        }
        end += 1;
      }
      if (found !== -1) {
        out += push(protectedText.slice(i + 1, found), false);
        i = found + 1;
        continue;
      }
    }

    out += ch;
    i += 1;
  }

  return { text: restoreMarkdownCode(out, codeSlots), slots };
}

function loadMathJaxEngine(): Promise<MathJaxEngine> {
  if (!enginePromise) {
    enginePromise = (async () => {
      const [
        { mathjax },
        { TeX },
        { SVG },
        { liteAdaptor },
        { RegisterHTMLHandler },
        { AllPackages },
      ] = await Promise.all([
        import("mathjax-full/js/mathjax.js"),
        import("mathjax-full/js/input/tex.js"),
        import("mathjax-full/js/output/svg.js"),
        import("mathjax-full/js/adaptors/liteAdaptor.js"),
        import("mathjax-full/js/handlers/html.js"),
        import("mathjax-full/js/input/tex/AllPackages.js"),
      ]);

      const adaptor = liteAdaptor();
      RegisterHTMLHandler(adaptor);
      const document = mathjax.document("", {
        InputJax: new TeX({
          packages: AllPackages,
        }),
        OutputJax: new SVG({ fontCache: "none" }),
      });

      return {
        convert(tex: string, display: boolean): string {
          const node = document.convert(tex, { display });
          const html = adaptor.outerHTML(node);
          // 完全失败（无 SVG）才抛，交给外层回退；含 merror 的 SVG 仍展示
          if (!/<svg[\s>]/i.test(html)) {
            throw new Error("mathjax produced no svg");
          }
          return html;
        },
      };
    })().catch((error) => {
      enginePromise = null;
      throw error;
    });
  }
  return enginePromise;
}

export function renderMathFallbackHtml(tex: string, display: boolean): string {
  const body = `<code class="reader-md-math-error" title="公式渲染失败">${escapeHtml(tex)}</code>`;
  if (display) {
    return `<div class="reader-md-math reader-md-math-display reader-md-math-failed">${body}</div>`;
  }
  return `<span class="reader-md-math reader-md-math-inline reader-md-math-failed">${body}</span>`;
}

export function wrapMathSvgHtml(svgHtml: string, display: boolean): string {
  const cls = display
    ? "reader-md-math reader-md-math-display"
    : "reader-md-math reader-md-math-inline";
  const tag = display ? "div" : "span";
  return `<${tag} class="${cls}">${svgHtml}</${tag}>`;
}

/** 将 HTML 中的占位符替换为 MathJax SVG（失败则回退为代码片段）。 */
export async function materializeMarkdownMathHtml(
  html: string,
  slots: MarkdownMathSlot[],
): Promise<string> {
  if (!slots.length) {
    return html;
  }

  let engine: MathJaxEngine | null = null;
  try {
    engine = await loadMathJaxEngine();
  } catch {
    engine = null;
  }

  let out = `${html ?? ""}`;
  for (const slot of slots) {
    let replacement: string;
    if (engine) {
      try {
        replacement = wrapMathSvgHtml(engine.convert(slot.tex, slot.display), slot.display);
      } catch {
        replacement = renderMathFallbackHtml(slot.tex, slot.display);
      }
    } else {
      replacement = renderMathFallbackHtml(slot.tex, slot.display);
    }
    out = out.split(slot.token).join(replacement);
  }
  return out;
}

/** 完整管线：保护公式 → marked.parse → 还原 SVG。 */
export async function parseMarkdownWithMath(
  markdown: string,
  parseMarkdown: (src: string) => string,
): Promise<string> {
  const { text, slots } = extractMarkdownMath(markdown);
  const html = parseMarkdown(text);
  return materializeMarkdownMathHtml(html, slots);
}
