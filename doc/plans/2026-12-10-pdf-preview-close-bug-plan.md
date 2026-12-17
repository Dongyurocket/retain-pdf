> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/frontend/README.md`

# RetainPDF PDF 预览打开后无法关闭（Bug 诊断与修复计划）

> **文档性质**：Bug 根因分析与修复实施计划（仅生成计划文档，当前未修改任何业务源码与构建产物，待确认后实施）。  
> **创建日期**：2026-12-10  
> **基线版本**：`main` @ `906c212c4`（`v5.0.3` 发布基线）  
> **影响范围**：主页软阅读层（`SoftReaderHost`）、阅读器关闭组件（`ReaderCloseHome`）、软导航工具（`soft-reader.ts`）、阅读器顶栏/加载层样式（`chrome.css`）、阅读器键盘交互（`use-reader-keyboard.ts`），覆盖 **Windows Electron 桌面端（`file://`）** 与 **Web 浏览器端（`http://`）**。

---

## 1. 现象与影响

在主页（书架卡片、书籍详情弹窗「对照阅读 / 查看原版」、搜索命中、收藏回跳、状态卡「打开阅读器」）打开 PDF 预览后，通过 `SoftReaderHost` 全屏浮层（`z-index: 10050`）嵌套 `<iframe src="reader.html?...">` 展示阅读器。在多种真实场景下点击右上角「关闭」按钮无效，或根本无法点击关闭，导致界面被全屏遮罩锁死、只能强行刷新或重启应用。

---

## 2. 根因分析（4 类叠加缺陷）

经逐段排查 `desktop/` 启动方式与 `frontend/src/` 软阅读层开合链路，定位到 **1 个桌面端必现主因 + 3 个叠加阻断因**：

### 根因 1（P0 主因，Electron 桌面端 `file://` 必现）：`postMessage` 传参 `"null"` 抛错且宿主校验未复用 `file://` 协议兼容逻辑

- **桌面端运行协议**：[desktop-windows.js](file:///c:/Users/yusen/Downloads/retain-pdf/desktop/src/main/desktop-windows.js#L165-L167) 通过 `mainWindow.loadFile(indexPath)` 加载前端，页面运行在 **`file://` 协议** 下，Chromium 中 `window.location.origin` 为字符串 **`"null"`**（opaque origin）。
- **打开阶段碰巧放行**：[soft-reader.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/shared/navigation/soft-reader.ts#L66-L69) 判断同源时比较 `new URL(absolute).origin !== window.location.origin`，在 `file://` 下两边都是 `"null"`，比较通过并挂载 `#soft-reader-host` 全屏 iframe。
- **关闭阶段 `postMessage` 必然抛错**：[ReaderCloseHome.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/reader/components/react-pdf/ReaderCloseHome.tsx#L15-L27) 向父页发送关闭消息时硬编码了 `window.location.origin`：
  ```ts
  window.parent.postMessage(
    { type: SOFT_READER_CLOSE_MESSAGE },
    window.location.origin, // file:// 下为 "null"，Chromium 抛出 SyntaxError
  );
  ```
  按 HTML 规范，向 `postMessage` 传入 `"null"` 作为 `targetOrigin` 会直接抛出 `SyntaxError: Invalid target origin 'null'`。`requestSoftHostClose()` 在 `catch` 中静默吞掉异常并返回 `false`，导致父页 `SoftReaderHost` **完全收不到关闭消息**。
- **回退路径雪上加霜**：`requestSoftHostClose()` 返回 `false` 后，[ReaderCloseHome.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/reader/components/react-pdf/ReaderCloseHome.tsx#L30-L60) 的 `navigateReaderToHome()` 继续向下回退；在 `file://` 下 `document.referrer` 为空，若 `sessionStorage` 不可用或无回退历史，会执行 `window.location.assign(homeIndexUrl())`，把 **`index.html` 嵌套加载进未卸载的 iframe 内部**，全屏遮罩依然盖在主页之上。
- **宿主接收端同样缺 `file://` 兼容**：[SoftReaderHost.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/reader/SoftReaderHost.tsx#L43-L47) 仅做 `event.origin !== window.location.origin`，未校验 `event.source` 是当前阅读器 iframe，也未复用项目既有工具 [runtime.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/runtime.ts#L33-L48) 中的 `readerMessageTargetOrigin()`（`isFileProtocol() ? "*" : window.location.origin`）与 `isTrustedWindowMessage(event, expectedSource)`（已专门兼容 `file://` 下 `event.origin === "null" || !event.origin`）。注：[use-reader-session.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/reader/hooks/use-reader-session.ts#L110-L118) 与 [progress-presenter.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/reader/progress-presenter.ts#L16-L34) 已使用该工具，仅 `ReaderCloseHome` 遗漏。

### 根因 2（P0，Web 与桌面端均受影响）：`closeSoftReaderOnHost` 强依赖 `window.history.back()`，无确定性卸层兜底

- [soft-reader.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/shared/navigation/soft-reader.ts#L92-L109) 在检测到 `isSoftReaderHistoryState(window.history.state)` 为真时，只调用 `window.history.back()` 就直接 `return`，寄希望于 `popstate` 触发后由 [SoftReaderHost.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/reader/SoftReaderHost.tsx#L35-L41) 的 `onPopState` 调用 `setFrame(null)`。
- 该假设在以下 **3 种常见路径** 下会直接失效，导致软阅读层永久滞留：
  1. **深链 / `replace` 打开且无前置历史**：[ReaderDialog.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/reader/ReaderDialog.tsx#L58) 与 [navigate-to-reader.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/reader/navigate-to-reader.ts#L24-L28) 会以 `replace: true` 调用 `trySoftOpenReader`，或在已处于软层时走 `history.replaceState`。当 `window.history.length <= 1` 或上一条记录并非主页时，`window.history.back()` 不会触发主页 `popstate`（直接空转），`frame` 永远不会被清空。
  2. **iframe 内部历史污染联合会话栈**：浏览器中父页与 iframe 共享会话历史。一旦 iframe 内部发生过跳转、重载或 anchor 变化，父页调用 `window.history.back()` 先弹出的是 iframe 的内部条目；父页 `window.history.state` 依然带有 `retainpdfSoftReader: true`，`onPopState` 看到 `window.history.state.readerUrl` 仍存在，反而会 **重新挂载 iframe**，表现为“点关闭闪一下又重新打开”。
  3. **缺少状态记录与强制卸层**：`trySoftOpenReader` 未记录“本次软开是否真的执行了 `pushState`”以及“打开前的主页 URL”，关闭时也未立即卸层或设置兜底还原。

### 根因 3（P1）：加载遮罩层 `.reader-boot-loading` 层级高于关闭按钮，加载中/卡死时无法点击关闭

- [chrome.css](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/reader/chrome.css#L69-L73) 中 `.reader-close-home-btn` 的 `z-index` 为 **`36`**。
- [chrome.css](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/reader/chrome.css#L124-L131) 中 `.reader-boot-loading` 为 `position: fixed; inset: 0; z-index: 40;`。
- 当 PDF 下载较慢、体积较大、后端未响应或加载异常停留在 `boot.loading === true` 时，全屏加载遮罩会彻底覆盖并拦截 `#reader-close-home-btn` 的点击事件，用户无法中途取消并关闭预览。

### 根因 4（P1）：缺少宿主级逃生关闭与 `Escape` 快捷键，且相关链路零单测覆盖

- [SoftReaderHost.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/reader/SoftReaderHost.tsx#L74-L92) 仅渲染裸 `<iframe />`。若 `reader.html` 资源加载失败、脚本报错或白屏，全屏 `z-index: 10050` 遮罩上没有任何宿主级关闭入口。
- [SoftReaderHost.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/reader/SoftReaderHost.tsx) 与 [use-reader-keyboard.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/reader/hooks/use-reader-keyboard.ts) 均未支持按 `Escape` 关闭 PDF 预览（阅读器内有悬浮工具面板打开时应先关闭面板，无面板时关闭预览），不符合 `role="dialog" aria-modal="true"` 交互预期。
- `frontend/tests/` 下目前 **无任何针对 `soft-reader`、`SoftReaderHost`、`ReaderCloseHome` 的自动化测试**，导致回归长期未被捕获。

---

## 3. 解决方案设计

按“**先确保任何环境下 100% 能关掉，再补齐加载态/异常态逃生路径与键盘体验，最后锁定自动化测试**”的原则分 4 项修复：

### 方案 A：修复 `file://` 与 `http://` 统一的跨帧关闭通信（解决根因 1）

1. **发送端（[ReaderCloseHome.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/reader/components/react-pdf/ReaderCloseHome.tsx)）**：
   - `requestSoftHostClose()` 改用 `readerMessageTargetOrigin()`（来自 [runtime.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/js/config/runtime.ts#L33-L38)，`file://` 返回 `"*"`，`http(s)://` 返回 `window.location.origin`），不再传入 `"null"`。
   - 当 `window.self !== window.top`（确认为嵌入态）时，禁止在 `requestSoftHostClose()` 失败后在 iframe 内执行 `window.location.assign(homeIndexUrl())` 造成“画中画套娃”；作为极端兜底，仅尝试 `window.parent.postMessage(..., "*")`（若此前未用 `"*"`），避免把主页嵌进 iframe。
2. **接收端（[SoftReaderHost.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/reader/SoftReaderHost.tsx)）**：
   - 给 `<iframe id="soft-reader-frame">` 绑定 `ref`（`iframeRef`）。
   - `onMessage` 改用 `isTrustedWindowMessage(event, iframeRef.current?.contentWindow)`，同时满足：
     - 严格校验消息来源窗口就是当前挂载的阅读器 iframe（消除 `targetOrigin: "*"` 下的跨窗口误触发风险）；
     - 原生兼容 Electron 桌面端 `file://` 下 `event.origin === "null"` 或空字符串。

### 方案 B：改为“确定性立即卸层 + 安全历史还原”的关闭状态机（解决根因 2）

1. **扩展 `SoftReaderHistoryState`（[soft-reader.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/shared/navigation/soft-reader.ts)）**：
   - 在 `trySoftOpenReader(url, { replace?: boolean })` 中显式透传 `replace` 语义（同步调整 [navigate-to-reader.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/reader/navigate-to-reader.ts) 调用），并在 `SoftReaderHistoryState` 中记录：
     - `pushed?: boolean`：标记本次软开是否实际执行了 `history.pushState`；
     - `returnUrl?: string`：记录打开前的主页绝对 URL（若当前已在软层则沿用既有 `returnUrl`）。
   - 若在 `file://` 或受限环境下 `history.pushState` / `replaceState` 抛异常，不再直接放弃软开或遗留不一致状态，而是清晰区分：**仅当 `isHomeSpaAlive()` 且同源/同 `file://` 时**，即使历史改写失败也可直接派发 `SOFT_READER_OPEN_EVENT`（标记为非 history 驱动的浮层，关闭时直接卸层）。
2. **确定性关闭流程（`closeSoftReaderOnHost()` + `SoftReaderHost.tsx`）**：
   - **第一步（立即卸层）**：派发 `SOFT_READER_FORCE_CLOSE_EVENT`，让 `SoftReaderHost` **同步立刻 `setFrame(null)`** 并移除 `body.is-soft-reader-open`——无论浏览器历史栈状态如何，UI 必先在 1 帧内关闭，杜绝“点关闭无反应”或“闪一下又重开”。
   - **第二步（安全还原 URL/历史）**：
     - 仅当 `isSoftReaderHistoryState(window.history.state)` 且 `state.pushed === true` 且 `window.history.length > 1` 时，设置短暂的 `closingSoftReader` 守卫并调用 `window.history.back()`；
     - 若在短超时（如 120ms）后地址栏或 `window.history.state` 仍停留在软阅读态（例如 iframe 内部历史拦截了 `back()`），立即用 `window.history.replaceState(null, "", returnUrl || fallbackHomeHref)` 还原地址栏，且在守卫期内阻止 `onPopState` 将刚关闭的阅读器重新打开；
     - 若并非 `pushed`（例如深链 `replace` 进入或无 history 写入），直接 `replaceState(null, "", returnUrl || fallbackHomeHref)`，不调用 `history.back()`。

### 方案 C：修正加载遮罩层级并补齐宿主逃生关闭 + `Escape` 快捷键（解决根因 3、4）

1. **修正 `z-index`（[chrome.css](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/reader/chrome.css)）**：
   - 将 `.reader-close-home-btn` 的 `z-index` 提升至 **`45`**（高于 `.reader-boot-loading` 的 `40`），确保在 PDF 下载、解析、加载失败或卡死期间，右上角关闭按钮始终清晰可见且可点击。
2. **宿主级兜底关闭按钮（[SoftReaderHost.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/reader/SoftReaderHost.tsx) + [library-shell.css](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/styles/pages/home/library-shell.css)）**：
   - 在 `SoftReaderHost` 内部监听 iframe 的 `onLoad` / `onError`（及一个较短的加载前状态）：仅在 **iframe 尚未加载完成或加载失败** 时，在宿主层右上角同位置渲染一颗兜底关闭按钮（`#soft-reader-fallback-close-btn`），iframe 正常挂载后隐藏，避免与 iframe 内的 `#reader-close-home-btn` 双重重叠；这样即使 `reader.html` 彻底崩溃或白屏，用户依然能直接关闭浮层。
3. **`Escape` 快捷键支持**：
   - 在 [SoftReaderHost.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/reader/SoftReaderHost.tsx) 挂载期间监听父页 `window` 的 `keydown`：`Escape`（非输入态且未被 `preventDefault`）调用 `closeSoftReaderOnHost()`。
   - 在 [ReaderAppReactPdf.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/reader/ReaderAppReactPdf.tsx) / [use-reader-keyboard.ts](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/reader/hooks/use-reader-keyboard.ts) 中增加 `Escape` 处理：
     - 若当前有阅读器内悬浮面板打开（`tools.active` 非空）或存在文本选区浮条，优先关闭面板/清选区；
     - 否则调用 `navigateReaderToHome()` 关闭阅读器。
   - 保持 `ReaderAppLegacy` 同步受益（或补充同样的轻量 `Escape` 监听）。

### 方案 D：补齐自动化回归测试与桌面端产物同步

1. **新增单元测试（`frontend/tests/soft-reader-navigation.test.mjs`）**：
   - 覆盖 `file://` 协议（`window.location.origin === "null"`）下：打开软阅读层 → `ReaderCloseHome` 发送 `postMessage`（验证 `targetOrigin === "*"` 不抛 `SyntaxError`）→ `SoftReaderHost` 经 `isTrustedWindowMessage` 校验 `event.source` 后立即卸层。
   - 覆盖 `http://` 协议下：正常 `pushState` 打开与关闭、深链 `replace: true` 且 `history.length === 1` 时关闭、`history.back()` 被 iframe 内部历史截停时的兜底卸层与 URL 还原。
   - 覆盖 `Escape` 快捷键：有子面板时先关子面板、无子面板时关闭软阅读层；宿主层 `Escape` 与 iframe 未加载/报错时的兜底关闭按钮。
   - 覆盖 CSS 契约检查：`.reader-close-home-btn` 的 `z-index` 高于 `.reader-boot-loading`。
2. **构建与桌面端同步**：
   - 执行 `frontend` 构建（`npm run build` 更新 `dist/` 与 CSS 产物）和类型/单测检查。
   - 若同步更新本地桌面端运行时前端副本，按仓库既有脚本执行 `node desktop/scripts/sync-win-frontend.mjs`（确认不污染无关改动）。

---

## 4. 改动文件清单

| 文件路径 | 改动类型 | 说明 |
| --- | --- | --- |
| `frontend/src/shared/navigation/soft-reader.ts` | 修改 | 扩展 `SoftReaderHistoryState`（`pushed` / `returnUrl`），`trySoftOpenReader` 支持 `replace` 与 `file://` 安全降级；`closeSoftReaderOnHost` 改为立即卸层 + 安全历史还原 + 防重开守卫 |
| `frontend/src/pages/home/features/reader/navigate-to-reader.ts` | 修改 | 将 `{ replace }` 选项正确透传给 `trySoftOpenReader` |
| `frontend/src/pages/reader/components/react-pdf/ReaderCloseHome.tsx` | 修改 | `requestSoftHostClose` 改用 `readerMessageTargetOrigin()`，嵌入态禁止回退到 iframe 内 `location.assign(index.html)` |
| `frontend/src/pages/home/features/reader/SoftReaderHost.tsx` | 修改 | 绑定 `iframeRef`，`onMessage` 改用 `isTrustedWindowMessage(event, iframeRef.current?.contentWindow)`；增加 `Escape` 监听与加载前/失败态宿主兜底关闭按钮 |
| `frontend/src/styles/reader/chrome.css` | 修改 | 提升 `.reader-close-home-btn` `z-index`（`36 -> 45`）高于 `.reader-boot-loading`（`40`） |
| `frontend/src/styles/pages/home/library-shell.css` | 修改 | 新增 `.soft-reader-fallback-close-btn` 宿主兜底关闭按钮样式（与 `.reader-close-home-btn` 位置/观感一致） |
| `frontend/src/pages/reader/hooks/use-reader-keyboard.ts` | 修改 | 支持 `Escape` 回调（优先关闭悬浮面板/选区，否则关闭阅读器） |
| `frontend/src/pages/reader/ReaderAppReactPdf.tsx` | 修改 | 将 `onEscape` 接入 `useReaderReactController` / 键盘钩子 |
| `frontend/src/pages/reader/hooks/use-reader-react-controller.ts` | 修改 | 透传 `onEscape` 给 `useReaderKeyboard` |
| `frontend/tests/soft-reader-navigation.test.mjs` | 新增 | 覆盖 `file://`、`http://`、深链 `replace`、iframe 历史污染、加载态、宿主兜底关闭与 `Escape` 的完整单测 |
| `frontend/dist/*` / `frontend/styles.css` | 构建产物 | 运行 `npm run build` 生成的 JS/CSS 产物 |

---

## 5. 验证与验收计划

1. **静态与单元测试（PowerShell，仓库根 `frontend/` 下）**：
   - `npm run typecheck` 通过，0 TypeScript 错误。
   - `npm run build` 成功生成 `dist/` 与 `styles.css`。
   - `npm test`（含新增 `tests/soft-reader-navigation.test.mjs`）全部通过。
2. **桌面端（Electron `file://`）实机验收**：
   - 同步前端产物后启动桌面端，分别从：
     - 书架卡片点击打开 PDF 预览；
     - 书籍详情弹窗点「对照阅读」和「查看原版」；
     - PDF 仍在「正在下载 PDF…」加载遮罩状态时；
   - 验证点击右上角「关闭」按钮与按 `Escape` 键均能 **1 次点击/按键立即返回主页**，主页滚动位置保留且无嵌套主页/白屏/闪退回预览现象。
3. **Web 端（`http://127.0.0.1`）回归验收**：
   - 正常从主页打开并关闭；
   - 通过深链 `?view=reader&job_id=...` 新标签页直达后点击关闭；
   - 打开阅读器内 AI/批注面板后按 `Escape`：第 1 次关闭面板，第 2 次关闭阅读器回到主页。

---

## 6. 风险与边界

- **兼容性**：保留 `SOFT_READER_CLOSE_MESSAGE` 消息名、`#soft-reader-host` / `#soft-reader-frame` / `#reader-close-home-btn` DOM ID，不破坏既有组件或 E2E 契约。
- **安全性**：`file://` 下 `postMessage` 使用 `"*"` 时，接收端强制校对 `event.source === iframeRef.current?.contentWindow`（通过 `isTrustedWindowMessage`），避免任意外部窗口伪造关闭消息。
- **范围控制**：仅修复 PDF 预览（软阅读层与阅读器）关闭链路及对应测试，不改动 PDF 渲染引擎与后端 API。
