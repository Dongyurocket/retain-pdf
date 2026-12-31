import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1/index.html",
});
for (const key of [
  "window",
  "document",
  "HTMLElement",
  "HTMLInputElement",
  "HTMLSelectElement",
  "HTMLTextAreaElement",
  "CustomEvent",
  "Event",
  "Node",
  "MutationObserver",
  "NodeFilter",
  "MouseEvent",
]) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
}
globalThis.localStorage = dom.window.localStorage;
globalThis.requestAnimationFrame = (fn) => setTimeout(fn, 0);
globalThis.cancelAnimationFrame = clearTimeout;
globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const React = await import("react");
const { act } = React;
const { createRoot } = await import("react-dom/client");
const { buildMcpClientConfig, resolveDisplaySkills } = await import(
  "../src/pages/home/features/settings/mcp-config-builder.js"
);
const { McpIntegrationPanel } = await import(
  "../src/pages/home/features/settings/McpIntegrationPanel.jsx"
);

const PACKAGED_INFO = {
  isPackaged: true,
  apiBase: "http://127.0.0.1:41234",
  runtimePortsPath: "C:\\Users\\demo\\AppData\\Roaming\\retain-pdf-lite-desktop\\runtime-ports.json",
  executablePath: "C:\\Program Files\\RetainPDF Lite\\RetainPDF Lite.exe",
  nodeServerPath: "C:\\Program Files\\RetainPDF Lite\\resources\\retainpdf-mcp\\server.cjs",
  nodeServerReady: true,
  pythonServerPath: "",
  skillsDir: "C:\\Program Files\\RetainPDF Lite\\resources\\skills",
  skillsReady: true,
  skills: [
    { id: "retainpdf-translate", title: "全流程翻译", description: "raw rpr_fit should not leak" },
    { id: "retainpdf-quality-and-rerender", title: "质量修复与原地重渲染", description: "raw" },
    { id: "retainpdf-library-and-qa", title: "文献检索与多轮问答", description: "retired should be filtered" },
    { id: "retainpdf-ops-and-glossary", title: "术语表与运维", description: "raw rpr_fit" },
  ],
};

async function until(predicate) {
  for (let i = 0; i < 160; i += 1) {
    if (predicate()) return;
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
  }
  assert.fail("组件未在限时内更新");
}

async function mount(Component, props = {}) {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const render = async (next) =>
    act(async () => {
      root.render(React.createElement(Component, next));
    });
  await render(props);
  return {
    render,
    stop: async () => {
      await act(async () => root.unmount());
      host.remove();
    },
  };
}

async function click(element) {
  assert.ok(element, "目标点击元素不存在");
  await act(async () => {
    element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  });
}

async function selectOption(element, value) {
  assert.ok(element, "目标下拉框不存在");
  await act(async () => {
    element.value = value;
    element.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

const findButton = (text) =>
  [...document.querySelectorAll("button")].find((el) => el.textContent.trim() === text);

test("buildMcpClientConfig generates zero-dependency packaged Electron Node configs for all 4 clients", () => {
  const antigravity = buildMcpClientConfig({
    client: "antigravity",
    profile: "full",
    allowRawApi: false,
    desktopInfo: PACKAGED_INFO,
  });
  assert.equal(antigravity.mode, "bundled_node");
  const parsed = JSON.parse(antigravity.content);
  assert.equal(parsed.mcpServers.retainpdf.command, PACKAGED_INFO.executablePath);
  assert.deepEqual(parsed.mcpServers.retainpdf.args, [PACKAGED_INFO.nodeServerPath]);
  assert.deepEqual(parsed.mcpServers.retainpdf.env, { ELECTRON_RUN_AS_NODE: "1" });

  const cursor = buildMcpClientConfig({
    client: "cursor",
    profile: "full",
    allowRawApi: true,
    desktopInfo: PACKAGED_INFO,
  });
  const parsedCursor = JSON.parse(cursor.content);
  assert.deepEqual(parsedCursor.mcpServers.retainpdf.args, [
    PACKAGED_INFO.nodeServerPath,
    "--allow-raw-api",
  ]);

  const codex = buildMcpClientConfig({
    client: "codex",
    profile: "standard",
    allowRawApi: true,
    desktopInfo: PACKAGED_INFO,
  });
  assert.match(codex.content, /\[mcp_servers\.retainpdf\]/);
  assert.match(codex.content, /ELECTRON_RUN_AS_NODE = "1"/);
  assert.match(codex.content, /"--permission-profile", "standard"/);
  assert.doesNotMatch(codex.content, /--allow-raw-api/, "standard 模式不得输出 --allow-raw-api");

  const claude = buildMcpClientConfig({
    client: "claude",
    profile: "readonly",
    allowRawApi: true,
    desktopInfo: PACKAGED_INFO,
  });
  assert.match(claude.content, /^claude mcp add -e ELECTRON_RUN_AS_NODE=1 retainpdf -- /);
  assert.equal(claude.content.includes(`"${PACKAGED_INFO.executablePath}"`), true);
  assert.equal(claude.content.includes(`"${PACKAGED_INFO.nodeServerPath}"`), true);
  assert.match(claude.content, /--permission-profile readonly/);
  assert.doesNotMatch(claude.content, /--allow-raw-api/, "readonly 模式不得输出 --allow-raw-api");
});

test("buildMcpClientConfig falls back cleanly to Python mode when bundled server.cjs is unavailable", () => {
  const devPythonOnly = buildMcpClientConfig({
    client: "antigravity",
    profile: "full",
    allowRawApi: false,
    desktopInfo: {
      ...PACKAGED_INFO,
      isPackaged: false,
      nodeServerReady: false,
      pythonServerPath: "C:\\dev\\retain-pdf\\mcp\\retainpdf_mcp.py",
    },
  });
  assert.equal(devPythonOnly.mode, "python");
  const parsedDev = JSON.parse(devPythonOnly.content);
  assert.equal(parsedDev.mcpServers.retainpdf.command, "python");
  assert.deepEqual(parsedDev.mcpServers.retainpdf.args, [
    "C:\\dev\\retain-pdf\\mcp\\retainpdf_mcp.py",
  ]);
  assert.equal("env" in parsedDev.mcpServers.retainpdf, false);

  const webRemote = buildMcpClientConfig({
    client: "antigravity",
    profile: "full",
    allowRawApi: false,
    desktopInfo: null,
    apiBaseFallback: "http://192.168.1.50:41000",
  });
  const parsedWeb = JSON.parse(webRemote.content);
  assert.equal(parsedWeb.mcpServers.retainpdf.env.RETAINPDF_API_BASE, "http://192.168.1.50:41000");
});

test("resolveDisplaySkills filters retired library-and-qa skill and returns 3 Lite skills", () => {
  const skills = resolveDisplaySkills(PACKAGED_INFO);
  assert.deepEqual(
    skills.map((item) => item.id),
    ["retainpdf-translate", "retainpdf-quality-and-rerender", "retainpdf-ops-and-glossary"],
  );
  for (const item of skills) {
    assert.doesNotMatch(item.summary, /rpr_fit|has_paddle_token|allow_raw_api|permission_profile/);
  }
});

test("McpIntegrationPanel desktop flow renders status, updates config live, copies snippet, and installs skills", async () => {
  const beforeFetch = globalThis.fetch;
  const beforeDesktop = window.retainPdfDesktop;
  const beforeClipboard = navigator.clipboard;

  const copied = [];
  const ipcCalls = [];
  Object.defineProperty(navigator, "clipboard", {
    value: {
      writeText: async (text) => {
        copied.push(text);
      },
    },
    configurable: true,
  });

  window.retainPdfDesktop = {
    platform: "win32",
    invoke: async (command, args = {}) => {
      ipcCalls.push({ command, args });
      if (command === "get_mcp_integration_info") {
        return PACKAGED_INFO;
      }
      if (command === "install_mcp_skills") {
        if (!args.force) {
          return {
            target: args.target,
            targetDir: `C:\\Users\\demo\\.${args.target}\\skills`,
            installed: [],
            skipped: [
              "retainpdf-translate",
              "retainpdf-quality-and-rerender",
              "retainpdf-ops-and-glossary",
            ],
          };
        }
        return {
          target: args.target,
          targetDir: `C:\\Users\\demo\\.${args.target}\\skills`,
          installed: [
            "retainpdf-translate",
            "retainpdf-quality-and-rerender",
            "retainpdf-ops-and-glossary",
          ],
          skipped: [],
        };
      }
      if (command === "open_skills_directory") {
        return { ok: true, skillsDir: PACKAGED_INFO.skillsDir };
      }
      throw new Error(`unexpected command: ${command}`);
    },
  };

  globalThis.fetch = async (url) => {
    if (String(url).endsWith("/capabilities")) {
      return Response.json({
        code: 0,
        data: {
          supports_desktop_credential_ref: true,
          desktop_credentials: {
            has_paddle_token: true,
            has_mineru_token: false,
            has_translation_api_key: true,
          },
          ai_service: { configured: true, has_llm_api_key: true },
          render_engines: { rpr_fit: { available: true } },
          ocr: { scan_ocr_installed: true, providers: {} },
          runtime_assets: { downloads_enabled: false, assets: [] },
        },
      });
    }
    return Response.json({ code: 0, data: {} });
  };

  const panel = await mount(McpIntegrationPanel, { active: true });
  try {
    await until(() => document.body.textContent.includes("http://127.0.0.1:41234"));
    await until(() => document.body.textContent.includes("桌面打包零依赖模式"));

    // Verify no raw underscore internal identifiers appear in user-facing labels/copy.
    const labelsText = [...document.querySelectorAll("h3, h5, label, p, button, span")]
      .map((el) => el.textContent)
      .join(" ");
    assert.doesNotMatch(
      labelsText,
      /allow_raw_api|permission_profile|has_paddle_token|has_mineru_token|has_translation_api_key|rpr_fit/,
    );

    // Toggle raw API in full mode -> preview includes --allow-raw-api.
    const rawToggle = document.querySelector('input[aria-label="允许受控原始接口访问"]');
    assert.equal(rawToggle.disabled, false);
    await click(rawToggle);
    assert.match(document.querySelector("[data-mcp-config-preview]").textContent, /--allow-raw-api/);

    // Switch profile to standard -> toggle disabled and --allow-raw-api removed.
    const profileSelect = document.querySelector('select[aria-label="权限档位"]');
    await selectOption(profileSelect, "standard");
    assert.equal(rawToggle.disabled, true);
    assert.doesNotMatch(
      document.querySelector("[data-mcp-config-preview]").textContent,
      /--allow-raw-api/,
    );
    assert.match(
      document.querySelector("[data-mcp-config-preview]").textContent,
      /"--permission-profile",\s*"standard"/,
    );

    // Switch client to Codex TOML and copy config.
    const clientSelect = document.querySelector('select[aria-label="客户端模板"]');
    await selectOption(clientSelect, "codex");
    assert.match(
      document.querySelector("[data-mcp-config-preview]").textContent,
      /\[mcp_servers\.retainpdf\]/,
    );
    await click(findButton("一键复制配置"));
    await until(() => document.body.textContent.includes("配置已复制到剪贴板"));
    assert.equal(copied.length, 1);
    assert.match(copied[0], /\[mcp_servers\.retainpdf\]/);

    // Install skills -> skipped -> click force overwrite button.
    await click(findButton("安装到 Antigravity"));
    await until(() => document.body.textContent.includes("未覆盖"));
    await click(findButton("覆盖更新"));
    await until(() => document.body.textContent.includes("已将 3 套技能安装到 Antigravity"));
    assert.equal(document.body.textContent.includes("retain-pdf-lite-desktop"), true);
    assert.equal(document.body.textContent.includes("AI 问答"), false);
    assert.deepEqual(
      ipcCalls.filter((call) => call.command === "install_mcp_skills").map((call) => call.args),
      [
        { target: "antigravity", force: false },
        { target: "antigravity", force: true },
      ],
    );

    // Open skills directory & copy skills path.
    await click(findButton("打开 Skills 文件夹"));
    await until(() => document.body.textContent.includes("已打开 Skills 目录"));
    await click(findButton("复制 Skills 路径"));
    await until(() => document.body.textContent.includes("已复制 Skills 路径"));
    assert.equal(copied.at(-1), PACKAGED_INFO.skillsDir);
  } finally {
    await panel.stop();
    globalThis.fetch = beforeFetch;
    window.retainPdfDesktop = beforeDesktop;
    Object.defineProperty(navigator, "clipboard", {
      value: beforeClipboard,
      configurable: true,
    });
  }
});

test("McpIntegrationPanel Web mode hides desktop install buttons and renders Python fallback", async () => {
  const beforeFetch = globalThis.fetch;
  const beforeDesktop = window.retainPdfDesktop;
  window.retainPdfDesktop = undefined;
  globalThis.fetch = async () =>
    Response.json({
      code: 0,
      data: {
        render_engines: { rpr_fit: { available: false } },
        ocr: { scan_ocr_installed: false, providers: {} },
        runtime_assets: { downloads_enabled: false, assets: [] },
      },
    });

  const panel = await mount(McpIntegrationPanel, { active: true });
  try {
    await until(() => document.body.textContent.includes("Python 模式"));
    assert.equal(findButton("安装到 Antigravity"), undefined);
    assert.match(document.body.textContent, /请在 RetainPDF Lite 桌面客户端中一键安装/);
    assert.match(
      document.querySelector("[data-mcp-config-preview]").textContent,
      /retainpdf_mcp\.py/,
    );
  } finally {
    await panel.stop();
    globalThis.fetch = beforeFetch;
    window.retainPdfDesktop = beforeDesktop;
  }
});
