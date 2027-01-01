// home 生产启动编排：先完成桌面动态端口与持久化配置加载，再初始化 composition 与首轮 API 请求。
// 抽为独立模块以便生产 entry.tsx 与桌面冷启动 smoke/单测共用同一套真实入口逻辑。

import { createRoot } from "react-dom/client";
import { createElement, Fragment } from "react";
import { bootTheme } from "../../shared/theme/theme.js";
import { DecorStage } from "../../shared/decor/DecorStage.jsx";
import { DesktopBootstrapErrorView } from "../../shared/react/DesktopBootstrapErrorView.jsx";
import { createHomeComposition } from "./composition.js";
import { HomeApp } from "./HomeApp.jsx";
import {
  bootstrapDesktopRuntime,
  isDesktopRuntime,
} from "./composition/external.js";
import type { CreateHomeCompositionOptions, HomeServices } from "./composition/types.js";

export function resolveHomeRoot(body: HTMLElement = document.body): HTMLElement {
  let host = document.getElementById("home-root");
  if (!host) {
    host = document.createElement("div");
    host.id = "home-root";
    body.appendChild(host);
  }
  return host;
}

export async function bootstrapHomeEntry(
  options: {
    compositionOptions?: CreateHomeCompositionOptions;
    mount?: boolean;
    existingRoot?: ReturnType<typeof createRoot> | null;
  } = {},
): Promise<{
  services: HomeServices | null;
  desktopConfig: Record<string, unknown> | null;
  root: ReturnType<typeof createRoot> | null;
  bootstrapError?: unknown;
}> {
  // 尽早挂 data-theme，减少换肤 FOUC（见 doc/core/frontend/theme-system/THEME_SYSTEM.md）
  bootTheme();

  // P0-D1：在初始化任何 API 请求之前，先加载桌面运行配置（动态 apiBase 如 41200+、凭证快照与旧明文清理）。
  // 若桌面宿主配置加载 IPC 抛错，立即停止初始化并渲染可重试错误态，绝不静默向默认 41000 发请求。
  let desktopConfig: Record<string, unknown> | null = null;
  try {
    desktopConfig = await bootstrapDesktopRuntime();
  } catch (error) {
    let errorRoot = options.existingRoot ?? null;
    if (options.mount !== false) {
      errorRoot = errorRoot || createRoot(resolveHomeRoot());
      errorRoot.render(
        createElement(DesktopBootstrapErrorView, {
          error,
          onRetry: () => bootstrapHomeEntry({ ...options, existingRoot: errorRoot }),
        }),
      );
    }
    return {
      services: null,
      desktopConfig: null,
      root: errorRoot,
      bootstrapError: error,
    };
  }

  const desktopMode = options.compositionOptions?.initialDesktopMode ?? isDesktopRuntime();

  const services = createHomeComposition({
    appUpdateAutoCheckEnabled: true,
    ...options.compositionOptions,
    initialDesktopMode: desktopMode,
  });
  services.initialize();

  let root: ReturnType<typeof createRoot> | null = options.existingRoot ?? null;
  if (options.mount !== false) {
    root = root || createRoot(resolveHomeRoot());
    root.render(
      createElement(
        Fragment,
        null,
        createElement(DecorStage),
        createElement(HomeApp, { services }),
      ),
    );
  }

  // P0-D3：桌面首次启动且尚未完成首次配置时，自动打开首次配置门（setupMode）。
  if (desktopMode && desktopConfig && desktopConfig.firstRunCompleted === false) {
    services.credentials.feature?.openBrowserCredentialsDialog?.({ setupMode: true });
  }

  return { services, desktopConfig, root };
}
