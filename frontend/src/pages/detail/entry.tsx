// detail 页 React 入口:挂载到 detail.html 的 #detail-root。
// 打包产物为 dist/detail.bundle.js(见 scripts/build-js-bundle.mjs)。

import { createRoot } from "react-dom/client";
import { bootTheme } from "../../shared/theme/theme.js";
import { DesktopBootstrapErrorView } from "../../shared/react/DesktopBootstrapErrorView.jsx";
import { bootstrapDesktopRuntime } from "./external.js";
import { DetailApp } from "./DetailApp.jsx";

bootTheme();

let detailRoot: ReturnType<typeof createRoot> | null = null;

function resolveDetailRoot() {
  const host = document.getElementById("detail-root");
  if (!host) return null;
  detailRoot ||= createRoot(host);
  return detailRoot;
}

async function mountDetailEntry() {
  const root = resolveDetailRoot();
  if (!root) return;
  try {
    await bootstrapDesktopRuntime();
    root.render(<DetailApp />);
  } catch (error) {
    root.render(
      <DesktopBootstrapErrorView
        error={error}
        onRetry={() => mountDetailEntry()}
      />,
    );
  }
}

void mountDetailEntry();
