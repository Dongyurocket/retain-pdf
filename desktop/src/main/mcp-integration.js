const fs = require("fs");
const os = require("os");
const path = require("path");
const { readRuntimePorts } = require("./runtime-ports");

const SKILL_DIR_PATTERN = /^retainpdf-[a-z0-9-]+$/;
const IGNORED_COPY_NAMES = new Set([".DS_Store", "Thumbs.db", "__pycache__"]);

const BUILTIN_SKILLS_CATALOG = Object.freeze([
  {
    id: "retainpdf-translate",
    title: "全流程翻译",
    description:
      "端到端翻译学术论文、技术书籍与扫描件，支持术语表、批量提交、排版引擎切换及译文/双语对照/Markdown 导出。",
  },
  {
    id: "retainpdf-quality-and-rerender",
    title: "质量修复与原地重渲染",
    description:
      "诊断翻译失败或排版瑕疵，支持单块重放、跳过缓存重翻、零成本原地重渲染及页级视觉核验。",
  },
  {
    id: "retainpdf-library-and-qa",
    title: "文献检索与多轮问答",
    description:
      "跨书全文检索、分段读取双语对照与块坐标，整理文档标签、合集与收藏摘录，并进行带引用锚点的多轮问答。",
  },
  {
    id: "retainpdf-ops-and-glossary",
    title: "术语表与运维",
    description:
      "维护专业术语表导入导出、独立 OCR 结构提取、供应商凭证校验、可选运行资产下载及确认门控清理。",
  },
]);

const BUILTIN_SKILLS_BY_ID = new Map(
  BUILTIN_SKILLS_CATALOG.map((entry, index) => [entry.id, { ...entry, order: index }]),
);

const SKILL_INSTALL_TARGETS = Object.freeze({
  antigravity: [".agents", "skills"],
  claude: [".claude", "skills"],
  codex: [".codex", "skills"],
});

function parseSkillFrontmatter(text) {
  const normalized = String(text || "").replace(/\r\n/g, "\n");
  const fields = {};
  let body = normalized;

  if (normalized.startsWith("---\n")) {
    const endIdx = normalized.indexOf("\n---", 4);
    if (endIdx !== -1) {
      const block = normalized.slice(4, endIdx);
      body = normalized.slice(endIdx + 4);
      const lines = block.split("\n");
      for (let i = 0; i < lines.length; i += 1) {
        const rawLine = lines[i];
        if (!rawLine.trim() || rawLine.trimStart().startsWith("#")) {
          continue;
        }
        const colonIdx = rawLine.indexOf(":");
        if (colonIdx <= 0 || rawLine.startsWith(" ")) {
          continue;
        }
        const key = rawLine.slice(0, colonIdx).trim();
        let value = rawLine.slice(colonIdx + 1).trim();
        if (!key) {
          continue;
        }
        if (value === ">" || value === "|" || value === ">-" || value === "|-") {
          const folded = value.startsWith(">");
          const parts = [];
          while (i + 1 < lines.length && (lines[i + 1].startsWith(" ") || !lines[i + 1].trim())) {
            i += 1;
            parts.push(lines[i].trim());
          }
          value = (folded ? parts.filter(Boolean).join(" ") : parts.join("\n")).trim();
        } else if (
          value.length >= 2 &&
          ((value.startsWith('"') && value.endsWith('"')) ||
            (value.startsWith("'") && value.endsWith("'")))
        ) {
          value = value.slice(1, -1);
        }
        fields[key] = value;
      }
    }
  }

  const headingMatch = body.match(/^#\s+(.+?)\s*$/m);
  return {
    name: typeof fields.name === "string" ? fields.name.trim() : "",
    description: typeof fields.description === "string" ? fields.description.trim() : "",
    heading: headingMatch ? headingMatch[1].trim() : "",
  };
}

function listSkillDirectories(skillsDir) {
  if (!skillsDir || !fs.existsSync(skillsDir)) {
    return [];
  }
  let stat;
  try {
    stat = fs.statSync(skillsDir);
  } catch (_err) {
    return [];
  }
  if (!stat.isDirectory()) {
    return [];
  }
  const entries = fs.readdirSync(skillsDir, { withFileTypes: true });
  return entries
    .filter((entry) => entry.isDirectory() && SKILL_DIR_PATTERN.test(entry.name))
    .map((entry) => ({
      dirName: entry.name,
      dirPath: path.join(skillsDir, entry.name),
      skillMdPath: path.join(skillsDir, entry.name, "SKILL.md"),
    }))
    .filter((item) => fs.existsSync(item.skillMdPath))
    .sort((a, b) => {
      const orderA = BUILTIN_SKILLS_BY_ID.get(a.dirName)?.order ?? 999;
      const orderB = BUILTIN_SKILLS_BY_ID.get(b.dirName)?.order ?? 999;
      if (orderA !== orderB) {
        return orderA - orderB;
      }
      return a.dirName.localeCompare(b.dirName);
    });
}

function loadSkillsCatalog(skillsDir) {
  const discovered = listSkillDirectories(skillsDir);
  if (discovered.length === 0) {
    return {
      skillsReady: false,
      skills: BUILTIN_SKILLS_CATALOG.map((item) => ({
        id: item.id,
        title: item.title,
        description: item.description,
      })),
    };
  }
  const skills = discovered.map((item) => {
    let parsed = { name: "", description: "", heading: "" };
    try {
      parsed = parseSkillFrontmatter(fs.readFileSync(item.skillMdPath, "utf8"));
    } catch (_err) {
      // Fallback to built-in catalog metadata below.
    }
    const id = parsed.name || item.dirName;
    const builtin = BUILTIN_SKILLS_BY_ID.get(id) || BUILTIN_SKILLS_BY_ID.get(item.dirName);
    return {
      id,
      title: builtin?.title || parsed.heading || id,
      description: parsed.description || builtin?.description || "",
    };
  });
  return {
    skillsReady: true,
    skills,
  };
}

function resolveInstallTargetDir(target, homeDir) {
  const normalizedTarget = typeof target === "string" ? target.trim().toLowerCase() : "";
  const segments = SKILL_INSTALL_TARGETS[normalizedTarget];
  if (!segments) {
    throw new Error(`不支持的 Skills 安装目标：${target || "空"}`);
  }
  const resolvedHome = path.resolve(homeDir || os.homedir());
  const targetDir = path.resolve(resolvedHome, ...segments);
  const rel = path.relative(resolvedHome, targetDir);
  if (!rel || rel.startsWith("..") || path.isAbsolute(rel)) {
    throw new Error("目标安装路径校验失败");
  }
  return { normalizedTarget, targetDir };
}

function pathExistsOrSymlink(targetPath) {
  try {
    fs.lstatSync(targetPath);
    return true;
  } catch (_err) {
    return false;
  }
}

function shouldCopySkillEntry(sourcePath) {
  const base = path.basename(sourcePath);
  if (IGNORED_COPY_NAMES.has(base) || base.endsWith(".pyc") || base.endsWith(".tmp")) {
    return false;
  }
  return true;
}

function createMcpIntegration(app, options = {}) {
  const appRoot = options.appRoot || path.resolve(__dirname, "..", "..");
  const repoRoot = options.repoRoot || path.resolve(appRoot, "..");
  const getResourcesPath = () =>
    typeof options.resourcesPath === "string" ? options.resourcesPath : (process.resourcesPath || "");
  const getExecPath = () =>
    typeof options.execPath === "string" ? options.execPath : process.execPath;
  const getHomeDir = () =>
    typeof options.homeDir === "string" ? options.homeDir : os.homedir();
  const resolveApiBase = typeof options.resolveApiBase === "function" ? options.resolveApiBase : () => "";
  const resolveRuntimePortsPath =
    typeof options.resolveRuntimePortsPath === "function"
      ? options.resolveRuntimePortsPath
      : () => path.join(app.getPath("userData"), "runtime-ports.json");
  const openPath = typeof options.openPath === "function" ? options.openPath : null;

  function resolveNodeServerPath() {
    if (app.isPackaged) {
      return path.join(getResourcesPath(), "retainpdf-mcp", "server.cjs");
    }
    const repoDist = path.join(repoRoot, "mcp", "node", "dist", "server.cjs");
    if (fs.existsSync(repoDist)) {
      return repoDist;
    }
    const stagedDist = path.join(appRoot, "app", "retainpdf-mcp", "server.cjs");
    if (fs.existsSync(stagedDist)) {
      return stagedDist;
    }
    return repoDist;
  }

  function resolvePythonServerPath() {
    if (app.isPackaged) {
      return "";
    }
    const candidate = path.join(repoRoot, "mcp", "retainpdf_mcp.py");
    return fs.existsSync(candidate) ? candidate : "";
  }

  function resolveSkillsDir() {
    if (app.isPackaged) {
      return path.join(getResourcesPath(), "skills");
    }
    const repoSkills = path.join(repoRoot, "skills");
    if (fs.existsSync(repoSkills)) {
      return repoSkills;
    }
    const stagedSkills = path.join(appRoot, "app", "skills");
    if (fs.existsSync(stagedSkills)) {
      return stagedSkills;
    }
    return repoSkills;
  }

  function getMcpIntegrationInfo() {
    const runtimePortsPath = resolveRuntimePortsPath();
    let apiBase = String(resolveApiBase() || "").trim();
    if (!apiBase && runtimePortsPath) {
      apiBase = readRuntimePorts(runtimePortsPath)?.apiBase || "";
    }
    const nodeServerPath = resolveNodeServerPath();
    const nodeServerReady = Boolean(nodeServerPath && fs.existsSync(nodeServerPath));
    const pythonServerPath = resolvePythonServerPath();
    const skillsDir = resolveSkillsDir();
    const { skillsReady, skills } = loadSkillsCatalog(skillsDir);

    // Strictly return allowlisted non-secret fields only (ADR-0008).
    return {
      isPackaged: Boolean(app.isPackaged),
      apiBase,
      runtimePortsPath,
      executablePath: getExecPath(),
      nodeServerPath,
      nodeServerReady,
      pythonServerPath,
      skillsDir,
      skillsReady,
      skills,
    };
  }

  async function openSkillsDirectory() {
    const skillsDir = resolveSkillsDir();
    if (!skillsDir || !fs.existsSync(skillsDir) || !fs.statSync(skillsDir).isDirectory()) {
      throw new Error(`未找到 Skills 目录：${skillsDir}`);
    }
    if (!openPath) {
      throw new Error("当前环境不支持打开本地目录");
    }
    const result = await openPath(skillsDir);
    if (result) {
      throw new Error(result);
    }
    return { ok: true, skillsDir };
  }

  function installMcpSkills(args = {}) {
    const { normalizedTarget, targetDir } = resolveInstallTargetDir(args?.target, getHomeDir());
    const force = Boolean(args?.force);
    const skillsDir = resolveSkillsDir();
    const discovered = listSkillDirectories(skillsDir);
    if (discovered.length === 0) {
      throw new Error(`未找到可安装的 RetainPDF Skills 目录：${skillsDir}`);
    }

    fs.mkdirSync(targetDir, { recursive: true });
    const resolvedTargetDir = path.resolve(targetDir);
    const installed = [];
    const skipped = [];

    for (const item of discovered) {
      const destDir = path.resolve(resolvedTargetDir, item.dirName);
      if (path.dirname(destDir) !== resolvedTargetDir) {
        throw new Error(`非法技能目标路径：${item.dirName}`);
      }
      if (pathExistsOrSymlink(destDir)) {
        if (!force) {
          skipped.push(item.dirName);
          continue;
        }
        fs.rmSync(destDir, { recursive: true, force: true });
      }
      fs.cpSync(item.dirPath, destDir, {
        recursive: true,
        force: true,
        filter: shouldCopySkillEntry,
      });
      installed.push(item.dirName);
    }

    return {
      target: normalizedTarget,
      targetDir: resolvedTargetDir,
      installed,
      skipped,
    };
  }

  return {
    getMcpIntegrationInfo,
    openSkillsDirectory,
    installMcpSkills,
  };
}

module.exports = {
  BUILTIN_SKILLS_CATALOG,
  SKILL_INSTALL_TARGETS,
  createMcpIntegration,
  loadSkillsCatalog,
  parseSkillFrontmatter,
  resolveInstallTargetDir,
};
