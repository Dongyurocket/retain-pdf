/**
 * RetainPDF Node MCP server factory assembling all tool domains, resources, and prompts.
 * Mirrors mcp/retainpdf_mcp/server.py 100%.
 */

import { RetainPdfClient } from "./client.mjs";
import { loadSettings, logStderr } from "./config.mjs";
import { registerPrompts } from "./prompts.mjs";
import { McpServer } from "./protocol.mjs";
import { registerResources } from "./resources.mjs";
import { registerArtifactTools } from "./tools/artifacts.mjs";
import { registerGlossaryTools } from "./tools/glossaries.mjs";
import { registerJobTools } from "./tools/jobs.mjs";
import { registerLibraryTools } from "./tools/library.mjs";
import { registerOcrTools } from "./tools/ocr.mjs";
import { registerRawApiTools } from "./tools/raw.mjs";
import { registerReaderAndAiTools } from "./tools/reader_and_ai.mjs";
import { registerSystemTools } from "./tools/system.mjs";
import { registerTranslationDebugTools } from "./tools/translation_debug.mjs";

export const SERVER_INSTRUCTIONS =
  "Full-access RetainPDF MCP Server v2 for local PDF OCR, bilingual translation, layout-preserving rendering, " +
  "diagnostics, stage retry/in-place re-rendering, glossaries, library management, FTS5 search, and grounded AI Q&A. " +
  "Check retainpdf_get_capabilities first; use retainpdf_translate_pdf with wait_for_completion=false and workers=0 " +
  "for multi-page documents, then poll in segments with retainpdf_wait_for_job and deliver outputs via retainpdf_download_artifact.";

export function createServer(settings = null, { client = null } = {}) {
  const activeClient = client || new RetainPdfClient(settings);
  if (settings && client) {
    activeClient.reset(settings);
  }

  const server = new McpServer({
    name: "retain-pdf",
    version: "2.0.0",
    instructions: SERVER_INSTRUCTIONS,
    getSecrets: () => activeClient.getSettings().secretValues(),
  });
  const registry = {};

  registerSystemTools(server, activeClient, registry);
  registerJobTools(server, activeClient, registry);
  registerTranslationDebugTools(server, activeClient, registry);
  registerOcrTools(server, activeClient, registry);
  registerArtifactTools(server, activeClient, registry);
  registerGlossaryTools(server, activeClient, registry);
  registerLibraryTools(server, activeClient, registry);
  registerReaderAndAiTools(server, activeClient, registry);
  registerRawApiTools(server, activeClient, registry);

  registerResources(server, activeClient);
  registerPrompts(server);

  return { server, client: activeClient, registry };
}

export async function runStdio(argv = process.argv.slice(2)) {
  try {
    const settings = await loadSettings(argv, { discoverNow: true });
    const { server } = createServer(settings);
    await server.runStdio();
  } catch (err) {
    logStderr("ERROR", err?.message || String(err));
    process.exitCode = 1;
  }
}
