import test from "node:test";
import assert from "node:assert/strict";

import {
  MAX_GLOSSARY_ENTRIES,
  decodeGlossaryBytes,
  filterGlossaryEntries,
  mergeGlossaryEntries,
  readGlossaryFile,
} from "../src/js/features/glossaries/import.js";

test("glossary text decoding supports GB18030 and UTF-16LE BOM", () => {
  const gb18030 = decodeGlossaryBytes(new Uint8Array([0xd6, 0xd0, 0xce, 0xc4]));
  assert.equal(gb18030.text, "中文");
  assert.equal(gb18030.encoding, "gb18030");

  const utf16 = decodeGlossaryBytes(Buffer.concat([
    Buffer.from([0xff, 0xfe]),
    Buffer.from("术语", "utf16le"),
  ]));
  assert.equal(utf16.text, "术语");
  assert.equal(utf16.encoding, "utf-16le");
});

test("glossary append import merges duplicate entries and preserves distinct context", () => {
  const merged = mergeGlossaryEntries(
    [
      { source: "Bond", target: "键", match_mode: "case_insensitive", context: "chemistry" },
      { source: "Bond", target: "债券", match_mode: "case_insensitive", context: "finance" },
    ],
    [
      { source: "bond", target: "化学键", match_mode: "case_insensitive", context: "CHEMISTRY" },
      { source: "yield", target: "产率", match_mode: "exact", context: "" },
    ],
    "append",
  );

  assert.equal(merged.entries.length, 3);
  assert.equal(merged.entries[0].target, "化学键");
  assert.equal(merged.entries[1].target, "债券");
  assert.equal(merged.duplicateCount, 1);
});

test("glossary editor search filters source, target, note, and context", () => {
  const entries = [
    { source: "bond", target: "键", note: "", context: "chemistry" },
    { source: "yield", target: "产率", note: "finance term", context: "" },
  ];
  assert.deepEqual(filterGlossaryEntries(entries, "CHEMISTRY").map(({ index }) => index), [0]);
  assert.deepEqual(filterGlossaryEntries(entries, "产率").map(({ index }) => index), [1]);
  assert.deepEqual(filterGlossaryEntries(entries, "").map(({ index }) => index), [0, 1]);
});

test("frontend glossary import accepts 1000 entries and rejects 1001", () => {
  const entries = (count) => Array.from({ length: count }, (_, index) => ({
    source: `source-${index}`,
    target: `target-${index}`,
  }));
  assert.equal(mergeGlossaryEntries([], entries(300), "replace").entries.length, 300);
  assert.equal(mergeGlossaryEntries([], entries(MAX_GLOSSARY_ENTRIES), "replace").entries.length, 1000);
  assert.throws(
    () => mergeGlossaryEntries([], entries(MAX_GLOSSARY_ENTRIES + 1), "replace"),
    /1000/,
  );
});

test("XLSX selection is passed as base64 and text files are decoded locally", async () => {
  const xlsxBytes = new Uint8Array([0x50, 0x4b, 0x03, 0x04]);
  const xlsx = await readGlossaryFile({
    name: "terms.xlsx",
    size: xlsxBytes.length,
    arrayBuffer: async () => xlsxBytes.buffer,
  });
  assert.equal(xlsx.kind, "xlsx");
  assert.equal(Buffer.from(xlsx.contentBase64, "base64").toString("hex"), "504b0304");

  const csvBytes = new TextEncoder().encode("source,target\nbond,键\n");
  const csv = await readGlossaryFile({
    name: "terms.csv",
    size: csvBytes.length,
    arrayBuffer: async () => csvBytes.buffer,
  });
  assert.equal(csv.kind, "text");
  assert.match(csv.text, /bond,键/);
});
