import test from "node:test";
import assert from "node:assert/strict";
import {
  buildMarkdownZip,
  buildReaderMarkdownExport,
  crc32,
  sanitizeMarkdownFilename,
} from "../src/js/reader/markdown-export.ts";

const imagesBaseUrl = "https://api.example.test/api/v1/jobs/job-1/markdown/images/";

function makeRegions(count = 7) {
  return {
    items: Array.from({ length: count }, (_, index) => ({
      item_id: `item-${index + 1}`,
      source: { page: 1, bbox: [0, index * 10, 10, index * 10 + 5], text: `Source ${index + 1} ![figure](images/fig-${index + 1}.png)` },
      translated: { page: 1, bbox: [0, index * 10, 10, index * 10 + 5], text: `译文 ${index + 1} ![图](images/fig-${index + 1}.png)` },
    })),
  };
}

function readZip(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const decoder = new TextDecoder();
  const files = new Map();
  let offset = 0;
  while (offset + 4 <= bytes.length && view.getUint32(offset, true) === 0x04034b50) {
    const expectedCrc = view.getUint32(offset + 14, true);
    const size = view.getUint32(offset + 18, true);
    const nameLength = view.getUint16(offset + 26, true);
    const extraLength = view.getUint16(offset + 28, true);
    const name = decoder.decode(bytes.subarray(offset + 30, offset + 30 + nameLength));
    const dataStart = offset + 30 + nameLength + extraLength;
    const data = bytes.slice(dataStart, dataStart + size);
    assert.equal(view.getUint16(offset + 6, true) & 0x0800, 0x0800, "UTF-8 filename flag is set");
    assert.equal(view.getUint16(offset + 8, true), 0, "STORE method is used");
    assert.equal(crc32(data), expectedCrc, `CRC matches for ${name}`);
    files.set(name, data);
    offset = dataStart + size;
  }
  const eocd = bytes.length - 22;
  assert.equal(view.getUint32(eocd, true), 0x06054b50, "EOCD record exists");
  assert.equal(view.getUint16(eocd + 10, true), files.size, "EOCD file count is correct");
  const centralOffset = view.getUint32(eocd + 16, true);
  const centralSize = view.getUint32(eocd + 12, true);
  assert.equal(centralOffset, offset, "EOCD points to central directory");
  assert.equal(centralOffset + centralSize, eocd, "central directory ends at EOCD");
  let centralCursor = centralOffset;
  for (let index = 0; index < files.size; index += 1) {
    assert.equal(view.getUint32(centralCursor, true), 0x02014b50, "central directory record signature");
    assert.equal(view.getUint16(centralCursor + 8, true) & 0x0800, 0x0800);
    assert.equal(view.getUint16(centralCursor + 10, true), 0);
    const checksum = view.getUint32(centralCursor + 16, true);
    const compressedSize = view.getUint32(centralCursor + 20, true);
    const uncompressedSize = view.getUint32(centralCursor + 24, true);
    const nameLength = view.getUint16(centralCursor + 28, true);
    const extraLength = view.getUint16(centralCursor + 30, true);
    const commentLength = view.getUint16(centralCursor + 32, true);
    const localOffset = view.getUint32(centralCursor + 42, true);
    const name = decoder.decode(bytes.subarray(centralCursor + 46, centralCursor + 46 + nameLength));
    assert.equal(compressedSize, uncompressedSize);
    assert.equal(checksum, crc32(files.get(name)));
    assert.equal(view.getUint32(localOffset, true), 0x04034b50);
    centralCursor += 46 + nameLength + extraLength + commentLength;
  }
  assert.equal(centralCursor, eocd);
  return files;
}

test("reader Markdown export creates translated, source and bilingual text with relative image paths", () => {
  const result = buildReaderMarkdownExport(makeRegions(1), imagesBaseUrl);
  assert.ok(result);
  assert.equal(result.hasTranslation, true);
  assert.match(result.source, /!\[figure\]\(images\/fig-1\.png\)/);
  assert.match(result.translated, /译文 1/);
  assert.match(result.bilingual, /Source 1[\s\S]*译文 1/);
  assert.deepEqual(result.assets.map((asset) => asset.path), ["images/fig-1.png"]);
});

test("translation Markdown preserves formula and figure markup from reader regions", () => {
  const result = buildReaderMarkdownExport({
    items: [{
      source: { text: "Source paragraph" },
      translated: { text: "Plain translated text" },
      markdown: "译文公式 $x^2$ <img src=\"images/formula.png\">",
    }],
  }, imagesBaseUrl);
  assert.ok(result);
  assert.match(result.translated, /译文公式 \$x\^2\$/);
  assert.match(result.translated, /src="images\/formula\.png"/);
  assert.deepEqual(result.assets.map((asset) => asset.path), ["images/formula.png"]);
});

test("filename sanitization removes Windows and POSIX invalid names", () => {
  assert.equal(sanitizeMarkdownFilename("../书:*?名. "), "书 名");
  assert.equal(sanitizeMarkdownFilename("CON"), "_CON");
  assert.equal(sanitizeMarkdownFilename("...///", "fallback"), "fallback");
  const regionExport = buildReaderMarkdownExport({
    items: [{
      source: { text: "Figure" },
      translated: { text: "图" },
      markdown: "图 <img src=\"images/CON.png\">",
    }],
  }, imagesBaseUrl);
  assert.equal(regionExport.assets[0].path, "images/_CON.png");
});

test("ZIP keeps source-only export when translations are absent", async () => {
  const bundle = await buildMarkdownZip({
    regions: { items: [{ source: { text: "Only source" }, translated: { text: "Only source" } }] },
    title: "原文",
    fetchProtected: async () => new Response(null, { status: 404 }),
  });
  assert.ok(bundle);
  const files = readZip(new Uint8Array(await bundle.blob.arrayBuffer()));
  assert.deepEqual([...files.keys()], ["原文.en.md"]);
  assert.equal(new TextDecoder().decode(files.get("原文.en.md")), "Only source\n");
});

test("ZIP tolerates failed images, limits fetching to six, and has valid STORE records and CRCs", async () => {
  let current = 0;
  let maximum = 0;
  const bundle = await buildMarkdownZip({
    regions: makeRegions(7),
    title: "../Research: 文档?.",
    imagesBaseUrl,
    fetchProtected: async (url) => {
      current += 1;
      maximum = Math.max(maximum, current);
      await new Promise((resolve) => setTimeout(resolve, 4));
      current -= 1;
      if (url.endsWith("fig-2.png")) throw new Error("network down");
      if (url.endsWith("fig-5.png")) return new Response(null, { status: 404 });
      return new Response(new Uint8Array([0, 1, 2, 255]), { status: 200 });
    },
  });
  assert.ok(bundle);
  assert.equal(bundle.filename, "Research 文档-markdown.zip");
  assert.ok(maximum <= 6);
  const files = readZip(new Uint8Array(await bundle.blob.arrayBuffer()));
  assert.deepEqual(
    [...files.keys()],
    [
      "Research 文档.en.md",
      "Research 文档.zh.md",
      "Research 文档.bilingual.md",
      "images/fig-1.png",
      "images/fig-3.png",
      "images/fig-4.png",
      "images/fig-6.png",
      "images/fig-7.png",
    ],
  );
  assert.match(new TextDecoder().decode(files.get("Research 文档.en.md")), /\(images\/fig-1\.png\)/);
  assert.deepEqual([...files.get("images/fig-3.png")], [0, 1, 2, 255]);
});

test("ZIP builder returns null when legacy tasks have no reader regions or order", async () => {
  assert.equal(await buildMarkdownZip({
    regions: { items: [] },
    title: "legacy",
    fetchProtected: async () => new Response(null, { status: 404 }),
  }), null);
});
