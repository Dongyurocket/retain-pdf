import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, writeFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";

// CSS 字面色值棘轮门禁。
//
// 目标状态:src/styles 里除 themes/(皮肤真值)外,不出现任何字面色值
// (hex / rgb / rgba / hsl / 声明值里的 white|black / @apply 里的 *-white|*-black),
// 全部走语义变量 var(--ink|--paper|--surface|--shadow-color|…) 或 color-mix 派生——
// 否则装饰主题/深色皮肤下这些颜色不跟随换肤。
// baseline: tests/helpers/css-color-literals-baseline.json

const PROJECT_ROOT = process.cwd();
const STYLES_ROOT = join(PROJECT_ROOT, "src/styles");
const THEMES_ROOT = join(PROJECT_ROOT, "src/styles/themes");
const BASELINE_PATH = join(PROJECT_ROOT, "tests/helpers/css-color-literals-baseline.json");

// 1) hex 色 / rgb(a) / hsl(a) 函数
const COLOR_LITERAL_RE = /#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\(/g;
// 2) @apply 中的主题盲 white/black 工具类
const APPLY_UTILITY_RE = /(?:^|:)(?:bg|text|border|ring|from|to|via|fill|stroke|divide|outline|decoration|caret|accent)-(?:white|black)(?:\/\d+)?$/;
// 3) CSS 声明值中的独立 white/black 颜色关键字（仅在属性值侧解析，不碰属性名如 white-space）
const VALUE_WHITE_BLACK_RE = /(?<![-\w])(?:white|black)(?![-\w])/gi;

function walkCss(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) {
      if (full === THEMES_ROOT) continue; // 皮肤真值,唯一允许字面色的地方
      walkCss(full, out);
    } else if (name.endsWith(".css")) {
      out.push(full);
    }
  }
  return out;
}

function stripComments(css) {
  return css.replace(/\/\*[\s\S]*?\*\//g, "");
}

function stripQuotedAndUrls(value) {
  return value
    .replace(/url\(\s*(?:"[^"]*"|'[^']*'|[^)]*)\s*\)/gi, "url()")
    .replace(/"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'/g, '""');
}

export function countCssColorLiteralsInSource(rawCss) {
  const css = stripComments(rawCss);
  let count = (css.match(COLOR_LITERAL_RE) || []).length;

  // 解析 @apply 语句参数中的 *-white / *-black
  const applyRe = /@apply\s+([^;{}]+)/g;
  let applyMatch;
  while ((applyMatch = applyRe.exec(css)) !== null) {
    const tokens = applyMatch[1].trim().split(/\s+/).filter(Boolean);
    for (const token of tokens) {
      if (APPLY_UTILITY_RE.test(token)) {
        count += 1;
      }
    }
  }

  // 解析普通 CSS 声明 (property: value;) 的值侧，跳过选择器、at-rule 与属性名
  let depth = 0;
  let segment = "";
  const flushDeclaration = (text) => {
    const trimmed = text.trim();
    if (!trimmed || trimmed.startsWith("@")) return;
    const colonIdx = trimmed.indexOf(":");
    if (colonIdx <= 0) return;
    const prop = trimmed.slice(0, colonIdx).trim();
    // 合法 CSS 属性名或自定义属性（不含空格/伪类组合）
    if (!/^(?:--)?[a-zA-Z-][a-zA-Z0-9_-]*$/.test(prop)) return;
    const value = stripQuotedAndUrls(trimmed.slice(colonIdx + 1));
    const hits = value.match(VALUE_WHITE_BLACK_RE);
    if (hits) count += hits.length;
  };

  for (let i = 0; i < css.length; i += 1) {
    const ch = css[i];
    if (ch === "{") {
      segment = "";
      depth += 1;
    } else if (ch === "}") {
      if (depth > 0) flushDeclaration(segment);
      segment = "";
      depth = Math.max(0, depth - 1);
    } else if (ch === ";") {
      if (depth > 0) flushDeclaration(segment);
      segment = "";
    } else {
      segment += ch;
    }
  }

  return count;
}

function countLiterals(file) {
  return countCssColorLiteralsInSource(readFileSync(file, "utf8"));
}

function currentCounts() {
  const counts = {};
  for (const file of walkCss(STYLES_ROOT).sort()) {
    const n = countLiterals(file);
    if (n > 0) counts[relative(PROJECT_ROOT, file).replace(/\\/g, "/")] = n;
  }
  return counts;
}

test("CSS 声明值与 @apply 门禁拦截 white/black 且不误伤 white-space", () => {
  assert.equal(countCssColorLiteralsInSource(".a { white-space: nowrap; white-space: pre-wrap; }"), 0);
  assert.equal(countCssColorLiteralsInSource(".a { color: var(--white-token); content: \"white\"; }"), 0);
  assert.equal(countCssColorLiteralsInSource(".a { background: white; }"), 1);
  assert.equal(countCssColorLiteralsInSource(".a { background: color-mix(in oklab, var(--ok) 8%, white); }"), 1);
  assert.equal(countCssColorLiteralsInSource(".a { border-color: black; }"), 1);
  assert.equal(countCssColorLiteralsInSource("@utility x { @apply bg-white text-white border-black/20; }"), 3);
});

test("CSS 字面色值只减不增(棘轮,皮肤文件除外)", () => {
  const counts = currentCounts();

  if (process.env.UPDATE_CSS_COLOR_BASELINE === "1") {
    writeFileSync(BASELINE_PATH, `${JSON.stringify(counts, null, 2)}\n`);
    return;
  }

  const baseline = JSON.parse(readFileSync(BASELINE_PATH, "utf8"));
  const regressions = [];
  for (const [file, n] of Object.entries(counts)) {
    const allowed = baseline[file] ?? 0; // 新文件必须零字面色
    if (n > allowed) {
      regressions.push(`${file}: ${n} 处(棘轮上限 ${allowed})`);
    }
  }

  assert.deepEqual(
    regressions,
    [],
    `以下文件新增了字面色值或主题盲 white/black,请改用语义变量(var(--ink|--paper|--surface|--shadow-color|…) 或 bg-paper/bg-ink):\n  ${regressions.join("\n  ")}\n收敛后用 UPDATE_CSS_COLOR_BASELINE=1 npm test 拧紧棘轮。`,
  );
});

test("棘轮 baseline 没有虚高(已收敛的文件应拧紧)", () => {
  if (process.env.UPDATE_CSS_COLOR_BASELINE === "1") return;
  const counts = currentCounts();
  const baseline = JSON.parse(readFileSync(BASELINE_PATH, "utf8"));
  const stale = [];
  for (const [file, allowed] of Object.entries(baseline)) {
    const n = counts[file] ?? 0;
    if (n < allowed) stale.push(`${file}: 实际 ${n} < baseline ${allowed}`);
  }
  assert.deepEqual(
    stale,
    [],
    `收敛成果未固化,运行 UPDATE_CSS_COLOR_BASELINE=1 npm test 拧紧棘轮:\n  ${stale.join("\n  ")}`,
  );
});
