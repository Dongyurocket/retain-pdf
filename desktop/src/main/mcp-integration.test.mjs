import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const {
  BUILTIN_SKILLS_CATALOG,
  RETIRED_RETAINPDF_SKILL_IDS,
  createMcpIntegration,
  inspectLegacySkills,
  parseSkillFrontmatter,
} = require("./mcp-integration.js");
const { writeRuntimePorts } = require("./runtime-ports.js");

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const repoRoot = path.resolve(__dirname, "..", "..", "..");

function makeTempDir(prefix = "retainpdf-mcp-int-") {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function seedSkills(skillsDir, skillIds = BUILTIN_SKILLS_CATALOG.map((item) => item.id)) {
  fs.mkdirSync(skillsDir, { recursive: true });
  for (const id of skillIds) {
    const dir = path.join(skillsDir, id);
    fs.mkdirSync(path.join(dir, "references"), { recursive: true });
    fs.writeFileSync(
      path.join(dir, "SKILL.md"),
      `---\nname: ${id}\ndescription: Skill description for ${id}\n---\n\n# ${id} Title\n`,
      "utf8",
    );
    fs.writeFileSync(path.join(dir, "references", "guide.md"), "# Guide\n", "utf8");
  }
}

test("parseSkillFrontmatter parses single-line, quoted, and folded YAML fields", () => {
  const folded = [
    "---",
    'name: "retainpdf-translate"',
    "description: >-",
    "  First line of description",
    "  second line of description",
    "---",
    "",
    "# RetainPDF Translate",
  ].join("\n");
  const parsed = parseSkillFrontmatter(folded);
  assert.equal(parsed.name, "retainpdf-translate");
  assert.equal(parsed.description, "First line of description second line of description");
  assert.equal(parsed.heading, "RetainPDF Translate");
});

test("packaged mode resolves resources/retainpdf-mcp/server.cjs, 3 Lite skills, and leaks zero secrets", () => {
  const root = makeTempDir();
  const userData = path.join(root, "userData");
  const resourcesPath = path.join(root, "resources");
  const serverPath = path.join(resourcesPath, "retainpdf-mcp", "server.cjs");
  const skillsDir = path.join(resourcesPath, "skills");
  fs.mkdirSync(path.dirname(serverPath), { recursive: true });
  fs.writeFileSync(serverPath, "// bundled mcp", "utf8");
  // Even if retired skill exists on disk, Lite catalog excludes it.
  seedSkills(skillsDir, [...BUILTIN_SKILLS_CATALOG.map((item) => item.id), "retainpdf-library-and-qa"]);

  const runtimePortsPath = path.join(userData, "runtime-ports.json");
  writeRuntimePorts(runtimePortsPath, { apiPort: 41234 });

  // Write a fake desktop-config.json with ciphertext & secret strings in userData to prove it is never read.
  fs.writeFileSync(
    path.join(userData, "desktop-config.json"),
    JSON.stringify({
      paddleToken: "safe:v1:encrypted-paddle",
      modelApiKey: "sk-live-secret-must-never-leak",
    }),
    "utf8",
  );

  const integration = createMcpIntegration(
    { isPackaged: true, getPath: () => userData },
    {
      resourcesPath,
      execPath: "C:\\Program Files\\RetainPDF Lite\\RetainPDF Lite.exe",
      resolveApiBase: () => "http://127.0.0.1:41234",
      resolveRuntimePortsPath: () => runtimePortsPath,
    },
  );

  const info = integration.getMcpIntegrationInfo();
  assert.equal(info.isPackaged, true);
  assert.equal(info.apiBase, "http://127.0.0.1:41234");
  assert.equal(info.runtimePortsPath, runtimePortsPath);
  assert.equal(info.executablePath, "C:\\Program Files\\RetainPDF Lite\\RetainPDF Lite.exe");
  assert.equal(info.nodeServerPath, serverPath);
  assert.equal(info.nodeServerReady, true);
  assert.equal(info.pythonServerPath, "");
  assert.equal(info.skillsDir, skillsDir);
  assert.equal(info.skillsReady, true);
  assert.equal(info.skills.length, 3);
  assert.deepEqual(
    info.skills.map((item) => item.id),
    ["retainpdf-translate", "retainpdf-quality-and-rerender", "retainpdf-ops-and-glossary"],
  );
  assert.equal(info.skills[0].title, "全流程翻译");
  assert.match(info.skills[0].description, /Skill description for retainpdf-translate/);

  const serialized = JSON.stringify(info);
  assert.equal(serialized.includes("safe:v1:"), false);
  assert.equal(serialized.includes("sk-live-secret"), false);
  assert.equal(serialized.includes("paddleToken"), false);
});

test("dev mode resolves repo paths, falls back to built-in 3-skill Lite catalog when skills missing", () => {
  const root = makeTempDir();
  const fakeRepoRoot = path.join(root, "repo");
  const appRoot = path.join(fakeRepoRoot, "desktop");
  const userData = path.join(root, "userData");
  fs.mkdirSync(path.join(fakeRepoRoot, "mcp"), { recursive: true });
  fs.writeFileSync(path.join(fakeRepoRoot, "mcp", "retainpdf_mcp.py"), "# py mcp", "utf8");

  const integration = createMcpIntegration(
    { isPackaged: false, getPath: () => userData },
    {
      appRoot,
      repoRoot: fakeRepoRoot,
      execPath: "C:\\dev\\electron.exe",
      resolveApiBase: () => "http://127.0.0.1:41000",
    },
  );

  const info = integration.getMcpIntegrationInfo();
  assert.equal(info.isPackaged, false);
  assert.equal(info.nodeServerReady, false);
  assert.equal(info.nodeServerPath, path.join(fakeRepoRoot, "mcp", "node", "dist", "server.cjs"));
  assert.equal(info.pythonServerPath, path.join(fakeRepoRoot, "mcp", "retainpdf_mcp.py"));
  assert.equal(info.skillsReady, false);
  assert.equal(info.skills.length, 3);
  assert.deepEqual(
    info.skills.map((item) => item.id),
    BUILTIN_SKILLS_CATALOG.map((item) => item.id),
  );
});

test("openSkillsDirectory invokes openPath when directory exists and throws when missing", async () => {
  const root = makeTempDir();
  const resourcesPath = path.join(root, "resources");
  const skillsDir = path.join(resourcesPath, "skills");
  const opened = [];

  const integration = createMcpIntegration(
    { isPackaged: true, getPath: () => root },
    {
      resourcesPath,
      openPath: async (target) => {
        opened.push(target);
        return "";
      },
    },
  );

  await assert.rejects(() => integration.openSkillsDirectory(), /未找到 Skills 目录/);

  seedSkills(skillsDir);
  const result = await integration.openSkillsDirectory();
  assert.deepEqual(result, { ok: true, skillsDir });
  assert.deepEqual(opened, [skillsDir]);
});

test("installMcpSkills copies 3 Lite skills to allowlisted targets, skips existing unless force=true, and rejects unsafe targets", () => {
  const root = makeTempDir();
  const resourcesPath = path.join(root, "resources");
  const homeDir = path.join(root, "home");
  const skillsDir = path.join(resourcesPath, "skills");
  seedSkills(skillsDir, [...BUILTIN_SKILLS_CATALOG.map((item) => item.id), "retainpdf-library-and-qa"]);
  // Add a temp junk file that should be ignored during copy.
  fs.writeFileSync(path.join(skillsDir, "retainpdf-translate", ".DS_Store"), "junk", "utf8");

  const integration = createMcpIntegration(
    { isPackaged: true, getPath: () => root },
    { resourcesPath, homeDir },
  );

  assert.throws(() => integration.installMcpSkills({ target: "../outside" }), /不支持/);
  assert.throws(() => integration.installMcpSkills({ target: "custom" }), /不支持/);
  assert.throws(() => integration.installMcpSkills({}), /不支持/);

  const first = integration.installMcpSkills({ target: "antigravity" });
  assert.equal(first.target, "antigravity");
  assert.equal(first.targetDir, path.join(homeDir, ".agents", "skills"));
  assert.equal(first.installed.length, 3);
  assert.deepEqual(first.skipped, []);
  assert.equal(
    fs.existsSync(path.join(first.targetDir, "retainpdf-translate", "SKILL.md")),
    true,
  );
  assert.equal(
    fs.existsSync(path.join(first.targetDir, "retainpdf-library-and-qa")),
    false,
  );
  assert.equal(
    fs.existsSync(path.join(first.targetDir, "retainpdf-translate", "references", "guide.md")),
    true,
  );
  assert.equal(
    fs.existsSync(path.join(first.targetDir, "retainpdf-translate", ".DS_Store")),
    false,
  );

  // Second install without force skips all 3 existing directories.
  fs.writeFileSync(
    path.join(first.targetDir, "retainpdf-translate", "custom-marker.txt"),
    "keep",
    "utf8",
  );
  const second = integration.installMcpSkills({ target: "antigravity", force: false });
  assert.deepEqual(second.installed, []);
  assert.equal(second.skipped.length, 3);
  assert.equal(
    fs.existsSync(path.join(first.targetDir, "retainpdf-translate", "custom-marker.txt")),
    true,
  );

  // Force reinstall replaces cleanly.
  const forced = integration.installMcpSkills({ target: "antigravity", force: true });
  assert.equal(forced.installed.length, 3);
  assert.deepEqual(forced.skipped, []);
  assert.equal(
    fs.existsSync(path.join(first.targetDir, "retainpdf-translate", "custom-marker.txt")),
    false,
  );

  // Verify claude & codex target mappings.
  const claude = integration.installMcpSkills({ target: "claude" });
  assert.equal(claude.targetDir, path.join(homeDir, ".claude", "skills"));
  assert.equal(claude.installed.length, 3);

  const codex = integration.installMcpSkills({ target: "codex" });
  assert.equal(codex.targetDir, path.join(homeDir, ".codex", "skills"));
  assert.equal(codex.installed.length, 3);
});

test("legacy retainpdf-library-and-qa detection/cleanup is strictly scoped and never touches PaperQuay, symlinks, or user-modified skills", () => {
  const root = makeTempDir("retainpdf-legacy-skills-");
  const resourcesPath = path.join(root, "resources");
  const homeDir = path.join(root, "home");
  const skillsDir = path.join(resourcesPath, "skills");
  seedSkills(skillsDir);

  const targetDir = path.join(homeDir, ".agents", "skills");
  fs.mkdirSync(targetDir, { recursive: true });

  // Seed a PaperQuay skill that must NEVER be inspected as legacy or deleted.
  const pqSkillDir = path.join(targetDir, "paperquay-knowledge-search");
  fs.mkdirSync(pqSkillDir, { recursive: true });
  fs.writeFileSync(path.join(pqSkillDir, "SKILL.md"), "# PaperQuay Skill\n", "utf8");

  const integration = createMcpIntegration(
    { isPackaged: true, getPath: () => root },
    { resourcesPath, homeDir },
  );

  // Case 1: Official v5.2.0 retainpdf-library-and-qa copy (when repo still has it, or using exact fixture if removed later).
  const repoLegacySkillMd = path.join(repoRoot, "skills", "retainpdf-library-and-qa", "SKILL.md");
  const legacyDir = path.join(targetDir, "retainpdf-library-and-qa");
  assert.deepEqual(RETIRED_RETAINPDF_SKILL_IDS, ["retainpdf-library-and-qa"]);

  if (fs.existsSync(repoLegacySkillMd)) {
    fs.mkdirSync(legacyDir, { recursive: true });
    fs.copyFileSync(repoLegacySkillMd, path.join(legacyDir, "SKILL.md"));

    // Without pruneLegacy: detected as official & removable, but NOT deleted.
    const detectedOnly = integration.installMcpSkills({ target: "antigravity" });
    assert.equal(detectedOnly.legacyDetected.length, 1);
    assert.equal(detectedOnly.legacyDetected[0].id, "retainpdf-library-and-qa");
    assert.equal(detectedOnly.legacyDetected[0].status, "official");
    assert.equal(detectedOnly.legacyDetected[0].removable, true);
    assert.deepEqual(detectedOnly.legacyRemoved, []);
    assert.equal(fs.existsSync(legacyDir), true);
    assert.equal(fs.existsSync(pqSkillDir), true);

    // With pruneLegacy=true: official copy is removed, PaperQuay skill remains untouched.
    const pruned = integration.installMcpSkills({ target: "antigravity", pruneLegacy: true });
    assert.deepEqual(pruned.legacyRemoved, ["retainpdf-library-and-qa"]);
    assert.equal(fs.existsSync(legacyDir), false);
    assert.equal(fs.existsSync(pqSkillDir), true);
  }

  // Case 2: User-modified retainpdf-library-and-qa is NEVER removed even with pruneLegacy=true.
  fs.mkdirSync(legacyDir, { recursive: true });
  fs.writeFileSync(path.join(legacyDir, "SKILL.md"), "# User customized legacy skill\n", "utf8");
  const modifiedResult = integration.installMcpSkills({ target: "antigravity", pruneLegacy: true });
  assert.equal(modifiedResult.legacyDetected.length, 1);
  assert.equal(modifiedResult.legacyDetected[0].status, "modified");
  assert.equal(modifiedResult.legacyDetected[0].removable, false);
  assert.deepEqual(modifiedResult.legacyRemoved, []);
  assert.equal(fs.existsSync(legacyDir), true);
  assert.equal(fs.existsSync(pqSkillDir), true);
  fs.rmSync(legacyDir, { recursive: true, force: true });

  // Case 3: Symlinked retainpdf-library-and-qa is NEVER removed even with pruneLegacy=true.
  const externalTarget = path.join(root, "external-legacy-skill");
  fs.mkdirSync(externalTarget, { recursive: true });
  fs.writeFileSync(path.join(externalTarget, "SKILL.md"), "# Linked target\n", "utf8");
  let symlinkCreated = false;
  try {
    fs.symlinkSync(externalTarget, legacyDir, process.platform === "win32" ? "junction" : "dir");
    symlinkCreated = true;
  } catch {
    symlinkCreated = false;
  }
  if (symlinkCreated) {
    const inspected = inspectLegacySkills(targetDir);
    assert.equal(inspected.length, 1);
    assert.equal(inspected[0].status, "symlink");
    assert.equal(inspected[0].removable, false);

    const symlinkResult = integration.installMcpSkills({ target: "antigravity", pruneLegacy: true });
    assert.deepEqual(symlinkResult.legacyRemoved, []);
    assert.equal(fs.lstatSync(legacyDir).isSymbolicLink(), true);
    assert.equal(fs.existsSync(path.join(externalTarget, "SKILL.md")), true);
  }
  assert.equal(fs.existsSync(pqSkillDir), true);
});
