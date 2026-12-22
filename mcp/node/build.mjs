/**
 * Build script for RetainPDF Zero-Dependency Single-File Node MCP Server.
 * Uses frontend/node_modules/esbuild (already installed in dev and CI release-desktop.yml)
 * to bundle mcp/node/src/index.mjs -> mcp/node/dist/server.cjs.
 */

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const repoRoot = path.resolve(__dirname, "..", "..");
const entryPoint = path.join(__dirname, "src", "index.mjs");
const defaultOutfile = path.join(__dirname, "dist", "server.cjs");

function loadEsbuild() {
  const candidates = [
    path.join(repoRoot, "frontend", "node_modules", "esbuild"),
    path.join(repoRoot, "desktop", "node_modules", "esbuild"),
    path.join(repoRoot, "node_modules", "esbuild"),
  ];
  const req = createRequire(import.meta.url);
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return req(candidate);
    }
  }
  try {
    return req("esbuild");
  } catch {
    throw new Error(
      `esbuild not found. Looked in: ${candidates.join(", ")}. Run 'npm --prefix frontend ci' first.`,
    );
  }
}

export async function buildMcpBundle({ outfile = defaultOutfile, minify = false } = {}) {
  const esbuild = loadEsbuild();
  const resolvedOut = path.resolve(outfile);
  fs.mkdirSync(path.dirname(resolvedOut), { recursive: true });

  await esbuild.build({
    entryPoints: [entryPoint],
    outfile: resolvedOut,
    bundle: true,
    platform: "node",
    format: "cjs",
    target: ["node20"],
    minify,
    sourcemap: false,
    legalComments: "none",
    logLevel: "warning",
  });

  const stats = fs.statSync(resolvedOut);
  return {
    outfile: resolvedOut,
    bytes: stats.size,
  };
}

function parseOutfileArg(argv) {
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--outfile" && i + 1 < argv.length) {
      return argv[i + 1];
    }
    if (arg.startsWith("--outfile=")) {
      return arg.slice("--outfile=".length);
    }
  }
  return defaultOutfile;
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === __filename;
if (isMain) {
  const outfile = parseOutfileArg(process.argv.slice(2));
  const minify = process.argv.includes("--minify");
  buildMcpBundle({ outfile, minify })
    .then(({ outfile: built, bytes }) => {
      const kb = (bytes / 1024).toFixed(1);
      console.log(`[mcp-node-build] Built ${built} (${bytes} bytes / ${kb} KB)`);
    })
    .catch((err) => {
      console.error(`[mcp-node-build] Failed: ${err?.message || err}`);
      process.exit(1);
    });
}
