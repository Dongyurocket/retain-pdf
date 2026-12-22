#!/usr/bin/env node
// 视觉回归基线:对三个页面的关键状态截图,与 tests/visual/baseline 对比。
//   node scripts/visual-check.mjs           # 对比,差异超阈值则退出码 1,diff 图写入 tests/visual/output
//   node scripts/visual-check.mjs --update  # 重建基线(确认视觉改动符合预期后运行)
// 全程 mock 模式、冻结时钟,不依赖后端。基线在本机生成,仅用于本机对比。

import { spawn } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";

const FRONTEND_ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
const BASELINE_DIR = join(FRONTEND_ROOT, "tests/visual/baseline");
const OUTPUT_DIR = join(FRONTEND_ROOT, "tests/visual/output");
const PORT = 40151;
const FIXED_TIME = new Date("2026-06-01T10:00:00+08:00");
const MOCK_JOB_ID = "mock-job-20260415";
// 允许的差异像素占比(抗锯齿等噪音)
const DIFF_RATIO_THRESHOLD = 0.001;

async function readerReady(page) {
  await page.waitForSelector('[data-reader-engine="react-pdf"]');
  await page.waitForSelector('[data-reader-boot-loading]', { state: "detached", timeout: 20000 });
  await page.waitForSelector('.react-pdf__Page__canvas', { timeout: 20000 });
  await page.waitForTimeout(1000);
}

async function readerTool(page, label, panel) {
  await readerReady(page);
  await page.getByRole("button", { name: "打开工具菜单", exact: true }).click();
  await page.locator(".reader-fab-row").filter({ hasText: label }).click();
  await page.waitForSelector(panel);
  await page.waitForTimeout(500);
}

async function bookDetails(page) {
  await page.locator(`[data-book-card][data-job-id="${MOCK_JOB_ID}"]`).click();
  await page.waitForSelector("#book-detail-dialog");
  await page.locator("#book-detail-tab-translate").click();
  await page.waitForTimeout(400);
}

async function statusDetails(page) {
  await bookDetails(page);
  await page.locator("#book-detail-status-detail-btn").click();
  await page.waitForSelector("#status-detail-dialog");
  await page.waitForTimeout(400);
}

async function settings(page, tab) {
  await page.locator("#app-settings-btn").click();
  await page.locator(`[data-settings-tab="${tab}"]`).click();
  await page.waitForTimeout(500);
}

// Current react-pdf/FAB and SoftReaderHost flow. The previous suite targeted
// legacy drawers and old homepage controls, so it timed out before most states.
// Preserve the states' intent and add the Phase 1 configuration UI.
const STATES = [
  { name: "settings-mobile", viewport: { width: 390, height: 844 }, url: "/index.html?mock=done", prepare: async (page) => {
    await settings(page, "rendering");
    const bounds = await page.locator("#app-settings-dialog").boundingBox();
    if (!bounds || bounds.x < 0 || bounds.y < 0 || bounds.x + bounds.width > 390 || bounds.y + bounds.height > 844) {
      throw new Error("窄屏设置弹窗超出视口");
    }
    const overflowing = await page.locator(".app-settings-pane").evaluate((pane) => pane.scrollWidth > pane.clientWidth + 1);
    if (overflowing) throw new Error("窄屏设置内容出现横向溢出");
    const toggle = page.getByLabel("符号表原位替换", { exact: true });
    const rowDisplay = await toggle.evaluate((input) => getComputedStyle(input.closest("label")).display);
    if (rowDisplay !== "flex") throw new Error("胶囊开关未按水平行布局");
  } },
  { name: "settings-mcp", desktop: true, url: "/index.html?mock=done", prepare: async (page) => {
    await settings(page, "mcp");
    await page.getByText("连接与凭证状态", { exact: true }).waitFor();
    await page.getByText("一键复制外部 Agent 配置", { exact: true }).waitFor();
    await page.getByText("外部 Agent Skills 套件", { exact: true }).waitFor();
    // Verify 390px mobile viewport produces zero horizontal overflow in MCP panel before capturing desktop baseline.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(150);
    const mobileOverflow = await page.locator(".app-settings-pane").evaluate((pane) => pane.scrollWidth > pane.clientWidth + 1);
    if (mobileOverflow) throw new Error("窄屏 MCP 与 Skills 设置内容出现横向溢出");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.waitForTimeout(150);
  } },
  { name: "settings-desktop-runtime", desktop: true, url: "/index.html?mock=done", prepare: async (page) => {
    await settings(page, "runtime");
    await page.getByText("桌面本地运行环境", { exact: true }).waitFor();
    await page.getByLabel("最大并发任务数（1–8）").fill("6");
    await page.getByLabel("渲染中间缓存保留", { exact: true }).selectOption("14");
    await page.getByRole("button", { name: "保存运行设置", exact: true }).click();
    await page.getByRole("button", { name: "保存并重启本地后端服务", exact: true }).scrollIntoViewIfNeeded();
  } },
  { name: "settings-runtime", url: "/index.html?mock=done", prepare: async (page) => {
    await settings(page, "runtime");
    await page.getByText("运行时资产", { exact: true }).waitFor();
  } },
  { name: "settings-ai-model", url: "/index.html?mock=done", prepare: async (page) => {
    await settings(page, "api");
    await page.locator("[data-ai-ask-options] summary").click();
    await page.getByLabel("AI 问答使用独立模型").check();
    const aiAskFields = page.locator("[data-ai-ask-options]");
    await aiAskFields.getByLabel("模型名称", { exact: true }).fill("reader-model");
    await aiAskFields.getByLabel("完整请求地址（可选）", { exact: true }).fill("https://reader.example/v1/chat/completions");
    await aiAskFields.getByLabel("完整请求地址（可选）", { exact: true }).blur();
    await page.mouse.move(0, 0);
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(300);
    await page.locator(".app-settings-pane").evaluate((pane) => { pane.scrollTop = pane.scrollHeight; });
    await page.waitForTimeout(200);
  } },
  { name: "home-favorite-edit", url: "/index.html?mock=done", prepare: async (page) => {
    await page.locator("#library-top-tab-favorites").click();
    await page.getByRole("button", { name: "编辑备注", exact: true }).first().click();
    await page.getByLabel("收藏备注", { exact: true }).fill("记录反应选择性与证据");
  } },
  { name: "reader-favorite-edit", diffThreshold: 0.008, url: "/reader.html?mock=succeeded", prepare: async (page) => {
    await readerTool(page, "摘录", "#reader-favorites-panel");
    await page.getByRole("button", { name: "编辑备注", exact: true }).first().click();
    await page.getByLabel("收藏备注", { exact: true }).fill("回看原文证据");
  } },
  { name: "reader-selection-excerpt", diffThreshold: 0.008, url: "/reader.html?mock=succeeded", prepare: async (page) => {
    await readerReady(page);
    await page.locator(".react-pdf__Page__textContent span").first().evaluate((node) => {
      const range = document.createRange(); range.selectNodeContents(node);
      const selection = window.getSelection(); selection.removeAllRanges(); selection.addRange(range);
      document.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    });
    await page.getByRole("button", { name: "加入收藏 / 摘录", exact: true }).waitFor();
  } },
  { name: "home", url: "/index.html?mock=succeeded", prepare: async (page) => { await page.waitForTimeout(700); } },
  { name: "detail", url: `/detail.html?mock=succeeded&job_id=${MOCK_JOB_ID}`, prepare: async (page) => { await page.waitForTimeout(700); } },
  { name: "reader-compare", diffThreshold: 0.008, url: "/reader.html?mock=succeeded", prepare: readerReady },
  { name: "reader-ai-open", diffThreshold: 0.008, url: "/reader.html?mock=succeeded", prepare: async (page) => {
    await readerTool(page, "AI 问答", "#reader-ai-panel");
  } },
  { name: "status-dialog-failed", url: "/index.html?mock=failed", prepare: statusDetails },
  { name: "detail-page-failed", url: `/detail.html?mock=failed&job_id=${MOCK_JOB_ID}`, prepare: async (page) => { await page.waitForTimeout(700); } },
  { name: "reader-markdown-open", diffThreshold: 0.008, url: "/reader.html?mock=succeeded", prepare: async (page) => {
    await readerTool(page, "Markdown", "#reader-markdown-panel");
    await page.waitForSelector("#reader-markdown-content:not(.hidden)");
  } },
  { name: "reader-dialog-embedded", diffThreshold: 0.008, url: "/index.html?mock=done", prepare: async (page) => {
    await bookDetails(page);
    await page.locator("#book-detail-compare-btn").click();
    await page.waitForURL(/reader\.html/);
    const frame = await (await page.waitForSelector("#soft-reader-frame")).contentFrame();
    await readerReady(frame);
  } },
  { name: "reader-ai-answer", diffThreshold: 0.008, url: "/reader.html?mock=succeeded", prepare: async (page) => {
    await readerTool(page, "AI 问答", "#reader-ai-panel");
    await page.getByPlaceholder("用 AI 做任何事…").fill("共轭如何影响选择性?");
    await page.getByPlaceholder("用 AI 做任何事…").press("Enter");
    await page.waitForSelector(".reader-ai-citation-item", { timeout: 10000 });
    await page.waitForTimeout(500);
  } },
  { name: "reader-annotations-open", diffThreshold: 0.008, url: "/reader.html?mock=succeeded", prepare: async (page) => {
    await readerTool(page, "批注", "#reader-notes-panel");
  } },
  { name: "library-search-island", url: "/index.html?mock=done", prepare: async (page) => {
    await page.locator("#library-search-input").fill("化学");
    await page.waitForSelector(".lib-search-panel");
    await page.waitForTimeout(500);
  } },
  { name: "status-dialog-translation", url: "/index.html?mock=done", prepare: async (page) => {
    await statusDetails(page);
    await page.locator("#detail-tab-translation").click();
    await page.waitForTimeout(600);
  } },
  { name: "settings-rendering", url: "/index.html?mock=done", prepare: async (page) => { await settings(page, "rendering"); } },
  { name: "settings-translation", url: "/index.html?mock=done", prepare: async (page) => { await settings(page, "translation");
    await page.getByLabel("翻译引擎", { exact: true }).selectOption("agent");
  } },
  { name: "render-retry-options", url: "/index.html?mock=done", prepare: async (page) => {
    await bookDetails(page);
    await page.locator('#book-detail-dialog [data-stage-key="render"]').click();
    await page.getByRole("button", { name: "调整排版", exact: true }).click();
    await page.getByLabel("正文字号系数", { exact: true }).waitFor();
  } },
  { name: "settings-ocr-v4", url: "/index.html?mock=done", prepare: async (page) => {
    await settings(page, "api");
    await page.locator("#browser-paddle-option-paddleModel").selectOption("PaddleOCR-VL-1.8");
    await page.locator('[data-ocr-provider-panel="paddle"] > details').evaluate((node) => { node.open = true; });
    await page.locator("#browser-paddle-option-merge_tables").check();
    await page.locator("#browser-paddle-option-layout_split_formula").scrollIntoViewIfNeeded();
    await page.waitForTimeout(150);
  } },
  { name: "book-exports", url: "/index.html?mock=done", prepare: async (page) => {
    await bookDetails(page);
    await page.locator("#book-detail-tab-more").click();
    await page.getByRole("region", { name: "导出与产物" }).scrollIntoViewIfNeeded();
    await page.waitForTimeout(300);
  } },
  { name: "detail-translation-debug", url: `/detail.html?mock=done&job_id=${MOCK_JOB_ID}`, prepare: async (page) => {
    const debug = page.locator("details").filter({ hasText: "翻译调试与单条重放" });
    await debug.locator("summary").first().click();
    await page.locator("#translation-item-replay:not([disabled])").waitFor();
    await page.locator("#translation-item-replay").click();
    await page.waitForTimeout(300);
    await debug.scrollIntoViewIfNeeded();
  } },
  { name: "detail-render-diagnostics", url: `/detail.html?mock=done&diagnostics=render&job_id=${MOCK_JOB_ID}`, prepare: async (page) => {
    await page.getByRole("region", { name: "渲染诊断" }).scrollIntoViewIfNeeded();
  } },
];

const update = process.argv.includes("--update");
const capture = process.argv.includes("--capture");
mkdirSync(BASELINE_DIR, { recursive: true });
mkdirSync(OUTPUT_DIR, { recursive: true });

const server = spawn(
  process.platform === "win32" ? "python" : "python3",
  ["scripts/serve_static.py", "--host", "127.0.0.1", "--port", String(PORT), "--root", "."],
  { cwd: FRONTEND_ROOT, stdio: "ignore" },
);
let serverError;
server.on("error", (error) => { serverError = error; });
const startDeadline = Date.now() + 10000;
while (true) {
  if (serverError) throw serverError;
  if (server.exitCode !== null) throw new Error(`视觉测试静态服务启动失败 (${server.exitCode})`);
  try {
    const response = await fetch(`http://127.0.0.1:${PORT}/index.html`);
    if (response.ok) break;
  } catch {}
  if (Date.now() > startDeadline) {
    server.kill();
    throw new Error("视觉测试静态服务未就绪");
  }
  await new Promise((resolve) => setTimeout(resolve, 100));
}

const browser = await chromium.launch();
let failures = 0;
try {
  for (const state of STATES) {
    const page = await browser.newPage({ viewport: state.viewport ?? { width: 1440, height: 900 } });
    await page.clock.install({ time: FIXED_TIME });
    await page.addInitScript(() => {
      // Only local mock credentials; never send a real model request.
      localStorage.setItem("retainpdf.browser.config.v1", JSON.stringify({ modelApiKey: "visual-mock-key" }));
    });
    if (state.desktop) await page.addInitScript(() => {
      let saved = { desktopRuntimeConfig: {} };
      const response = () => ({
        firstRunCompleted: true, browserConfig: { modelApiKey: "visual-mock-key" },
        developerConfig: {}, desktopRuntimeConfig: saved.desktopRuntimeConfig,
        runtimeConfig: { modelApiKey: "visual-mock-key" },
      });
      window.retainPdfDesktop = {
        platform: "win32", loadDesktopConfig: async () => response(),
        saveDesktopConfig: async (payload) => { saved = { ...saved, ...payload }; return response(); },
        invoke: async (command, args = {}) => {
          if (command === "restart_backend") return { ok: true };
          if (command === "get_mcp_integration_info") {
            return {
              isPackaged: true,
              apiBase: "http://127.0.0.1:41000",
              runtimePortsPath: "C:\\Users\\demo\\AppData\\Roaming\\retain-pdf-desktop\\runtime-ports.json",
              executablePath: "C:\\Program Files\\RetainPDF\\RetainPDF.exe",
              nodeServerPath: "C:\\Program Files\\RetainPDF\\resources\\retainpdf-mcp\\server.cjs",
              nodeServerReady: true,
              pythonServerPath: "",
              skillsDir: "C:\\Program Files\\RetainPDF\\resources\\skills",
              skillsReady: true,
              skills: [
                { id: "retainpdf-translate", title: "全流程翻译", description: "" },
                { id: "retainpdf-quality-and-rerender", title: "质量修复与原地重渲染", description: "" },
                { id: "retainpdf-library-and-qa", title: "文献检索与多轮问答", description: "" },
                { id: "retainpdf-ops-and-glossary", title: "术语表与运维", description: "" },
              ],
            };
          }
          if (command === "open_skills_directory") {
            return { ok: true, skillsDir: "C:\\Program Files\\RetainPDF\\resources\\skills" };
          }
          if (command === "install_mcp_skills") {
            return {
              target: args?.target || "antigravity",
              targetDir: "C:\\Users\\demo\\.agents\\skills",
              installed: [
                "retainpdf-translate",
                "retainpdf-quality-and-rerender",
                "retainpdf-library-and-qa",
                "retainpdf-ops-and-glossary",
              ],
              skipped: [],
            };
          }
          return response();
        },
      };
    });
    await page.route("**/api/v1/capabilities", (route) => route.fulfill({ json: { code: 0, data: {
      supports_desktop_credential_ref: true,
      desktop_credentials: { has_paddle_token: true, has_mineru_token: false, has_translation_api_key: true },
      ai_service: { configured: true, has_llm_api_key: true },
      render_engines: { rpr_fit: { available: false, reason: String.raw`找不到 rpr 引擎入口 \\?\C:\Users\yusen\AppData\Local\Programs\RetainPDF\resources\backend\rendering-engine\engine\bin\rpr-fit.js（RETAIN_RPR_ENGINE_DIR 未设置时用仓库里的 backend/rendering-engine）` } },
      ocr: { scan_ocr_installed: false, providers: {} }, runtime_assets: { assets: [] },
    } } }));
    await page.emulateMedia({ reducedMotion: "reduce" });
    const consoleErrors = [];
    page.on("pageerror", (error) => consoleErrors.push(error.message));
    await page.goto(`http://127.0.0.1:${PORT}${state.url}`, { waitUntil: "networkidle" });
    await state.prepare(page);
    const checkCardOverflow = async () => {
      const overflowing = await page.locator(".credential-card:visible, .setting-section:visible").evaluateAll((cards) =>
        cards.filter((card) => card.scrollWidth > card.clientWidth + 1).map((card) => ({ text: card.textContent.slice(0, 80), scrollWidth: card.scrollWidth, clientWidth: card.clientWidth })));
      if (overflowing.length) throw new Error(`设置卡片横向溢出: ${JSON.stringify(overflowing)}`);
    };
    await checkCardOverflow();
    if (state.name === "settings-rendering") {
      await page.locator(".render-probe-details").evaluate((node) => { node.open = true; });
      await checkCardOverflow();
      await page.locator(".render-probe-details").evaluate((node) => { node.open = false; });
      console.log("✔ settings-rendering: 长路径展开和收起时卡片均无横向溢出");
    }
    const shot = await page.screenshot();
    writeFileSync(join(OUTPUT_DIR, `${state.name}.current.png`), shot);
    await page.close();

    if (consoleErrors.length) {
      console.error(`✖ ${state.name}: 页面异常 ${consoleErrors[0]}`);
      failures += 1;
      continue;
    }
    if (capture) {
      console.log(`● ${state.name}: 已截图供核查，未更新基线`);
      continue;
    }

    const baselinePath = join(BASELINE_DIR, `${state.name}.png`);
    if (update) {
      writeFileSync(baselinePath, shot);
      console.log(`● ${state.name}: 基线已更新`);
      continue;
    }
    if (!existsSync(baselinePath)) {
      console.error(`✖ ${state.name}: 缺少基线，实际截图见 tests/visual/output/`);
      failures += 1;
      continue;
    }

    const baseline = PNG.sync.read(readFileSync(baselinePath));
    const current = PNG.sync.read(shot);
    if (baseline.width !== current.width || baseline.height !== current.height) {
      writeFileSync(join(OUTPUT_DIR, `${state.name}.current.png`), shot);
      console.error(`✖ ${state.name}: 尺寸变化 ${baseline.width}x${baseline.height} -> ${current.width}x${current.height}`);
      failures += 1;
      continue;
    }
    const diff = new PNG({ width: baseline.width, height: baseline.height });
    const diffPixels = pixelmatch(baseline.data, current.data, diff.data, baseline.width, baseline.height, {
      threshold: 0.15,
    });
    const ratio = diffPixels / (baseline.width * baseline.height);
    // 少数以 PDF 画布为主体的状态,pdf.js 文本渲染有 run-to-run 亚像素抗锯齿抖动
    // (布局本身像素一致,见 diff),放宽阈值以吸收该噪声;其余状态维持严格 0.1%。
    const stateThreshold = state.diffThreshold ?? DIFF_RATIO_THRESHOLD;
    if (ratio > stateThreshold) {
      writeFileSync(join(OUTPUT_DIR, `${state.name}.current.png`), shot);
      writeFileSync(join(OUTPUT_DIR, `${state.name}.diff.png`), PNG.sync.write(diff));
      console.error(`✖ ${state.name}: 差异 ${(ratio * 100).toFixed(2)}%(${diffPixels}px),diff 见 tests/visual/output/`);
      failures += 1;
    } else {
      console.log(`✔ ${state.name}: 一致(差异 ${(ratio * 100).toFixed(3)}%)`);
    }
  }
} finally {
  await browser.close();
  server.kill();
}

if (failures) {
  console.error(`\n${failures} 个状态与基线不一致。确认改动符合预期后运行: npm run visual:update`);
  process.exit(1);
}
