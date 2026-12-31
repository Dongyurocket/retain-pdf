"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const { fitInput, buildReport, FIT_INPUT_SCHEMA } = require("../src/retain/measured");
const TextLinebreak = require("../src/text/linebreak");
const TextMetrics = require("../src/text/metrics");
const TextMeasurer = require("../src/text/measurer");
const { defaultFontTable } = require("../src/index");
const { MathStore } = require("../src/output/math-store");

test("linebreak classifies CJK Extension B–G characters (e.g. 𠮷 U+20BB7) identically to BMP Han", () => {
  const table = defaultFontTable("regular");
  const metrics = TextMetrics.createMetrics(table);
  const measurer = TextMeasurer.createMeasurer({ metrics: table });

  const bmpPrepared = TextLinebreak.prepare([{ type: "text", value: "吉吉吉吉" }], metrics);
  const extPrepared = TextLinebreak.prepare([{ type: "text", value: "𠮷𠮷𠮷𠮷" }], metrics);

  const bmpLayout = TextLinebreak.layout(bmpPrepared, 10, 23);
  const extLayout = TextLinebreak.layout(extPrepared, 10, 23);

  assert.equal(bmpLayout.lines.length, 2);
  assert.equal(extLayout.lines.length, 2);
  assert.equal(TextLinebreak.justifiableGaps(extPrepared, 0, extPrepared.n), 3);
  assert.equal(TextLinebreak.justifiableGaps(bmpPrepared, 0, bmpPrepared.n), 3);

  // Locant rule: "1,3-𠮷" must not allow a break right after "-".
  const locantText = "1,3-𠮷";
  const locantBreaks = TextLinebreak.breakOpportunities(locantText, false, "cjk").map(b => b.position);
  assert.ok(!locantBreaks.includes(4), `expected no break after hyphen before 𠮷, got ${JSON.stringify(locantBreaks)}`);

  // Surrogate-pair CJK runt check: "𠮷。" is 2 visible characters (same as "吉。").
  const runtBmp = TextLinebreak.prepare([{ type: "text", value: "这是测试文本用来验证中文最后一行孤字吉。" }], metrics);
  const runtExt = TextLinebreak.prepare([{ type: "text", value: "这是测试文本用来验证中文最后一行孤字𠮷。" }], metrics);
  assert.equal(
    TextLinebreak.layout(runtExt, 10, 180).lines.length,
    TextLinebreak.layout(runtBmp, 10, 180).lines.length
  );

  // Measurer natural width matches between BMP Han and Ext B Han.
  const wBmp = measurer.naturalWidth(measurer.prepare([{ type: "text", value: "吉吉" }]), { fontSize: 10 });
  const wExt = measurer.naturalWidth(measurer.prepare([{ type: "text", value: "𠮷𠮷" }]), { fontSize: 10 });
  assert.ok(Math.abs(wBmp - wExt) < 1e-6, `expected equal width, got bmp=${wBmp} ext=${wExt}`);
});

test("measured report flags horizontal overflow_right_pt > 0.5pt even when vertical overflow_pt is 0", () => {
  const outDir = fs.mkdtempSync(path.join(os.tmpdir(), "rpr-overflow-test-"));
  try {
    // Narrow 25pt box with a long unbreakable Latin/numeric token that fits vertically (1 line)
    // but extends far past bbox[2] horizontally.
    const input = {
      schema: FIT_INPUT_SCHEMA,
      font: { family: "Source Han Serif SC" },
      document: {
        pages: [
          {
            page_index: 0,
            width: 300,
            height: 400,
            blocks: [
              {
                block_id: "p001-b0001",
                type: "text",
                sub_type: "text",
                bbox: [20, 40, 45, 80],
                lines: [
                  {
                    bbox: [20, 40, 45, 52],
                    spans: [{ type: "text", content: "SUPERLONGUNBREAKABLETOKEN1234567890" }],
                  },
                ],
              },
            ],
          },
        ],
      },
      translations: [
        {
          page_idx: 0,
          block_idx: 1,
          item_id: "p001-b001",
          policy_translate: true,
          source_text: "SUPERLONGUNBREAKABLETOKEN1234567890",
          translated_text: "SUPERLONGUNBREAKABLETOKEN1234567890",
          lines: [{ bbox: [20, 40, 45, 52], spans: [{ type: "text", content: "SUPERLONGUNBREAKABLETOKEN1234567890" }] }],
        },
      ],
      visual_profile: null,
      drawings: null,
      pages: [0],
    };

    const maths = new MathStore(outDir, { pad: false });
    const fittedState = fitInput(input, { maths });
    const report = buildReport({
      ...fittedState,
      input,
      maths,
      painted: 1,
    });

    const block = report.blocks.find(b => b.id === "p001-b0001");
    assert.ok(block, "expected block p001-b0001 in report");
    assert.equal(block.overflow_pt, 0);
    assert.ok(block.overflow_right_pt > 0.5, `expected overflow_right_pt > 0.5, got ${block.overflow_right_pt}`);
    assert.equal(block.overflow, true);
    assert.deepEqual(block.overflow_directions, ["horizontal"]);
    assert.equal(report.invariants.overflow_blocks, 1);
  } finally {
    fs.rmSync(outDir, { recursive: true, force: true });
  }
});
