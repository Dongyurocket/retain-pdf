import fs from "fs";
import path from "path";
import { spawnSync } from "child_process";
import { fileURLToPath } from "url";
import { createRequire } from "node:module";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const desktopRoot = path.resolve(__dirname, "..");
const repoRoot = path.resolve(desktopRoot, "..");
const versionFile = path.join(repoRoot, "VERSION");
const frontendRoot = path.join(repoRoot, "frontend");
const backendRoot = path.join(repoRoot, "backend");
const desktopSrcRoot = path.join(desktopRoot, "src");
const desktopRuntimeRoot = path.join(desktopSrcRoot, "runtime");
const targetPlatform = process.env.RETAIN_PDF_DESKTOP_PLATFORM || process.platform;
const allowBundledMacPython = process.env.RETAIN_PDF_BUNDLE_MAC_PYTHON === "1";
const skipBundledRuntimeVerification = process.env.RETAIN_PDF_SKIP_BUNDLED_RUNTIME_VERIFICATION === "1";
const frontendOnly = process.argv.includes("--frontend-only");
const appRoot = path.join(desktopRoot, "app");
const outputFrontendRoot = path.join(appRoot, "frontend");
const outputBackendRoot = path.join(appRoot, "backend");
const outputMcpRoot = path.join(appRoot, "retainpdf-mcp");
const outputSkillsRoot = path.join(appRoot, "skills");
const mcpNodeRoot = path.join(repoRoot, "mcp", "node");
const mcpBuildScript = path.join(mcpNodeRoot, "build.mjs");
const mcpDistServerPath = path.join(mcpNodeRoot, "dist", "server.cjs");
const skillsSrcRoot = path.join(repoRoot, "skills");
const outputFrontendVendorRoot = path.join(outputFrontendRoot, "vendor");
const bundledFontsRoot = path.join(outputBackendRoot, "fonts");
const buildRoot = path.join(desktopRoot, "build");
const linuxIconsRoot = path.join(buildRoot, "icons");
const desktopIconSource = path.join(desktopRoot, "assets", "RetainPDF-logo.png");
const desktopPackagePath = path.join(desktopRoot, "package.json");
const desktopPackage = JSON.parse(fs.readFileSync(desktopPackagePath, "utf8"));

// The optional rpr_fit engine uses Electron as Node, including in packaged apps.
const require = createRequire(import.meta.url);
const electronBin = require("electron");
const nodeProbe = spawnSync(electronBin, ["-p", "process.versions.node"], {
  env: { ...process.env, ELECTRON_RUN_AS_NODE: "1" },
  encoding: "utf8",
  timeout: 30_000,
  windowsHide: true,
});
const nodeVersion = nodeProbe.stdout?.trim() || "";
const nodeParts = /^([0-9]+)\.([0-9]+)\.([0-9]+)$/.exec(nodeVersion);
if (nodeProbe.status !== 0 || !nodeParts
  || Number(nodeParts[1]) < 22
  || (Number(nodeParts[1]) === 22 && Number(nodeParts[2]) < 8)) {
  throw new Error(`Electron must run as Node >=22.8.0; got ${nodeVersion || "no version"}: ${nodeProbe.error?.message || nodeProbe.stderr || ""}`);
}
console.log(`[prepare-app] Electron Node runtime verified: ${nodeVersion}`);

function normalizeTargetPlatformName(platform = targetPlatform) {
  if (platform === "darwin" || platform === "mac") {
    return "mac";
  }
  if (platform === "win32" || platform === "windows") {
    return "windows";
  }
  if (platform === "linux") {
    return "linux";
  }
  throw new Error(`unsupported desktop target platform: ${platform}`);
}

const targetPlatformName = normalizeTargetPlatformName();

function resolvePlatformRuntimeDir(platformName = targetPlatformName) {
  return path.join(desktopRuntimeRoot, platformName);
}

function resolveRuntimeCandidate(relativePath) {
  const platformRoot = resolvePlatformRuntimeDir();
  const desktopCandidate = path.join(platformRoot, relativePath);
  if (fs.existsSync(desktopCandidate)) {
    return desktopCandidate;
  }

  if (targetPlatformName === "mac" && relativePath === "python" && allowBundledMacPython) {
    return desktopCandidate;
  }

  const legacyCandidates = {
    "python": path.join(backendRoot, "python"),
    "typst": {
      win32: path.join(backendRoot, "typst-win32"),
      darwin: path.join(backendRoot, "typst-darwin"),
      linux: path.join(backendRoot, "typst-linux"),
    }[targetPlatform],
  };

  const legacyCandidate = legacyCandidates[relativePath];
  return legacyCandidate && fs.existsSync(legacyCandidate) ? legacyCandidate : desktopCandidate;
}

function resolveSharedRuntimePath(relativePath) {
  const desktopCandidate = path.join(desktopRuntimeRoot, "shared", relativePath);
  if (fs.existsSync(desktopCandidate)) {
    return desktopCandidate;
  }
  const legacyCandidates = {
    "typst-packages": path.join(backendRoot, "typst-packages"),
    "fonts": [
      path.join(backendRoot, "fonts"),
      path.join(desktopRoot, "assets", "fonts"),
    ],
  };
  const legacyCandidate = legacyCandidates[relativePath];
  if (Array.isArray(legacyCandidate)) {
    const match = legacyCandidate.find((candidate) => fs.existsSync(candidate));
    return match || desktopCandidate;
  }
  return legacyCandidate && fs.existsSync(legacyCandidate) ? legacyCandidate : desktopCandidate;
}

function resolveSharedRuntimePaths(relativePath) {
  const candidates = [];
  const desktopCandidate = path.join(desktopRuntimeRoot, "shared", relativePath);
  if (fs.existsSync(desktopCandidate)) {
    candidates.push(desktopCandidate);
  }
  if (relativePath === "fonts") {
    for (const candidate of [
      path.join(backendRoot, "fonts"),
      path.join(desktopRoot, "assets", "fonts"),
    ]) {
      if (fs.existsSync(candidate)) {
        candidates.push(candidate);
      }
    }
  } else {
    const legacyCandidate = resolveSharedRuntimePath(relativePath);
    if (legacyCandidate !== desktopCandidate && fs.existsSync(legacyCandidate)) {
      candidates.push(legacyCandidate);
    }
  }
  return [...new Set(candidates)];
}

function copyRuntimeTree(from, to, options = {}) {
  const dereference = options.dereference === true;
  fs.cpSync(from, to, {
    recursive: true,
    force: true,
    dereference,
  });
}

function rewriteAbsoluteSymlinksWithinRoot(root, sourceRoot) {
  if (!fs.existsSync(root) || !fs.existsSync(sourceRoot)) {
    return;
  }
  const normalizedRoot = path.resolve(root);
  const normalizedSourceRoot = path.resolve(sourceRoot);

  function visit(currentPath) {
    const entries = fs.readdirSync(currentPath, { withFileTypes: true });
    for (const entry of entries) {
      const entryPath = path.join(currentPath, entry.name);
      const stats = fs.lstatSync(entryPath);
      if (stats.isSymbolicLink()) {
        const target = fs.readlinkSync(entryPath);
        if (!path.isAbsolute(target)) {
          continue;
        }
        const normalizedTarget = path.normalize(target);
        if (!normalizedTarget.startsWith(normalizedSourceRoot + path.sep)
          && normalizedTarget !== normalizedSourceRoot) {
          continue;
        }
        const suffix = path.relative(normalizedSourceRoot, normalizedTarget);
        const replacementTarget = path.join(normalizedRoot, suffix);
        const relativeTarget = path.relative(path.dirname(entryPath), replacementTarget) || ".";
        fs.unlinkSync(entryPath);
        fs.symlinkSync(relativeTarget, entryPath);
        continue;
      }
      if (stats.isDirectory()) {
        visit(entryPath);
      }
    }
  }

  visit(normalizedRoot);
}

function pruneBundledMacPythonRuntime(root) {
  if (!fs.existsSync(root)) {
    return;
  }
  const frameworkVersionsRoot = path.join(root, "Frameworks", "Python.framework", "Versions");
  const libRoot = path.join(root, "lib");
  const pythonLibDir = fs.existsSync(libRoot)
    ? fs.readdirSync(libRoot).find((entry) => /^python\d+\.\d+$/.test(entry))
    : null;
  const expectedFrameworkVersion = pythonLibDir
    ? pythonLibDir.replace(/^python/, "")
    : "";
  const removalTargets = [
    path.join(root, "Frameworks", "Python.framework", "Headers"),
    path.join(root, "Frameworks", "Python.framework", "Versions", "Current", "Frameworks", "Tk.framework"),
    path.join(root, "Frameworks", "Python.framework", "Versions", "Current", "Frameworks", "Tcl.framework"),
    path.join(root, "Frameworks", "Python.framework", "Versions", "Current", "Headers"),
    path.join(root, "Frameworks", "Python.framework", "Versions", "Current", "share", "doc"),
  ];
  if (pythonLibDir) {
    const sitePackagesRoot = path.join(libRoot, pythonLibDir, "site-packages");
    removalTargets.push(
      path.join(libRoot, pythonLibDir, "ensurepip"),
      path.join(sitePackagesRoot, "pip"),
      path.join(sitePackagesRoot, "setuptools"),
      path.join(sitePackagesRoot, "pkg_resources"),
    );
    if (fs.existsSync(sitePackagesRoot)) {
      for (const entry of fs.readdirSync(sitePackagesRoot)) {
        if (/^(pip|setuptools)-.+\.dist-info$/.test(entry)) {
          removalTargets.push(path.join(sitePackagesRoot, entry));
        }
      }
    }
  }
  for (const target of removalTargets) {
    fs.rmSync(target, { recursive: true, force: true });
  }

  const removableFiles = [
    path.join(root, "bin", "2to3"),
    path.join(root, "bin", "idle3"),
    path.join(root, "bin", "pydoc3"),
    path.join(root, "bin", "python3-config"),
  ];
  for (const target of removableFiles) {
    fs.rmSync(target, { force: true });
  }

  if (fs.existsSync(frameworkVersionsRoot)) {
    for (const entry of fs.readdirSync(frameworkVersionsRoot, { withFileTypes: true })) {
      if (!entry.isDirectory()) {
        continue;
      }
      if (entry.name === "Current" || entry.name === expectedFrameworkVersion) {
        continue;
      }
      fs.rmSync(path.join(frameworkVersionsRoot, entry.name), { recursive: true, force: true });
    }
    if (expectedFrameworkVersion) {
      const currentLink = path.join(frameworkVersionsRoot, "Current");
      fs.rmSync(currentLink, { recursive: true, force: true });
      fs.symlinkSync(expectedFrameworkVersion, currentLink);
    }
  }

  function pruneTree(currentPath) {
    if (!fs.existsSync(currentPath)) {
      return;
    }
    const entries = fs.readdirSync(currentPath, { withFileTypes: true });
    for (const entry of entries) {
      const entryPath = path.join(currentPath, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === "__pycache__" || entry.name === "test" || entry.name === "tests") {
          fs.rmSync(entryPath, { recursive: true, force: true });
          continue;
        }
        pruneTree(entryPath);
      }
    }
  }

  pruneTree(root);
}

const embeddedPythonRoot = resolveRuntimeCandidate("python");
const bundledTypstRoot = resolveRuntimeCandidate("typst");
const typstPackagesRoot = resolveSharedRuntimePath("typst-packages");

function resolveGitVersion() {
  const exactTag = spawnSync("git", ["describe", "--tags", "--exact-match", "HEAD"], {
    cwd: repoRoot,
    encoding: "utf8",
  });
  if (exactTag.status === 0) {
    return exactTag.stdout.trim();
  }
  const described = spawnSync("git", ["describe", "--tags", "--always", "--dirty"], {
    cwd: repoRoot,
    encoding: "utf8",
  });
  if (described.status === 0) {
    return described.stdout.trim();
  }
  return "";
}

const releaseVersion = (process.env.RETAIN_PDF_VERSION || "").trim()
  || (desktopPackage.version || "").trim()
  || resolveGitVersion()
  || (fs.existsSync(versionFile) ? fs.readFileSync(versionFile, "utf8").trim() : "");

if (!releaseVersion) {
  throw new Error(
    `Missing release version; fallback sources RETAIN_PDF_VERSION, git describe, ${versionFile}, and package.json are all empty`,
  );
}

function resolveRustApiBinary() {
  const overridePath = process.env.RUST_API_BINARY
    ? path.resolve(process.env.RUST_API_BINARY)
    : "";
  const candidates = [overridePath];

  if (targetPlatform === "win32") {
    candidates.push(
      path.join(
        backendRoot,
        "rust_api",
        "target",
        "x86_64-pc-windows-msvc",
        "release",
        "rust_api.exe",
      ),
      path.join(
        backendRoot,
        "rust_api",
        "target",
        "i686-pc-windows-msvc",
        "release",
        "rust_api.exe",
      ),
      path.join(
        backendRoot,
        "rust_api",
        "target",
        "i686-pc-windows-gnu",
        "release",
        "rust_api.exe",
      ),
    );
  } else if (targetPlatform === "darwin") {
    candidates.push(
      path.join(backendRoot, "rust_api", "target", "release", "rust_api"),
      path.join(backendRoot, "rust_api", "target", "x86_64-apple-darwin", "release", "rust_api"),
      path.join(backendRoot, "rust_api", "target", "aarch64-apple-darwin", "release", "rust_api"),
    );
  } else {
    candidates.push(path.join(backendRoot, "rust_api", "target", "release", "rust_api"));
  }

  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return {
        path: candidate,
        fileName: path.basename(candidate),
      };
    }
  }

  return {
    path: candidates[0] || "",
    fileName: targetPlatform === "win32" ? "rust_api.exe" : "rust_api",
  };
}

function hasBundledPosixPython(root) {
  return fs.existsSync(path.join(root, "bin", "python3"))
    || fs.existsSync(path.join(root, "bin", "python"));
}

function resolveBundledPythonCommand(root) {
  const candidates = targetPlatform === "win32"
    ? [path.join(root, "python.exe")]
    : [
        path.join(root, "bin", "python3"),
        path.join(root, "bin", "python"),
      ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return "";
}

function bundledPythonSitePackages(root) {
  if (!root || !fs.existsSync(root)) {
    return [];
  }
  if (targetPlatform === "win32") {
    const sitePackages = path.join(root, "Lib", "site-packages");
    return fs.existsSync(sitePackages) ? [sitePackages] : [];
  }
  const libRoot = path.join(root, "lib");
  if (!fs.existsSync(libRoot)) {
    return [];
  }
  const matches = [];
  for (const entry of fs.readdirSync(libRoot)) {
    if (!/^python\d+\.\d+$/.test(entry)) {
      continue;
    }
    const sitePackages = path.join(libRoot, entry, "site-packages");
    if (fs.existsSync(sitePackages)) {
      matches.push(sitePackages);
    }
  }
  return matches;
}

function bundledPythonLibDynload(root) {
  if (!root || !fs.existsSync(root) || targetPlatform !== "darwin") {
    return [];
  }
  const pythonHome = resolveBundledPythonHome(root);
  const libRoot = pythonHome ? path.join(pythonHome, "lib") : "";
  if (!libRoot || !fs.existsSync(libRoot)) {
    return [];
  }
  const matches = [];
  for (const entry of fs.readdirSync(libRoot)) {
    if (!/^python\d+\.\d+$/.test(entry)) {
      continue;
    }
    const libDynload = path.join(libRoot, entry, "lib-dynload");
    if (fs.existsSync(libDynload)) {
      matches.push(libDynload);
    }
  }
  return matches;
}

function bundledPythonImportPaths(root) {
  return [
    ...bundledPythonSitePackages(root),
    ...bundledPythonLibDynload(root),
  ];
}

function resolveBundledPythonHome(root) {
  if (!root || !fs.existsSync(root)) {
    return "";
  }
  if (targetPlatform === "darwin") {
    const frameworkVersionsRoot = path.join(
      root,
      "Frameworks",
      "Python.framework",
      "Versions",
    );
    const frameworkHome = path.join(frameworkVersionsRoot, "Current");
    if (fs.existsSync(frameworkHome)) {
      return frameworkHome;
    }
    if (fs.existsSync(frameworkVersionsRoot)) {
      const version = fs.readdirSync(frameworkVersionsRoot).find((entry) => /^\d+\.\d+$/.test(entry));
      if (version) {
        return path.join(frameworkVersionsRoot, version);
      }
    }
  }
  if (!fs.existsSync(path.join(root, "pyvenv.cfg"))) {
    return root;
  }
  return "";
}

function verifyBundledPythonRuntime(root) {
  const pythonCommand = resolveBundledPythonCommand(root);
  if (!pythonCommand) {
    throw new Error(`Bundled Python runtime missing executable under ${root}`);
  }
  const bundledPythonHome = resolveBundledPythonHome(root);
  const env = {
    ...process.env,
    PYTHONUNBUFFERED: "1",
    PYTHONUTF8: "1",
    PYTHONDONTWRITEBYTECODE: "1",
    PYTHONPATH: bundledPythonImportPaths(root).join(path.delimiter),
  };
  if (bundledPythonHome) {
    env.PYTHONHOME = bundledPythonHome;
  } else {
    delete env.PYTHONHOME;
  }
  const probe = spawnSync(
    pythonCommand,
    [
      "-c",
      [
        "import importlib, sys",
        "print(f'python_prefix={sys.prefix} python_exec_prefix={sys.exec_prefix}')",
        "for module_name in ['_socket', 'socket', 'ssl', 'fitz', 'requests', 'pikepdf', 'PIL', 'urllib3']:",
        "    importlib.import_module(module_name)",
        "print('python_bundle_import_check=ok')",
      ].join("\n"),
    ],
    {
      env,
      encoding: "utf8",
    },
  );
  if (probe.status !== 0) {
    const detail = [probe.stdout, probe.stderr].filter(Boolean).join("\n").trim();
    throw new Error(`Bundled Python runtime import check failed: ${detail || "unknown error"}`);
  }
  return {
    pythonCommand,
    pythonHome: bundledPythonHome,
    sitePackages: bundledPythonSitePackages(root),
    importPaths: bundledPythonImportPaths(root),
    importCheck: probe.stdout.trim() || "python_bundle_import_check=ok",
  };
}

const rustApiBinary = resolveRustApiBinary();
if (desktopPackage.version !== releaseVersion) {
  desktopPackage.version = releaseVersion;
  fs.writeFileSync(`${desktopPackagePath}.tmp`, `${JSON.stringify(desktopPackage, null, 2)}\n`, "utf8");
  fs.renameSync(`${desktopPackagePath}.tmp`, desktopPackagePath);
}

fs.mkdirSync(buildRoot, { recursive: true });
fs.rmSync(linuxIconsRoot, { recursive: true, force: true });
fs.mkdirSync(linuxIconsRoot, { recursive: true });
if (fs.existsSync(desktopIconSource)) {
  for (const size of [16, 24, 32, 48, 64, 96, 128, 256, 512]) {
    fs.cpSync(desktopIconSource, path.join(linuxIconsRoot, `${size}x${size}.png`), { force: true });
  }
}

function safeCleanDir(targetDir) {
  try {
    fs.rmSync(targetDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
  } catch (err) {
    if (err?.code !== "EPERM" && err?.code !== "EBUSY") {
      throw err;
    }
  }
}

if (frontendOnly) {
  safeCleanDir(outputFrontendRoot);
  fs.mkdirSync(appRoot, { recursive: true });
  fs.mkdirSync(outputFrontendRoot, { recursive: true });
  fs.mkdirSync(outputFrontendVendorRoot, { recursive: true });
} else {
  safeCleanDir(appRoot);
  fs.mkdirSync(outputFrontendRoot, { recursive: true });
  fs.mkdirSync(outputFrontendVendorRoot, { recursive: true });
  fs.mkdirSync(outputBackendRoot, { recursive: true });
  fs.mkdirSync(bundledFontsRoot, { recursive: true });
}

const runtimeFrontendEntries = [
  "index.html",
  "detail.html",
  "reader.html",
  "styles.css",
  "dist",
  "decor",
  "vendor",
];

const excludedRuntimeAssetNames = new Set([
  ".DS_Store",
  ".ipynb_checkpoints",
  "ASSETS.md",
]);

function shouldIncludeFrontendAssetPath(sourcePath) {
  const base = path.basename(sourcePath);
  return !excludedRuntimeAssetNames.has(base);
}

for (const entryName of runtimeFrontendEntries) {
  const from = path.join(frontendRoot, entryName);
  if (!fs.existsSync(from)) {
    continue;
  }
  const to = path.join(outputFrontendRoot, entryName);
  fs.cpSync(from, to, {
    recursive: true,
    force: true,
    filter: shouldIncludeFrontendAssetPath,
  });
}

// Keep only runtime static assets under frontend/src/assets (logo, lottie JSON,
// instrument SVG icons); exclude all TS/TSX source code and frontend/tests.
const frontendSrcAssetsRoot = path.join(frontendRoot, "src", "assets");
if (fs.existsSync(frontendSrcAssetsRoot)) {
  fs.cpSync(frontendSrcAssetsRoot, path.join(outputFrontendRoot, "src", "assets"), {
    recursive: true,
    force: true,
    filter: shouldIncludeFrontendAssetPath,
  });
}

function copyFrontendRuntimeDependency(packageName, entries, targetDirName = packageName) {
  const candidateRoots = [
    path.join(frontendRoot, "node_modules", packageName),
    path.join(outputFrontendRoot, "node_modules", packageName),
    path.join(desktopRoot, "node_modules", packageName),
  ];
  const packageRoot = candidateRoots.find((candidate) => fs.existsSync(candidate));
  if (!packageRoot) {
    throw new Error(
      `Missing frontend runtime dependency: ${candidateRoots.join(" | ")}`,
    );
  }
  const targetRoot = path.join(outputFrontendVendorRoot, targetDirName);
  for (const entry of entries) {
    const from = path.join(packageRoot, entry);
    if (!fs.existsSync(from)) {
      throw new Error(`Missing frontend runtime dependency asset: ${from}`);
    }
    fs.cpSync(from, path.join(targetRoot, entry), { recursive: true, force: true });
  }
}

copyFrontendRuntimeDependency("pdf-lib", [
  "dist/pdf-lib.esm.js",
]);

copyFrontendRuntimeDependency("pdfjs-dist", [
  "build/pdf.mjs",
  "build/pdf.worker.mjs",
  "cmaps",
  "standard_fonts",
  "web/images",
  "web/pdf_viewer.css",
  "web/pdf_viewer.mjs",
]);

function rewriteDesktopFrontendRuntimeImports() {
  for (const entry of fs.readdirSync(outputFrontendRoot, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".html")) {
      continue;
    }
    const htmlPath = path.join(outputFrontendRoot, entry.name);
    let html = fs.readFileSync(htmlPath, "utf8");
    html = html.replace('\n    <script src="./runtime-config.local.js"></script>', "");
    if (entry.name === "reader.html") {
      html = html.replaceAll(
        "./node_modules/pdfjs-dist/web/pdf_viewer.css",
        "./vendor/pdfjs-dist/web/pdf_viewer.css",
      );
    }
    fs.writeFileSync(htmlPath, html, "utf8");
  }
}

rewriteDesktopFrontendRuntimeImports();

const desktopRuntimeConfig = `window.__FRONT_RUNTIME_CONFIG__ = {
  apiBase: "http://127.0.0.1:41000",
  xApiKey: "retain-pdf-desktop",
  ocrProvider: "paddle",
  mineruToken: "",
  paddleToken: "",
  modelApiKey: "",
  model: "deepseek-flash",
  baseUrl: "https://api.deepseek.com/v1",
};
`;

fs.writeFileSync(
  path.join(outputFrontendRoot, "runtime-config.js"),
  desktopRuntimeConfig,
  "utf8",
);

if (!frontendOnly) {
  const backendScriptsSrc = path.join(backendRoot, "scripts");
  const excludedScriptPathSegments = new Set([
    ".env",
    "devtools",
    "__pycache__",
    ".pytest_cache",
  ]);
  const shouldIncludeBackendScriptPath = (sourcePath) => {
    const relativePath = path.relative(backendScriptsSrc, sourcePath);
    if (!relativePath || relativePath.startsWith("..")) {
      return true;
    }
    const parts = relativePath.split(path.sep).filter(Boolean);
    if (parts.some((part) => excludedScriptPathSegments.has(part))) {
      return false;
    }
    const base = path.basename(sourcePath);
    if (base.endsWith(".pyc") || base.endsWith(".pyo") || base === ".DS_Store") {
      return false;
    }
    return true;
  };
  fs.cpSync(backendScriptsSrc, path.join(outputBackendRoot, "scripts"), {
    recursive: true,
    force: true,
    filter: shouldIncludeBackendScriptPath,
  });
  // retainpdf-ai：桌面端由 main 进程拉起，Rust 反代 41100
  const aiServiceSrc = path.join(backendRoot, "ai_service");
  const aiServiceDst = path.join(outputBackendRoot, "ai_service");
  if (!fs.existsSync(aiServiceSrc)) {
    throw new Error(`missing backend/ai_service at ${aiServiceSrc}`);
  }
  fs.cpSync(aiServiceSrc, aiServiceDst, {
    recursive: true,
    force: true,
    filter: (sourcePath) => {
      const base = path.basename(sourcePath);
      if (base === "__pycache__" || base === ".pytest_cache" || base === "tests" || base === ".env" || base.endsWith(".pyc")) {
        return false;
      }
      return true;
    },
  });
  if (!fs.existsSync(path.join(aiServiceDst, "retainpdf_ai", "__main__.py"))) {
    throw new Error(`bundled ai_service missing retainpdf_ai/__main__.py under ${aiServiceDst}`);
  }
  const backendConfigSrc = path.join(backendRoot, "config");
  if (fs.existsSync(backendConfigSrc)) {
    fs.cpSync(backendConfigSrc, path.join(outputBackendRoot, "config"), {
      recursive: true,
      force: true,
    });
  }
  for (const agentDirName of ["table-agent", "toc-agent", "translation-agent"]) {
    const agentSrc = path.join(backendRoot, agentDirName);
    if (!fs.existsSync(agentSrc)) {
      continue;
    }
    fs.cpSync(agentSrc, path.join(outputBackendRoot, agentDirName), {
      recursive: true,
      force: true,
      filter: (sourcePath) => {
        const base = path.basename(sourcePath);
        return base !== "__pycache__" && base !== ".pytest_cache" && base !== "tests" && base !== ".env" && !base.endsWith(".pyc");
      },
    });
  }
}

if (!frontendOnly && fs.existsSync(rustApiBinary.path)) {
  fs.mkdirSync(path.join(outputBackendRoot, "bin"), { recursive: true });
  fs.cpSync(rustApiBinary.path, path.join(outputBackendRoot, "bin", rustApiBinary.fileName), {
    force: true,
  });
}

if (!frontendOnly && targetPlatform === "win32" && fs.existsSync(path.join(embeddedPythonRoot, "python.exe"))) {
  copyRuntimeTree(embeddedPythonRoot, path.join(outputBackendRoot, "python"));
}

if (!frontendOnly && targetPlatform === "linux" && hasBundledPosixPython(embeddedPythonRoot)) {
  copyRuntimeTree(embeddedPythonRoot, path.join(outputBackendRoot, "python"));
}

if (!frontendOnly && targetPlatform === "darwin" && hasBundledPosixPython(embeddedPythonRoot)) {
  if (allowBundledMacPython) {
    const targetPythonRoot = path.join(outputBackendRoot, "python");
    copyRuntimeTree(embeddedPythonRoot, targetPythonRoot);
    rewriteAbsoluteSymlinksWithinRoot(targetPythonRoot, embeddedPythonRoot);
    pruneBundledMacPythonRuntime(targetPythonRoot);
  } else {
    console.warn(
      "[prepare-app] skip bundling backend/python for darwin because RETAIN_PDF_BUNDLE_MAC_PYTHON!=1",
    );
  }
}

const outputPythonRoot = path.join(outputBackendRoot, "python");
const pythonBundled = fs.existsSync(path.join(outputPythonRoot, "python.exe"))
  || fs.existsSync(path.join(outputPythonRoot, "bin", "python3"))
  || fs.existsSync(path.join(outputPythonRoot, "bin", "python"));
const bundledPythonRequired = targetPlatform === "win32"
  || targetPlatform === "linux"
  || (targetPlatform === "darwin" && allowBundledMacPython);
let bundledPythonDiagnostics = null;
if (!frontendOnly && targetPlatform === "darwin" && allowBundledMacPython && !hasBundledPosixPython(embeddedPythonRoot)) {
  throw new Error(
    `Bundled macOS Python runtime is missing. Expected ${path.join(resolvePlatformRuntimeDir("mac"), "python")} to contain bin/python3.`,
  );
}
if (!frontendOnly && bundledPythonRequired && !pythonBundled) {
  throw new Error(`Bundled Python runtime is required for ${targetPlatform} packaging but was not copied to ${outputPythonRoot}`);
}
if (!frontendOnly && pythonBundled && !skipBundledRuntimeVerification) {
  bundledPythonDiagnostics = verifyBundledPythonRuntime(outputPythonRoot);
}

if (!frontendOnly && fs.existsSync(bundledTypstRoot)) {
  fs.cpSync(bundledTypstRoot, path.join(outputBackendRoot, "typst"), {
    recursive: true,
    force: true,
  });
}

if (!frontendOnly && fs.existsSync(typstPackagesRoot)) {
  fs.cpSync(typstPackagesRoot, path.join(outputBackendRoot, "typst-packages"), {
    recursive: true,
    force: true,
  });
}

if (!frontendOnly) {
  for (const fontAssetsRoot of resolveSharedRuntimePaths("fonts")) {
    for (const entry of fs.readdirSync(fontAssetsRoot)) {
      const from = path.join(fontAssetsRoot, entry);
      const to = path.join(bundledFontsRoot, entry);
      if (fs.statSync(from).isFile()) {
        fs.cpSync(from, to, { force: true });
      }
    }
  }
}

const requiredBundledFonts = [
  "DroidSansFallbackFull.ttf",
  "SourceHanSerifSC-Regular.otf",
  "SourceHanSerifSC-Bold.otf",
];
if (!frontendOnly) {
  for (const fileName of requiredBundledFonts) {
    const expectedPath = path.join(bundledFontsRoot, fileName);
    if (!fs.existsSync(expectedPath)) {
      throw new Error(`Missing bundled font asset: ${expectedPath}`);
    }
  }

  if (!fs.existsSync(mcpBuildScript)) {
    throw new Error(`Missing Node MCP build script: ${mcpBuildScript}`);
  }
  const mcpBuild = spawnSync(process.execPath, [mcpBuildScript], {
    cwd: repoRoot,
    encoding: "utf8",
    windowsHide: true,
  });
  if (mcpBuild.status !== 0 || !fs.existsSync(mcpDistServerPath)) {
    const detail = [mcpBuild.stdout, mcpBuild.stderr, mcpBuild.error?.message].filter(Boolean).join("\n").trim();
    throw new Error(`Failed to build Node MCP server bundle: ${detail || "unknown error"}`);
  }
  fs.mkdirSync(outputMcpRoot, { recursive: true });
  const outputMcpServerPath = path.join(outputMcpRoot, "server.cjs");
  fs.cpSync(mcpDistServerPath, outputMcpServerPath, { force: true });
  const mcpServerBytes = fs.statSync(outputMcpServerPath).size;
  if (mcpServerBytes <= 0) {
    throw new Error(`Staged Node MCP server bundle is empty: ${outputMcpServerPath}`);
  }
  console.log(`[prepare-app] Staged Node MCP server: ${outputMcpServerPath} (${mcpServerBytes} bytes)`);

  if (!fs.existsSync(skillsSrcRoot)) {
    throw new Error(`Missing skills directory: ${skillsSrcRoot}`);
  }
  const shouldIncludeSkillPath = (sourcePath) => {
    const relativePath = path.relative(skillsSrcRoot, sourcePath);
    if (!relativePath || relativePath.startsWith("..")) {
      return true;
    }
    const parts = relativePath.split(path.sep).filter(Boolean);
    if (parts.some((part) => part.startsWith(".") || part === "__pycache__" || part === "node_modules")) {
      return false;
    }
    const base = path.basename(sourcePath);
    if (base.endsWith(".tmp") || base.endsWith(".bak") || base.endsWith(".swp") || base.endsWith("~")) {
      return false;
    }
    return true;
  };
  fs.mkdirSync(outputSkillsRoot, { recursive: true });
  fs.cpSync(skillsSrcRoot, outputSkillsRoot, {
    recursive: true,
    force: true,
    filter: shouldIncludeSkillPath,
  });
  const bundledSkills = fs.readdirSync(outputSkillsRoot, { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && fs.existsSync(path.join(outputSkillsRoot, entry.name, "SKILL.md")))
    .map((entry) => entry.name)
    .sort();
  if (bundledSkills.length === 0) {
    throw new Error(`No skills with SKILL.md were staged under ${outputSkillsRoot}`);
  }
  console.log(`[prepare-app] Staged ${bundledSkills.length} skills: ${bundledSkills.join(", ")}`);

  const manifest = {
    generatedAt: new Date().toISOString(),
    version: releaseVersion,
    targetPlatform,
    targetPlatformName,
    rustApiBinaryBundled: fs.existsSync(path.join(outputBackendRoot, "bin", rustApiBinary.fileName)),
    rustApiBinaryName: rustApiBinary.fileName,
    pythonBundled,
    bundledPythonExecutable: bundledPythonDiagnostics ? path.relative(outputBackendRoot, bundledPythonDiagnostics.pythonCommand) : null,
    bundledPythonHome: bundledPythonDiagnostics && bundledPythonDiagnostics.pythonHome
      ? path.relative(outputBackendRoot, bundledPythonDiagnostics.pythonHome)
      : null,
    bundledPythonSitePackages: bundledPythonDiagnostics
      ? bundledPythonDiagnostics.sitePackages.map((entry) => path.relative(outputBackendRoot, entry))
      : [],
    bundledPythonImportPaths: bundledPythonDiagnostics
      ? bundledPythonDiagnostics.importPaths.map((entry) => path.relative(outputBackendRoot, entry))
      : [],
    bundledPythonImportCheck: bundledPythonDiagnostics ? bundledPythonDiagnostics.importCheck : null,
    typstBundled: fs.existsSync(path.join(outputBackendRoot, "typst")),
    typstPackagesBundled: fs.existsSync(path.join(outputBackendRoot, "typst-packages")),
    bundledFonts: fs.readdirSync(bundledFontsRoot).sort(),
    mcpBundled: fs.existsSync(outputMcpServerPath),
    mcpServerBytes,
    skillsBundled: bundledSkills.length > 0,
    bundledSkills,
  };

  fs.writeFileSync(
    path.join(outputBackendRoot, "bundle-manifest.json"),
    JSON.stringify(manifest, null, 2),
    "utf8",
  );
}

if (!frontendOnly && fs.existsSync(path.join(outputBackendRoot, "rendering-engine"))) {
  throw new Error("rpr_fit rendering-engine must remain an on-demand runtime asset, not a desktop bundle resource");
}
