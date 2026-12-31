export const MAX_GLOSSARY_ENTRIES = 1000;
export const MAX_GLOSSARY_IMPORT_BYTES = 1024 * 1024;

export function decodeGlossaryBytes(input, encoding = "auto") {
  const bytes = input instanceof Uint8Array ? input : new Uint8Array(input);
  let selected = encoding;
  if (encoding === "auto") {
    if (bytes[0] === 0xff && bytes[1] === 0xfe) selected = "utf-16le";
    else if (bytes[0] === 0xfe && bytes[1] === 0xff) selected = "utf-16be";
    else selected = "utf-8";
  }

  try {
    let text = new TextDecoder(selected, { fatal: true }).decode(bytes);
    text = text.replace(/^\uFEFF/, "");
    if (encoding === "auto" && selected === "utf-8" && text.includes("\uFFFD")) {
      throw new Error("invalid UTF-8");
    }
    return { text, encoding: selected };
  } catch (error) {
    if (encoding !== "auto" || selected !== "utf-8") {
      throw new Error("无法按所选编码读取文件，请切换编码后重试。", { cause: error });
    }
    try {
      return {
        text: new TextDecoder("gb18030", { fatal: true }).decode(bytes).replace(/^\uFEFF/, ""),
        encoding: "gb18030",
      };
    } catch (fallbackError) {
      throw new Error("无法识别文件编码，请将文件另存为 UTF-8 CSV 后重试。", { cause: fallbackError });
    }
  }
}

function encodeBase64(bytes) {
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
  }
  return btoa(binary);
}

export async function readGlossaryFile(file) {
  if (!/\.(csv|tsv|txt|xlsx)$/i.test(file?.name || "")) {
    throw new Error("请选择 CSV、TSV、TXT 或 XLSX 文件。");
  }
  if (file.size > MAX_GLOSSARY_IMPORT_BYTES) {
    throw new Error("文件超过 1 MB，请拆分后导入。");
  }
  if (!file.size) throw new Error("文件为空，请选择包含词条的文件。");
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (/\.xlsx$/i.test(file.name)) {
    return { kind: "xlsx", fileName: file.name, contentBase64: encodeBase64(bytes) };
  }
  const decoded = decodeGlossaryBytes(bytes);
  if (!decoded.text.trim()) throw new Error("文件没有可导入的内容。");
  if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(decoded.text)) {
    throw new Error("文件包含非文本内容，请检查文件格式或编码。");
  }
  return { kind: "text", fileName: file.name, ...decoded };
}

export function glossaryEntryDedupeKey(entry) {
  const matchMode = `${entry?.match_mode || "exact"}`.trim().toLowerCase() || "exact";
  const source = `${entry?.source || ""}`.trim();
  const context = `${entry?.context || ""}`.trim();
  const sourceKey = matchMode === "case_insensitive" ? source.toLocaleLowerCase() : source;
  return JSON.stringify([matchMode, sourceKey, context.toLocaleLowerCase()]);
}

export function mergeGlossaryEntries(current, incoming, mode = "replace") {
  const rows = [];
  const positions = new Map();
  let duplicateCount = 0;
  const combined = [...(mode === "append" ? current || [] : []), ...(incoming || [])];
  for (const raw of combined) {
    const entry = {
      source: `${raw?.source || ""}`.trim(),
      target: `${raw?.target || ""}`.trim(),
      note: `${raw?.note || ""}`.trim(),
      level: `${raw?.level || "preferred"}`,
      match_mode: `${raw?.match_mode || "exact"}`.trim().toLowerCase() || "exact",
      context: `${raw?.context || ""}`.trim(),
    };
    if (!entry.source && !entry.target && !entry.note && !entry.context) continue;
    if (!entry.source) {
      rows.push(entry);
      continue;
    }
    const key = glossaryEntryDedupeKey(entry);
    if (positions.has(key)) {
      rows[positions.get(key)] = entry;
      duplicateCount += 1;
    } else {
      positions.set(key, rows.length);
      rows.push(entry);
    }
  }
  if (rows.length > MAX_GLOSSARY_ENTRIES) {
    throw new Error(`合并后有 ${rows.length} 条，超过 ${MAX_GLOSSARY_ENTRIES} 条上限；当前草稿未修改。`);
  }
  return { entries: rows, duplicateCount };
}

export function filterGlossaryEntries(entries, query) {
  const needle = `${query || ""}`.trim().toLocaleLowerCase();
  if (!needle) return (entries || []).map((entry, index) => ({ entry, index }));
  return (entries || [])
    .map((entry, index) => ({ entry, index }))
    .filter(({ entry }) => (
      [entry.source, entry.target, entry.note, entry.context]
        .some((value) => `${value || ""}`.toLocaleLowerCase().includes(needle))
    ));
}
