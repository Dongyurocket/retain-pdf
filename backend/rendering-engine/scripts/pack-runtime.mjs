#!/usr/bin/env node
// No pack-time dependencies: deterministic USTAR + gzip, validated before extraction.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { gzipSync, gunzipSync } from "node:zlib";

const runtimeRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(runtimeRoot, "../..");
const desktopRequire = createRequire(path.join(repoRoot, "desktop/package.json"));
const enginePackage = JSON.parse(fs.readFileSync(path.join(runtimeRoot, "engine/package.json"), "utf8"));
const commit = fs.readFileSync(path.join(runtimeRoot, "engine/COMMIT"), "utf8").trim();
assert.match(commit, /^[a-f0-9]{40}$/);
const version = `${enginePackage.version}-${commit.slice(0, 12)}`;
const outputDir = path.resolve(process.argv[2] || path.join(repoRoot, "data/rpr-fit-runtime-dist"));
const archivePath = path.join(outputDir, `rpr-fit-runtime-${version}.tgz`);
// Entries are already relative to the installed engine root; no prefix is stripped.
const stripPrefix = "";
const requiredEntries = [
  "engine/bin/rpr-fit.js",
  "engine/package.json",
  "engine/COMMIT",
  "engine/data/fonts/source-han-serif-sc-regular.json",
  "engine/data/fonts/fallback/LibertinusSerif-Regular.otf",
  "package.json",
  "package-lock.json",
  "node_modules/fontkit/package.json",
  "node_modules/mathjax-full/package.json",
];

function filesUnder(root, relative = "") {
  const result = [];
  for (const name of fs.readdirSync(path.join(root, relative)).sort()) {
    const entry = path.posix.join(relative, name);
    const stat = fs.lstatSync(path.join(root, entry));
    assert(!stat.isSymbolicLink(), `symbolic link in staging: ${entry}`);
    if (stat.isDirectory()) result.push(...filesUnder(root, entry));
    else {
      assert(stat.isFile(), `non-file in staging: ${entry}`);
      result.push(entry);
    }
  }
  return result;
}

function writeText(header, text, start, length) {
  assert(Buffer.byteLength(text) <= length, `USTAR field overflow: ${text}`);
  header.write(text, start, length, "utf8");
}

function writeOctal(header, value, start, length) {
  assert(Number.isSafeInteger(value) && value >= 0);
  writeText(header, `${value.toString(8).padStart(length - 1, "0")}\0`, start, length);
}

function tarHeader(entry, size) {
  let name = entry;
  let prefix = "";
  if (Buffer.byteLength(name) > 100) {
    const split = entry.lastIndexOf("/");
    prefix = entry.slice(0, split);
    name = entry.slice(split + 1);
  }
  const header = Buffer.alloc(512);
  writeText(header, name, 0, 100);
  writeOctal(header, entry.startsWith("engine/bin/") ? 0o755 : 0o644, 100, 8);
  writeOctal(header, 0, 108, 8); // uid
  writeOctal(header, 0, 116, 8); // gid
  writeOctal(header, size, 124, 12);
  writeOctal(header, 0, 136, 12); // mtime: independent of staging time/platform
  header.fill(0x20, 148, 156);
  header[156] = 0x30; // regular files only, even when source files share an inode
  writeText(header, "ustar\0", 257, 6);
  writeText(header, "00", 263, 2);
  writeText(header, prefix, 345, 155);
  const checksum = header.reduce((sum, byte) => sum + byte, 0);
  writeText(header, `${checksum.toString(8).padStart(6, "0")}\0 `, 148, 8);
  return header;
}

function createArchive(staging) {
  const chunks = [];
  for (const entry of filesUnder(staging).sort()) {
    const content = fs.readFileSync(path.join(staging, entry));
    chunks.push(tarHeader(entry, content.length), content);
    if (content.length % 512) chunks.push(Buffer.alloc(512 - content.length % 512));
  }
  chunks.push(Buffer.alloc(1024));
  // Node writes gzip with a zero mtime; no filename or other host metadata.
  return gzipSync(Buffer.concat(chunks), { level: 9 });
}

function readText(header, start, length) {
  return header.subarray(start, start + length).toString("utf8").replace(/\0.*$/s, "");
}

function readOctal(header, start, length) {
  const text = readText(header, start, length).trim();
  assert.match(text, /^[0-7]+$/, "invalid USTAR octal field");
  const value = Number.parseInt(text, 8);
  assert(Number.isSafeInteger(value), "USTAR size overflow");
  return value;
}

function inspectArchive(archive) {
  const tar = gunzipSync(archive);
  assert.equal(tar.length % 512, 0, "truncated tar block");
  const entries = [];
  const seen = new Set();
  let hardLinks = 0;
  let symbolicLinks = 0;
  let offset = 0;
  while (offset + 512 <= tar.length) {
    const header = tar.subarray(offset, offset + 512);
    if (header.every((byte) => byte === 0)) break;
    const storedChecksum = readOctal(header, 148, 8);
    const actualChecksum = header.reduce((sum, byte, index) => sum + (index >= 148 && index < 156 ? 32 : byte), 0);
    assert.equal(actualChecksum, storedChecksum, "tar header checksum mismatch");
    assert.equal(readText(header, 257, 6), "ustar", "expected standard USTAR");
    const prefix = readText(header, 345, 155);
    const name = [prefix, readText(header, 0, 100)].filter(Boolean).join("/");
    const typeflag = String.fromCharCode(header[156]);
    if (typeflag === "1") hardLinks++;
    if (typeflag === "2") symbolicLinks++;
    // Reject both POSIX and Windows absolute/ambiguous paths before extraction.
    assert(name && !name.startsWith("/") && !name.includes("\\") && !name.includes(":"), `unsafe tar path: ${name}`);
    assert(!name.split("/").some((part) => ["", ".", ".."].includes(part)), `tar path traversal: ${name}`);
    assert(!seen.has(name), `duplicate tar entry: ${name}`);
    seen.add(name);
    const size = readOctal(header, 124, 12);
    const dataOffset = offset + 512;
    assert(dataOffset + size <= tar.length, `truncated tar payload: ${name}`);
    entries.push({ name, size, typeflag, dataOffset });
    offset = dataOffset + Math.ceil(size / 512) * 512;
  }
  // These are explicit assertions against parsed headers, not the source tree.
  assert.equal(hardLinks, 0, "archive contains typeflag 1 (hard links)");
  assert.equal(symbolicLinks, 0, "archive contains typeflag 2 (symbolic links)");
  assert(entries.every(({ typeflag }) => typeflag === "0"), "archive contains non-regular entries");
  assert(tar.length - offset >= 1024 && tar.subarray(offset).every((byte) => byte === 0), "missing tar end blocks");
  for (const entry of requiredEntries) assert(seen.has(entry), `missing required entry: ${entry}`);
  return { tar, entries, hardLinks, symbolicLinks };
}

function runElectron(electronBin, args, cwd) {
  // Prevent host module search paths from masking missing archive dependencies.
  const env = { ...process.env, ELECTRON_RUN_AS_NODE: "1" };
  delete env.NODE_PATH;
  delete env.NODE_OPTIONS;
  const result = spawnSync(electronBin, args, {
    cwd, env, encoding: "utf8", timeout: 30_000, windowsHide: true,
  });
  if (result.error) throw result.error;
  return result;
}

function npmInvocation() {
  if (process.platform !== "win32") return { command: "npm", args: [] };
  for (const directory of (process.env.PATH || "").split(path.delimiter)) {
    const cli = path.join(directory, "node_modules", "npm", "bin", "npm-cli.js");
    if (fs.existsSync(cli)) return { command: process.execPath, args: [cli] };
  }
  throw new Error("Could not locate npm-cli.js in PATH for the production dependency install");
}

const electronBin = desktopRequire("electron");
const nodeProbe = runElectron(electronBin, ["-p", "process.versions.node"], runtimeRoot);
assert.equal(nodeProbe.status, 0, nodeProbe.stderr);
const nodeVersion = nodeProbe.stdout.trim();
assert.match(nodeVersion, /^\d+\.\d+\.\d+$/);
const [major, minor] = nodeVersion.split(".").map(Number);
assert(major > 22 || (major === 22 && minor >= 8), `Electron needs Node >=22.8.0, got ${nodeVersion}`);

const temporaryRoot = fs.mkdtempSync(path.join(os.tmpdir(), "retainpdf-rpr-pack-"));
try {
  const staging = path.join(temporaryRoot, "staging");
  fs.mkdirSync(path.join(staging, "engine/bin"), { recursive: true });
  for (const name of fs.readdirSync(path.join(runtimeRoot, "engine/bin")).sort()) {
    if (name.endsWith(".js")) fs.copyFileSync(path.join(runtimeRoot, "engine/bin", name), path.join(staging, "engine/bin", name));
  }
  for (const dir of ["src", "data/fonts"]) {
    fs.cpSync(path.join(runtimeRoot, "engine", dir), path.join(staging, "engine", dir), { recursive: true });
  }
  for (const name of ["package.json", "LICENSE", "COMMIT"]) {
    fs.copyFileSync(path.join(runtimeRoot, "engine", name), path.join(staging, "engine", name));
  }
  for (const name of ["package.json", "package-lock.json", "UPSTREAM"]) {
    fs.copyFileSync(path.join(runtimeRoot, name), path.join(staging, name));
  }
  const npm = npmInvocation();
  const install = spawnSync(npm.command, [
    ...npm.args, "ci", "--omit=dev", "--ignore-scripts", "--no-audit", "--no-fund",
  ], { cwd: staging, encoding: "utf8", timeout: 180_000, windowsHide: true });
  if (install.error) throw install.error;
  assert.equal(install.status, 0, `npm ci failed:\n${install.stdout}\n${install.stderr}`);
  // Remove bin shims/symlinks before traversing the freshly installed tree.
  for (const entry of ["node_modules/.bin", ...["es5", "ts", "components"].map((dir) => `node_modules/mathjax-full/${dir}`)]) {
    fs.rmSync(path.join(staging, entry), { recursive: true, force: true });
  }
  function prune(dir) {
    for (const name of fs.readdirSync(dir)) {
      const full = path.join(dir, name);
      const stat = fs.lstatSync(full);
      assert(!stat.isSymbolicLink(), `unexpected link: ${full}`);
      const redundantDir = /^(?:\.bin|test|tests|__tests__|doc|docs|example|examples|\.github)$/i.test(name);
      const redundantFile = /(?:\.d\.(?:ts|mts|cts)|\.map)$/i.test(name)
        || /^(?:readme|changelog|contributing|history)(?:\..*)?$/i.test(name);
      // Keep all LICENSE/NOTICE files, JSON metrics, font assets and runtime JS.
      if (stat.isDirectory() && redundantDir) fs.rmSync(full, { recursive: true });
      else if (stat.isDirectory()) prune(full);
      else if (redundantFile) fs.unlinkSync(full);
    }
  }
  prune(staging);

  const archive = createArchive(staging);
  // Parse the actual generated bytes, then extract only the validated payloads.
  const inspection = inspectArchive(archive);
  const { entries, tar } = inspection;
  const unpackedBytes = entries.reduce((sum, { size }) => sum + size, 0);
  const maxUnpackedBytes = Math.ceil((unpackedBytes * 1.25 + 16 * 1024 * 1024) / (1024 * 1024)) * 1024 * 1024;
  const extracted = path.join(temporaryRoot, "extracted");
  fs.mkdirSync(extracted);
  for (const { name, size, dataOffset } of entries) {
    const target = path.resolve(extracted, name);
    assert(target.startsWith(`${extracted}${path.sep}`), `unsafe extraction path: ${name}`);
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.writeFileSync(target, tar.subarray(dataOffset, dataOffset + size));
  }
  assert.equal(filesUnder(extracted).reduce((sum, name) => sum + fs.statSync(path.join(extracted, name)).size, 0), unpackedBytes);

  const inputPath = path.join(temporaryRoot, "invalid-input.json");
  fs.writeFileSync(inputPath, JSON.stringify({ schema: "pack_probe" }));
  const cliProbe = runElectron(electronBin, [
    path.join(extracted, "engine/bin/rpr-fit.js"), "--input", inputPath,
    "--out-dir", path.join(temporaryRoot, "probe-output"),
  ], extracted);
  assert.equal(cliProbe.status, 2, `expected CLI input rejection: ${cliProbe.stderr}`);
  assert.equal(JSON.parse(cliProbe.stderr).error, "input.schema must be rpr_fit_input_v1");

  // A CLI usage check alone does not load lazy MathJax or exercise fontkit.
  const dependencyProbe = runElectron(electronBin, ["-e", `
    const assert = require('node:assert/strict');
    const { createMathRenderer } = require('./engine/src/text/mathjax-node.js');
    const rendered = createMathRenderer().texToSVG('x^2+1', false);
    assert(rendered.ok && rendered.svg.includes('<svg'), JSON.stringify(rendered));
    const font = require('fontkit').openSync('./engine/data/fonts/fallback/LibertinusSerif-Regular.otf');
    assert(font.layout('RetainPDF').glyphs.length > 0);
    console.log(JSON.stringify({mathjax_svg: true, fontkit_glyphs: true, font: font.postscriptName}));
  `], extracted);
  assert.equal(dependencyProbe.status, 0, `dependency probe failed: ${dependencyProbe.stderr}`);

  // Publish locally only after all checks pass. No GitHub API calls are made.
  fs.mkdirSync(outputDir, { recursive: true });
  fs.writeFileSync(archivePath, archive);
  const metadata = {
    archive_path: archivePath,
    version,
    archive_sha256: crypto.createHash("sha256").update(fs.readFileSync(archivePath)).digest("hex"),
    archive_size: fs.statSync(archivePath).size,
    unpacked_bytes: unpackedBytes,
    max_unpacked_bytes: maxUnpackedBytes,
    strip_prefix: stripPrefix,
    required_entries: requiredEntries,
    entry_count: entries.length,
    hard_links: inspection.hardLinks,
    symbolic_links: inspection.symbolicLinks,
    path_validation: "passed",
    required_entries_validation: "passed",
    electron_probe: {
      executable: electronBin, node_version: nodeVersion,
      cli_exit_code: cliProbe.status, cli_stderr: cliProbe.stderr.trim(),
      dependency_exit_code: dependencyProbe.status, dependency_stdout: dependencyProbe.stdout.trim(),
    },
  };
  fs.writeFileSync(`${archivePath}.json`, `${JSON.stringify(metadata, null, 2)}\n`);
  console.log(JSON.stringify(metadata, null, 2));
} finally {
  fs.rmSync(temporaryRoot, { recursive: true, force: true });
}
