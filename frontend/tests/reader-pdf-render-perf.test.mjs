import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const panePath = new URL("../src/pages/reader/pdf/PdfDocumentPane.tsx", import.meta.url);
const slotPath = new URL("../src/pages/reader/pdf/PdfPageSlot.tsx", import.meta.url);
const stylePath = new URL("../src/styles/reader/react-pdf.css", import.meta.url);

test("PDF text layers mount only near the viewport while visible canvases remain rendered", async () => {
  const [pane, slot, css] = await Promise.all([
    readFile(panePath, "utf8"),
    readFile(slotPath, "utf8"),
    readFile(stylePath, "utf8"),
  ]);
  assert.match(pane, /TEXT_ROOT_MARGIN = "25% 0px"/);
  assert.match(pane, /textPages\.has\(pageNumber\)/);
  assert.match(slot, /renderTextLayer=\{textLayer\}/);
  assert.match(pane, /<PdfPageSlot[\s\S]*?textLayer=/);
  assert.match(pane, /className=\{`\$\{READER_PAGE_SLOT_CLASS\} is-placeholder`\}/);
  assert.match(slot, /active \? "" : " is-placeholder"/);
  assert.match(css, /\.reader-react-pdf-page-slot\.is-placeholder\s*\{\s*position:\s*static;/);
});
