import { resolveMarkdownAssetUrl, resolveResourceUrl } from "../job/artifacts.js";

export type MarkdownExportAsset = { url: string; path: string };
export type ReaderMarkdownExport = {
  source: string;
  translated: string;
  bilingual: string;
  hasTranslation: boolean;
  assets: MarkdownExportAsset[];
};
export type ZipFile = { path: string; data: Uint8Array };

const UTF8 = new TextEncoder();
const ZIP_UTF8_FLAG = 0x0800;
const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let index = 0; index < 256; index += 1) {
    let value = index;
    for (let bit = 0; bit < 8; bit += 1) {
      value = value & 1 ? 0xedb88320 ^ (value >>> 1) : value >>> 1;
    }
    table[index] = value >>> 0;
  }
  return table;
})();

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function safePathPart(value: string): string {
  let safe = value
    .replace(/[<>:"/\\|?*\u0000-\u001f\u007f]/g, "_")
    .replace(/[. ]+$/g, "")
    .replace(/^\.+$/g, "")
    .trim();
  if (!safe) return "image";
  if (/^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(safe)) {
    safe = `_${safe}`;
  }
  return safe;
}

function imagePathMaker() {
  const byUrl = new Map<string, string>();
  const used = new Set<string>();
  return (url: string): string => {
    const prior = byUrl.get(url);
    if (prior) return prior;
    let pathname = url;
    try {
      pathname = new URL(url, "http://retainpdf.invalid/").pathname;
    } catch {
      // Treat non-URL references as paths.
    }
    try {
      pathname = decodeURIComponent(pathname);
    } catch {
      // Keep the undecoded path when percent encoding is malformed.
    }
    const marker = pathname.lastIndexOf("/images/");
    const rawPath = marker >= 0
      ? pathname.slice(marker + "/images/".length)
      : pathname.split("/").filter(Boolean).pop() || "image";
    const parts = rawPath.split("/").filter(Boolean).map(safePathPart);
    const path = `images/${parts.join("/") || "image"}`;
    let candidate = path;
    for (let suffix = 2; used.has(candidate); suffix += 1) {
      candidate = path.replace(/(\.[^./]+)?$/, `-${suffix}$1`);
    }
    used.add(candidate);
    byUrl.set(url, candidate);
    return candidate;
  };
}

function imageReferences(markdown: string): string[] {
  const found: string[] = [];
  const seen = new Set<string>();
  const add = (value: string) => {
    const url = value.trim().replace(/^<|>$/g, "");
    if (url && !seen.has(url)) {
      seen.add(url);
      found.push(url);
    }
  };
  for (const match of markdown.matchAll(/!\[[^\]]*]\((<[^>]+>|[^)\s]+)(?:\s+["'][^"']*["'])?\)/g)) {
    add(match[1]);
  }
  for (const match of markdown.matchAll(/<img\b[^>]*\bsrc=(["'])(.*?)\1[^>]*>/gi)) {
    add(match[2]);
  }
  return found;
}

function rewriteImages(markdown: string, baseUrl: string, pathForUrl: (url: string) => string): string {
  let output = markdown;
  for (const raw of imageReferences(markdown)) {
    const absolute = resolveMarkdownAssetUrl(baseUrl, raw);
    const path = pathForUrl(absolute);
    output = output
      .split(`(${raw})`).join(`(${path})`)
      .split(`(<${raw}>)`).join(`(${path})`)
      .split(`src="${raw}"`).join(`src="${path}"`)
      .split(`src='${raw}'`).join(`src="${path}"`);
  }
  return output;
}

/**
 * Build three Markdown views from the reader's ordered region response.
 * The response preserves translation-manifest page and block order; legacy
 * tasks with no regions return null so callers can keep their server download.
 */
export function buildReaderMarkdownExport(
  payload: any,
  imagesBaseUrl = "",
): ReaderMarkdownExport | null {
  const regions = Array.isArray(payload) ? payload : payload?.items;
  if (!Array.isArray(regions) || regions.length === 0) return null;

  const blocks = regions.map((item) => {
    const source = text(item?.source?.text || item?.source_text);
    const translated = text(item?.markdown || item?.translated?.text || item?.translated_text);
    return { source: source || translated, translated: translated || source };
  }).filter((item) => item.source || item.translated);
  if (blocks.length === 0) return null;

  const hasTranslation = blocks.some(
    (block) => block.translated.length > 0 && block.translated !== block.source,
  );
  const pathForUrl = imagePathMaker();
  const sourceParts: string[] = [];
  const translatedParts: string[] = [];
  const bilingualParts: string[] = [];
  const assets: MarkdownExportAsset[] = [];
  const seenAssets = new Set<string>();

  for (const block of blocks) {
    const source = rewriteImages(block.source, imagesBaseUrl, pathForUrl);
    const translated = rewriteImages(block.translated || block.source, imagesBaseUrl, pathForUrl);
    sourceParts.push(source);
    translatedParts.push(translated);
    bilingualParts.push(
      block.translated && block.translated !== block.source
        ? `${source}\n\n${translated}`
        : source,
    );
    for (const reference of [...imageReferences(block.source), ...imageReferences(block.translated)]) {
      const url = resolveMarkdownAssetUrl(imagesBaseUrl, reference);
      if (!url || seenAssets.has(url)) continue;
      seenAssets.add(url);
      assets.push({ url, path: pathForUrl(url) });
    }
  }
  const join = (parts: string[]) => `${parts.join("\n\n").trim()}\n`;
  return {
    source: join(sourceParts),
    translated: join(translatedParts),
    bilingual: join(bilingualParts),
    hasTranslation,
    assets,
  };
}

export function sanitizeMarkdownFilename(title: unknown, fallback = "document"): string {
  const input = text(title) || text(fallback) || "document";
  let safe = input
    .replace(/[<>:"/\\|?*\u0000-\u001f\u007f]/g, " ")
    .replace(/\s+/g, " ")
    .replace(/[. ]+$/g, "")
    .trim()
    .replace(/^\.+/, "");
  safe = [...safe].slice(0, 80).join("").replace(/[. ]+$/g, "").trim();
  if (!safe) safe = text(fallback) || "document";
  if (/^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(safe)) safe = `_${safe}`;
  return safe;
}

export function crc32(data: Uint8Array): number {
  let crc = 0xffffffff;
  for (const byte of data) crc = CRC_TABLE[(crc ^ byte) & 0xff] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}

function put16(view: DataView, offset: number, value: number): void {
  view.setUint16(offset, value, true);
}

function put32(view: DataView, offset: number, value: number): void {
  view.setUint32(offset, value >>> 0, true);
}

function dosDateTime(date = new Date()): [number, number] {
  const year = Math.max(1980, date.getFullYear());
  const time = (date.getHours() << 11) | (date.getMinutes() << 5) | Math.floor(date.getSeconds() / 2);
  const day = ((year - 1980) << 9) | ((date.getMonth() + 1) << 5) | date.getDate();
  return [time, day];
}

/** Create a PKZIP STORE archive (no compression, UTF-8 names, IEEE CRC-32). */
export function writeZip(files: readonly ZipFile[]): Uint8Array {
  const encoder = UTF8;
  const localParts: Uint8Array[] = [];
  const centralParts: Uint8Array[] = [];
  let localOffset = 0;
  const [time, date] = dosDateTime();

  for (const file of files) {
    const name = encoder.encode(file.path.replace(/\\/g, "/"));
    const bytes = file.data;
    const checksum = crc32(bytes);
    if (name.length > 0xffff || bytes.length > 0xffffffff || localOffset > 0xffffffff) {
      throw new Error("ZIP64 archives are not supported");
    }
    const local = new Uint8Array(30 + name.length);
    const localView = new DataView(local.buffer);
    put32(localView, 0, 0x04034b50);
    put16(localView, 4, 20);
    put16(localView, 6, ZIP_UTF8_FLAG);
    put16(localView, 8, 0);
    put16(localView, 10, time);
    put16(localView, 12, date);
    put32(localView, 14, checksum);
    put32(localView, 18, bytes.length);
    put32(localView, 22, bytes.length);
    put16(localView, 26, name.length);
    put16(localView, 28, 0);
    local.set(name, 30);
    localParts.push(local, bytes);

    const central = new Uint8Array(46 + name.length);
    const centralView = new DataView(central.buffer);
    put32(centralView, 0, 0x02014b50);
    put16(centralView, 4, 20);
    put16(centralView, 6, 20);
    put16(centralView, 8, ZIP_UTF8_FLAG);
    put16(centralView, 10, 0);
    put16(centralView, 12, time);
    put16(centralView, 14, date);
    put32(centralView, 16, checksum);
    put32(centralView, 20, bytes.length);
    put32(centralView, 24, bytes.length);
    put16(centralView, 28, name.length);
    put16(centralView, 30, 0);
    put16(centralView, 32, 0);
    put16(centralView, 34, 0);
    put16(centralView, 36, 0);
    put32(centralView, 38, 0);
    put32(centralView, 42, localOffset);
    central.set(name, 46);
    centralParts.push(central);
    localOffset += local.length + bytes.length;
  }

  const centralSize = centralParts.reduce((sum, part) => sum + part.length, 0);
  if (files.length > 0xffff || centralSize > 0xffffffff || localOffset > 0xffffffff) {
    throw new Error("ZIP64 archives are not supported");
  }
  const end = new Uint8Array(22);
  const endView = new DataView(end.buffer);
  put32(endView, 0, 0x06054b50);
  put16(endView, 4, 0);
  put16(endView, 6, 0);
  put16(endView, 8, files.length);
  put16(endView, 10, files.length);
  put32(endView, 12, centralSize);
  put32(endView, 16, localOffset);
  put16(endView, 20, 0);

  const result = new Uint8Array(localOffset + centralSize + end.length);
  let offset = 0;
  for (const part of localParts) {
    result.set(part, offset);
    offset += part.length;
  }
  for (const part of centralParts) {
    result.set(part, offset);
    offset += part.length;
  }
  result.set(end, offset);
  return result;
}

async function fetchAssets(
  assets: readonly MarkdownExportAsset[],
  fetchProtected: (url: string) => Promise<Response>,
): Promise<ZipFile[]> {
  const files: ZipFile[] = [];
  let next = 0;
  const worker = async () => {
    while (next < assets.length) {
      const asset = assets[next++];
      try {
        const response = await fetchProtected(resolveResourceUrl(asset.url) || asset.url);
        if (!response.ok) continue;
        files.push({ path: asset.path, data: new Uint8Array(await response.arrayBuffer()) });
      } catch {
        // A missing figure does not prevent exporting the rest of the book.
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(6, assets.length) }, worker));
  return files.sort((left, right) => left.path.localeCompare(right.path));
}

export async function buildMarkdownZip({
  regions,
  title,
  fallbackName,
  imagesBaseUrl,
  fetchProtected,
}: {
  regions: unknown;
  title: unknown;
  fallbackName?: string;
  imagesBaseUrl?: string;
  fetchProtected: (url: string) => Promise<Response>;
}): Promise<{ filename: string; blob: Blob } | null> {
  const markdown = buildReaderMarkdownExport(regions, imagesBaseUrl);
  if (!markdown) return null;
  const base = sanitizeMarkdownFilename(title, fallbackName);
  const files: ZipFile[] = [
    { path: `${base}.en.md`, data: UTF8.encode(markdown.source) },
  ];
  if (markdown.hasTranslation) {
    files.push(
      { path: `${base}.zh.md`, data: UTF8.encode(markdown.translated) },
      { path: `${base}.bilingual.md`, data: UTF8.encode(markdown.bilingual) },
    );
  }
  files.push(...await fetchAssets(markdown.assets, fetchProtected));
  const zipBytes = writeZip(files);
  const arrayBuffer = zipBytes.buffer.slice(
    zipBytes.byteOffset,
    zipBytes.byteOffset + zipBytes.byteLength,
  ) as ArrayBuffer;
  return {
    filename: `${base}-markdown.zip`,
    blob: new Blob([arrayBuffer], { type: "application/zip" }),
  };
}
